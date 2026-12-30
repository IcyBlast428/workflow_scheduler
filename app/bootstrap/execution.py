"""Execution state and ownership of a single admission slot."""
from dataclasses import dataclass, field
import datetime
import logging
import os
from pathlib import Path
import signal
import subprocess
import threading
import time

from app.bootstrap import process_guard
from app.bootstrap.code_version import execution_version
from app.shared.errors import LaunchCancelled, LaunchExpired, MaintenanceClosed, PlanCancelled
from app.bootstrap.dispatch_spec import TaskInvocation
from app.bootstrap.execution_environment import PreparedLaunch, _resource_limit, prepare_launch
from app.bootstrap.execution_logs import drain_output
from app.bootstrap.execution_state import SKIPPED, MISSED, SIGNALLED, RESOURCE_LIMIT, state_status
from app.bootstrap.running_state import runnings
from app.bootstrap.operations import complete_run, create_run, update_run, run_path, read_run
from app.bootstrap.system_metrics import record_task_end, record_task_start
from app.bootstrap.timebase import business_now

logger = logging.getLogger(__name__)
_LOG_DRAIN_TIMEOUT = 5
_MAINTENANCE = '维护模式：本次计划未启动，恢复后不会自动补跑。'


def kill_process(pid, force=False):
    from app.bootstrap.task_isolation import stop_process
    stop_process(pid,force)
    if not pid:
        return
    try:
        if os.name == 'nt':
            os.kill(pid, signal.SIGTERM)
        else:
            os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
    except ProcessLookupError:
        pass


def stop_all_tasks():
    for pid in runnings.cancel_all():
        try:
            kill_process(pid, force=True)
        except Exception:
            logger.exception('failed to stop child process %s', pid)


def _exit_result(code, cancelled, shutdown):
    """Separate OS return codes from the platform's reserved negative states."""
    if shutdown:
        return -1, 'scheduler_shutdown', '调度服务停止，执行中断。'
    if cancelled:
        return -15, 'cancelled', 'Task stopped by administrator.'
    if code < 0 and os.name != 'nt':
        try:
            name = signal.Signals(-code).name
        except ValueError:
            name = str(-code)
        if name in ('SIGXCPU', 'SIGXFSZ'):
            return RESOURCE_LIMIT, 'resource_limit', f'进程收到资源限制信号 {name}，请核对 CPU 时间或文件大小限制。'
        return SIGNALLED, 'signal', f'进程被信号 {name} 终止，请核对系统及资源记录。'
    if code == 0:
        return 0, 'success', ''
    return code if code > 0 else 1, 'script_error', f'Process exited with code {code}.'


def _drain_output(pipe, tail, run_id, flags, stop=None):
    drain_output(pipe, tail, run_id, flags, stop, run_path=run_path, logger=logger)


def release_reservation(reservation):
    runnings.remove(reservation)
    from app.bootstrap.execution_requests import wake
    wake()


@dataclass
class _Execution:
    task: TaskInvocation
    reservation: object
    run_id: str | None
    current: dict | None = field(repr=False)
    start: datetime.datetime | None = None
    state: int = 1
    cause: str = ''
    output: str = ''
    protected: bool = False
    cleanup_pending: bool = False
    process: subprocess.Popen | None = None
    guard: process_guard.Deadline | None = None
    reader: threading.Thread | None = None
    stop_reader: threading.Event | None = None
    tail: bytearray = field(default_factory=bytearray, repr=False)
    flags: dict = field(default_factory=lambda: {'truncated': False, 'error': False})

    def admit(self, scheduled_time):
        from app.bootstrap import admission
        from app.bootstrap.operational_policy import load
        task = self.task
        policy = None
        with admission.lock:
            draining = admission.maintenance()['enabled']
            if self.reservation is None and not draining:
                policy = load('task', task.pid)
                self.reservation = runnings.claim(task.pid, max(1, int(task.max_instances or 1)), task.group_name,
                                                  long_task=policy.get('long_task', False))
        if not self.run_id:
            self.current = create_run(task.pid, task.task_name, dir_name=task.dir_name, group_name=task.group_name,
                                      folder_name=task.folder_name, scheduled_time=scheduled_time, return_record=True)
            self.run_id = self.current['run_id']
        elif self.current is None:
            self.current = read_run(self.run_id)
        if draining or self.reservation is None:
            self.state = SKIPPED
            self.output = _MAINTENANCE if draining else runnings.capacity_reason(
                task.pid, task.max_instances, task.group_name, long_task=policy.get('long_task', False))
        return policy

    def prepare(self, policy, limits):
        from app.bootstrap.operational_policy import load
        task, current = self.task, self.current
        self.start = business_now()
        provenance = execution_version(task.main_file_path, task.python_executable)
        if current.get('expected_entry_sha256') and provenance['entry_sha256'] != current['expected_entry_sha256']:
            raise ValueError('历史入口校验值已变化。')
        planned = datetime.datetime.fromisoformat(current.get('scheduled_time') or current['created_at'])
        current.update(code_version=provenance, start_delay_seconds=max(0, (self.start - planned).total_seconds()))
        if runnings.is_cancelled(self.reservation):
            raise LaunchCancelled('Task stopped before execution.')
        policy = policy or load('task', task.pid)
        self.protected = policy.get('failure_pause', False)
        launch = prepare_launch(task, current, policy, limits, self.run_id)
        # Persist version, parameters, output layout and isolation before Popen.
        self.current = update_run(self.run_id, active_record=current)
        launch_by = self.current.get('queue_expires_at', '')
        if policy.get('launch_timeout_seconds'):
            cutoff = datetime.datetime.fromisoformat(self.current['created_at']) + datetime.timedelta(
                seconds=policy['launch_timeout_seconds'])
            launch_by = min(launch_by, str(cutoff)) if launch_by else str(cutoff)
        self.launch(launch, launch_by, planned)

    def launch(self, launch: PreparedLaunch, launch_by, planned):
        from app.bootstrap.dispatch_control import wait_for_launch
        pid, current = self.task.pid, self.current

        def spawn():
            # wait_for_launch holds the admission lock until the PID is registered.
            if current.get('downtime'):
                from app.bootstrap.admission import check_downtime_maintenance
                check_downtime_maintenance(current['scheduled_time'])
            if pid in runnings.cleanup_tasks().values():
                raise LaunchCancelled('此前进程清理未确认，暂缓再次启动。')
            # Take ownership before the first fallible post-launch operation.
            self.process = subprocess.Popen(launch.command, cwd=str(launch.root), stdin=subprocess.DEVNULL,
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
                                            shell=False, env=launch.env, **launch.options)
            launched = time.monotonic()
            current['process_id'] = self.process.pid
            runnings.set_process(self.reservation, pid, self.process.pid)
            return launched

        launched = wait_for_launch(self.reservation, launch_by, spawn)
        process = self.process
        self.start = business_now()
        current.update(start_time=str(self.start), start_delay_seconds=max(0, (self.start - planned).total_seconds()))
        if launch.isolated_unit:
            from app.bootstrap.task_isolation import register
            register(process.pid, launch.isolated_unit)
        if self.task.timeout_seconds:
            self.guard = process_guard.Deadline(process, launched + self.task.timeout_seconds, kill_process,
                                                lambda: runnings.is_cancelled(self.reservation))
        try:
            current['process_identity'] = Path(f'/proc/{process.pid}/stat').read_text().split()[21] if os.name != 'nt' else ''
        except FileNotFoundError:
            if process.poll() is None:
                raise

    def track(self):
        # Drain before blocking on telemetry so a full pipe cannot consume the deadline.
        self.stop_reader = threading.Event()
        self.reader = threading.Thread(target=_drain_output, daemon=True,
                                       args=(self.process.stdout, self.tail, self.run_id, self.flags, self.stop_reader))
        self.reader.start()
        if self.current.get('source') == 'scheduled':
            from app.bootstrap.runtime_metrics import capacity_event
            capacity_event('started', business_at=self.start, planned=self.current.get('scheduled_time'))
        self.current = update_run(self.run_id, active_record=self.current, status='running')
        if self.current.get('source') != 'trial':
            from app.bootstrap.runtime_metrics import record_delay
            task = self.task
            record_task_start(task.pid, task.task_name, task.group_name, task.folder_name, self.start)
            record_delay('task:start_delay', self.current.get('scheduled_time') or self.current['created_at'], self.start)

    def supervise(self):
        from app.bootstrap.operations import touch_run
        heartbeat = time.monotonic()
        while True:
            cancelled = runnings.is_cancelled(self.reservation)
            if self.guard and self.guard.expired.is_set():
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass  # cleanup escalates to SIGKILL
                return
            if cancelled:
                self.state, self.cause, self.output = _exit_result(None, True, runnings.shutting_down(self.reservation))
                kill_process(self.process.pid)
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    kill_process(self.process.pid, force=True)
                    self.process.wait(timeout=5)
                return
            if time.monotonic() - heartbeat >= 5:
                touch_run(self.run_id)
                heartbeat = time.monotonic()
            try:
                code = self.process.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                continue
            self.state, self.cause, self.output = _exit_result(
                code, runnings.is_cancelled(self.reservation), runnings.shutting_down(self.reservation))
            return

    def stop_child(self):
        if self.guard:
            try:
                self.guard.close()
            except Exception:
                logger.exception('deadline cleanup failed: %s', self.run_id)
            if self.guard.expired.is_set():
                self.state, self.cause = -9, 'timeout'
                self.output = f'Task exceeded TIMEOUT_SECONDS={self.task.timeout_seconds}.'
        if self.process is None:
            return
        try:
            if self.process.poll() is None or os.name != 'nt':
                kill_process(self.process.pid, force=True)
            self.process.wait(timeout=5)
        except Exception:
            logger.exception('process cleanup failed: %s', self.task.pid)
            self.cleanup_pending = True
        if self.cleanup_pending or self.cause in ('timeout', 'cancelled', 'scheduler_shutdown', 'executor_error'):
            try:
                self.cleanup_pending = not process_guard.stopped(self.current)
            except Exception:
                logger.exception('process verification failed: %s', self.task.pid)
                self.cleanup_pending = True
            if self.cleanup_pending:
                runnings.block_cleanup(self.task.pid, self.run_id)
                self.output += ' 进程清理尚未确认，该任务暂缓再次启动。'

    def stop_reader_thread(self):
        try:
            if self.reader is not None and self.reader.ident is not None:
                self.reader.join(timeout=_LOG_DRAIN_TIMEOUT)
                if self.reader.is_alive():
                    self.flags['error'] = True
                    self.stop_reader.set()
                    self.reader.join(timeout=1)
            elif self.process is not None and self.process.stdout:
                # Thread creation failed. No reader owns this pipe.
                self.flags['error'] = True
                self.process.stdout.close()
        except Exception:
            self.flags['error'] = True
            logger.exception('log reader cleanup failed: %s', self.task.pid)

    def record_result(self):
        from app.bootstrap.operations import clear_finished_heartbeat
        current = self.current or {}
        end = business_now()
        try:
            if self.process is not None and current.get('source') != 'trial':
                record_task_end(self.task.pid, self.start, end)
        except Exception:
            logger.exception('timeline completion failed')
        status = state_status(self.state)
        if not self.output and self.state:
            self.output = f'Process exited with code {self.state}.'
        record = None
        try:
            code = self.process.returncode if self.process is not None else None
            retry = (not self.cleanup_pending and self.cause == 'script_error' and current.get('source') != 'trial'
                     and not current.get('replay_of') and bool((current.get('code_version') or {}).get('task_release')))
            record = update_run(
                self.run_id, active_record=self.current, status=status, state=self.state, exit_cause=self.cause or status,
                exit_code=code, retry_pending=retry, cleanup_pending=self.cleanup_pending,
                exit_signal=-code if os.name != 'nt' and code is not None and code < 0 else None,
                start_time=str(self.start) if self.start else '', end_time=str(end), reason=self.output,
                log_truncated=self.flags['truncated'], log_error=self.flags['error'])
            tail = bytes(self.tail) if status in ('failed', 'timed_out') and self.tail else None
            complete_run(record, failure_tail=tail)
        except Exception:
            logger.exception('execution completion journal failed: %s', self.run_id)
        finally:
            if record is None:
                clear_finished_heartbeat(self.run_id)

    def finish(self):
        # One release site. Only the failure-pause policy holds capacity through the commit.
        try:
            try:
                self.stop_child()
            finally:
                self.stop_reader_thread()
            if self.reservation is not None:
                if self.state == -15 and runnings.shutting_down(self.reservation):
                    self.state, self.cause, self.output = _exit_result(None, True, True)
                if self.protected:
                    # The OS may reuse the PID while accounting is still running.
                    runnings.set_process(self.reservation, self.task.pid, None)
            if self.protected and self.run_id:
                self.record_result()
        finally:
            if self.reservation is not None:
                release_reservation(self.reservation)
        if not self.protected and self.run_id:
            self.record_result()


def execute_py(path, PID, task_name='', dir_name='', timeout_seconds=0, group_name='', folder_name='',
               python_executable='', max_instances=1, reservation=None, run_id=None, limits=None,
               scheduled_time=None, *, queued_record=None):
    """Stable APScheduler entry point, including jobs enqueued by earlier releases."""
    task = TaskInvocation(path, PID, task_name, dir_name, timeout_seconds, group_name, folder_name,
                          python_executable, max_instances)
    run = _Execution(task, reservation, run_id, queued_record)
    try:
        policy = run.admit(scheduled_time)
        if run.state == SKIPPED:
            return
        run.prepare(policy, limits or {})
        run.track()
        run.supervise()
    except LaunchExpired as exc:
        run.state, run.cause, run.output = MISSED, 'launch_timeout', str(exc)
        run.start = None
        if run.current.get('source') == 'scheduled':
            from app.bootstrap.runtime_metrics import capacity_event
            capacity_event('expired')
    except (LaunchCancelled, PlanCancelled) as exc:
        run.state, run.output = -15, str(exc)
    except MaintenanceClosed:
        run.state, run.output = SKIPPED, _MAINTENANCE
    except Exception as exc:
        if run.cause not in ('timeout', 'cancelled', 'scheduler_shutdown'):
            run.state = 1
            run.cause = 'launch_error' if run.process is None else 'executor_error'
            run.output = str(exc)
        if run.start is None:
            run.output = '启动前检查失败，业务进程未启动。'
            raise
        logger.exception('task execution failed: %s', PID)
    finally:
        run.finish()
    return run.state
