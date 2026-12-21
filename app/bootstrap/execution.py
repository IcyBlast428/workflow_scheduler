"""Task process lifecycle, bounded live logs and durable completion."""
from app.bootstrap.timebase import business_now

import datetime
import logging
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

from app.bootstrap.execution_state import SKIPPED, MISSED, SIGNALLED, RESOURCE_LIMIT, state_status
from app.bootstrap.dispatch_control import LaunchExpired, LaunchCancelled
from app.bootstrap.code_version import execution_version
from app.bootstrap import process_guard
from app.bootstrap.global_vars import BASE_DIR, runnings
from app.bootstrap.system_metrics import record_task_end, record_task_start
from app.bootstrap.operations import OUTPUT_LIMIT, complete_run, create_run, update_run, run_path, read_run

logger = logging.getLogger(__name__)
_LOG_DRAIN_TIMEOUT = 5

def _resource_limit(limits, key, environment, default):
    ceiling = max(0, int(os.environ.get(environment, str(default))))
    requested = max(0, int(limits.get(key, ceiling)))
    return min(requested, ceiling) if requested and ceiling else requested or ceiling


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


def _pipe_chunks(pipe, stop):
    """Read raw Popen output without getting stuck on a descendant's open writer."""
    os.set_blocking(pipe.fileno(), False)
    if os.name != 'nt':
        import select
        ready = select.poll()
        ready.register(pipe, select.POLLIN)
    delay = 0.001
    while not stop.is_set():
        part = pipe.read(8192)
        if part is None:  # No data yet. An empty byte string means EOF.
            if os.name == 'nt':
                # Windows select() accepts only sockets. Back off on quiet pipes.
                stop.wait(delay)
                delay = min(0.05, 2 * delay)
            else:
                ready.poll(100)
        elif not part:
            return
        else:
            delay = 0.001
            yield part


def _drain_output(pipe, tail, run_id, flags, stop=None):
    def read_output():
        chunks = _pipe_chunks(pipe, stop) if stop is not None else iter(lambda: pipe.read(8192), b'')
        for part in chunks:
            # The extra byte distinguishes an exact fit from a truncated excerpt.
            tail.extend(part)
            del tail[:max(0, len(tail) - OUTPUT_LIMIT - 1)]
            yield part

    parts = read_output()
    try:
        remaining = max(0, int(os.environ.get('WFS_RUN_LOG_MAX_BYTES', str(5 * 1024 * 1024))))
        with run_path(run_id, 'log').open('wb') as log:
            for part in parts:
                flags['truncated'] |= len(part) > remaining
                if remaining:
                    written = log.write(part[:remaining])
                    log.flush()
                    remaining -= written
    except Exception:
        flags['error'] = True
        logger.exception('live log write unavailable: %s', run_id)
        # Continue collecting the tail even if the file cannot be opened or written.
        try:
            for _ in parts:
                pass
        except (OSError, ValueError):
            pass
    finally:
        pipe.close()


def release_reservation(reservation):
    runnings.remove(reservation)
    from app.bootstrap.execution_requests import wake
    wake()


def execute_py(path, PID, task_name='', dir_name='', timeout_seconds=0, group_name='', folder_name='', python_executable='', max_instances=1, reservation=None, run_id=None, limits=None, scheduled_time=None, *, queued_record=None):
    from app.bootstrap import admission
    from app.bootstrap.operations import touch_run, forget_run_heartbeat
    current = queued_record
    start = None
    output = ''
    state = 1
    cause = ''
    process = reader = guard = None
    cleanup_pending = False
    protected = False
    output_tail = bytearray()
    flags = {'truncated': False, 'error': False}
    limits = limits or {}
    from app.bootstrap.operational_policy import load as operational_policy
    runtime_policy = None
    try:
        # 手动和队列派发进入此函数前已经预留名额，首次读策略也必须在清理范围内。
        with admission.lock:
            draining = admission.maintenance()['enabled']
            if reservation is None and not draining:
                runtime_policy = operational_policy('task', PID)
                reservation = runnings.claim(PID, max(1, int(max_instances or 1)), group_name,
                                             long_task=runtime_policy.get('long_task', False))
        if not run_id:
            current = create_run(PID, task_name, dir_name=dir_name, group_name=group_name,
                                 folder_name=folder_name, scheduled_time=scheduled_time, return_record=True)
            run_id = current['run_id']
        elif current is None:
            current = read_run(run_id)
        if draining or reservation is None:
            state = SKIPPED
            output = ('维护模式：本次计划未启动，恢复后不会自动补跑。' if draining
                      else runnings.capacity_reason(PID, max_instances, group_name, long_task=runtime_policy.get('long_task', False)))
            return
        start = business_now()
        provenance = execution_version(path, python_executable)
        if current.get('expected_entry_sha256') and provenance['entry_sha256'] != current['expected_entry_sha256']:
            raise ValueError('历史入口校验值已变化。')
        planned = datetime.datetime.fromisoformat(current.get('scheduled_time') or current['created_at'])
        current.update(code_version=provenance, start_delay_seconds=max(0, (start - planned).total_seconds()))
        if runnings.is_cancelled(reservation):
            state, output = -15, 'Task stopped before execution.'
        else:
            entry = Path(path).resolve()
            task_root = entry.parent
            if provenance.get('task_release'):
                from app.bootstrap.task_packages import storage_root
                relative_entry = entry.relative_to(storage_root().resolve())
                task_root = storage_root().resolve().joinpath(*relative_entry.parts[:4])
            child_env = os.environ.copy()
            runtime_policy = runtime_policy or operational_policy('task', PID)
            protected = runtime_policy.get('failure_pause', False)
            current['failure_thresholds'] = [runtime_policy.get('failure_warn', 3), runtime_policy.get('failure_high', 5)]
            import json
            parameters = current.get('parameters', runtime_policy['parameters'])
            business_date = current.get('business_date') or ''
            child_env['WFS_PARAMETERS_JSON'] = json.dumps(parameters, ensure_ascii=True)
            child_env['WFS_BUSINESS_DATE'] = business_date
            child_env['WFS_EXECUTION_SOURCE'] = current.get('original_source') or current.get('source', 'scheduled')
            current.update(parameters=parameters, business_date=business_date)
            child_env['PYTHONIOENCODING'] = 'utf-8'
            if provenance.get('task_release'):
                child_env['PYTHONDONTWRITEBYTECODE'] = '1'
            # Business output has a stable home across code updates/rollbacks.
            from app.bootstrap.global_vars import DATA_DIR
            import re
            if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,199}', str(PID)):
                data_dir = Path(DATA_DIR) / ('trial-data' if current.get('source')=='trial' else 'task-data') / PID
                data_dir.mkdir(parents=True, exist_ok=True)
                child_env['WFS_TASK_DATA_DIR'] = str(data_dir.resolve())
                child_env['WFS_TASK_ID'] = PID
                from app.bootstrap.task_artifacts import output_directory
                _, _, output_dir = output_directory(PID, run_id, create=True,trial=current.get('source')=='trial')
                child_env['WFS_OUTPUT_DIR'] = str(output_dir.resolve())
                child_env['WFS_RUN_ID'] = run_id
                child_env['WFS_TASK_ROOT'] = str(task_root)
                current['output_layout'] = 'per-run-v1'
            from app.bootstrap.connection_settings import task_database_key
            database_key = task_database_key()
            for key in ('WFS_SECRET_KEY', 'WFS_CONNECTIONS_KEY', 'WFS_TASK_DATABASE_KEY', 'WFS_ADMIN_PASSWORD_HASH', 'WFS_USERS_JSON','WFS_GITLAB_WEBHOOK_TOKEN'):
                child_env.pop(key, None)
            restricted = admission.connection_environment(PID)
            if current.get('source')=='trial':
                from app.bootstrap.connection_settings import business_profile
                mapping = current.get('test_connections', runtime_policy['test_connections'])
                current['test_connections'] = mapping
                selected={}
                for original,test in mapping.items():
                    profile=business_profile(test)
                    if not profile or not profile.get('enabled',True): raise ValueError('测试连接不可用：'+test)
                    selected[original]={**profile,'id':original}
                restricted=json.dumps(selected,ensure_ascii=True)
            child_env.pop('WFS_TASK_CONNECTIONS_JSON', None)
            if restricted is not None:
                allowed_env = {'PATH','HOME','USER','LOGNAME','LANG','LC_ALL','LC_CTYPE','TZ',
                    'TMPDIR','TMP','TEMP','SYSTEMROOT','WINDIR','COMSPEC','PATHEXT','USERPROFILE',
                    'APPDATA','LOCALAPPDATA','HOMEDRIVE','HOMEPATH','PYTHONPATH','PYTHONIOENCODING',
                    'PYTHONDONTWRITEBYTECODE','WFS_ENV','WFS_DATA_DIR','WFS_TASK_ID',
                    'WFS_TASK_ROOT','WFS_TASK_DATA_DIR','WFS_OUTPUT_DIR','WFS_RUN_ID',
                    'WFS_PARAMETERS_JSON','WFS_BUSINESS_DATE','WFS_EXECUTION_SOURCE'}
                child_env = {key:value for key,value in child_env.items() if key.upper() in allowed_env}
                child_env['WFS_TASK_CONNECTIONS_JSON'] = restricted
            elif database_key:
                child_env['WFS_TASK_DATABASE_KEY'] = database_key
            sdk_root=None
            if provenance.get('shared_sdk_package'):
                sdk_root=Path(python_executable).parent.parent
            elif provenance.get('shared_sdk_sha256'):
                from app.bootstrap.shared_sdk import verify
                sdk_root=task_root.parent/'shared-sdk'
                if not verify(task_root.parent,provenance['shared_sdk_sha256']): raise ValueError('公共 SDK 快照校验失败。')
            if restricted is None:
                from app.bootstrap.global_vars import CONFIG_DIR
                child_env['WFS_TASK_CONFIG_DIR']=str(CONFIG_DIR)
            else: child_env.pop('WFS_TASK_CONFIG_DIR',None)
            child_env['PYTHONPATH'] = '' if provenance.get('shared_sdk_package') else str(sdk_root) if sdk_root else os.pathsep.join(filter(None,(str(BASE_DIR.parent),child_env.get('PYTHONPATH'))))
            command = [python_executable or sys.executable, '-u', str(Path(__file__).with_name('worker.py')),
                       '--memory-mb', str(_resource_limit(limits, 'memory_mb', 'WFS_TASK_MEMORY_MB', 0)),
                       '--cpu-seconds', str(_resource_limit(limits, 'cpu_seconds', 'WFS_TASK_CPU_SECONDS', 0)),
                       '--file-mb', str(_resource_limit(limits, 'file_mb', 'WFS_TASK_FILE_MB', 100)),
                       '--task-root', str(task_root), str(entry)]
            kwargs = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP, 'executable': command[0]} if os.name == 'nt' else {'start_new_session': True}
            isolated_unit=None
            if runtime_policy['isolation']=='systemd':
                from app.bootstrap.task_isolation import wrapper
                command,child_env,isolated_unit=wrapper(command,child_env,task_root,sdk_root,data_dir,output_dir,run_id,runtime_policy['resources'])
                current['systemd_unit'] = isolated_unit
            # 在任何业务进程启动之前，一并保存版本、参数、输出目录与隔离单元。
            current = update_run(run_id, active_record=current)
            from app.bootstrap.dispatch_control import wait_for_launch
            def launch():
                nonlocal launched
                if current.get('downtime'):
                    # wait_for_launch holds the admission lock through Popen.
                    from app.bootstrap.downtime import check_maintenance
                    check_maintenance(current['scheduled_time'])
                if PID in runnings.cleanup_tasks().values():
                    raise LaunchCancelled('此前进程清理未确认，暂缓再次启动。')
                child = subprocess.Popen(command, cwd=str(task_root), stdin=subprocess.DEVNULL,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0, shell=False, env=child_env, **kwargs)
                launched = time.monotonic()
                runnings.set_process(reservation, PID, child.pid)
                return child
            # The spacing reservation and Popen are atomic with maintenance and other starts.
            launched = None
            launch_by = current.get('queue_expires_at', '')
            if runtime_policy.get('launch_timeout_seconds'):
                cutoff = datetime.datetime.fromisoformat(current['created_at']) + datetime.timedelta(
                    seconds=runtime_policy['launch_timeout_seconds'])
                launch_by = min(launch_by, str(cutoff)) if launch_by else str(cutoff)
            process = wait_for_launch(reservation, launch_by, launch)
            start = business_now()
            # Keep launch evidence even if the running checkpoint fails and cleanup
            # has to write the terminal record from memory.
            current.update(process_id=process.pid, start_time=str(start),
                           start_delay_seconds=max(0, (start - planned).total_seconds()))
            if isolated_unit:
                from app.bootstrap.task_isolation import register
                register(process.pid, isolated_unit)
            if timeout_seconds:
                guard = process_guard.Deadline(process, launched + timeout_seconds, kill_process,
                                               lambda: runnings.is_cancelled(reservation))
            try:
                current['process_identity'] = Path(f'/proc/{process.pid}/stat').read_text().split()[21] if os.name != 'nt' else ''
            except FileNotFoundError:
                if process.poll() is None:
                    raise
            # Drain before blocking on telemetry so a full pipe cannot consume the deadline.
            stop_reader = threading.Event()
            reader = threading.Thread(target=_drain_output, args=(process.stdout, output_tail, run_id, flags, stop_reader), daemon=True)
            reader.start()
            if current.get('source') == 'scheduled':
                from app.bootstrap.runtime_metrics import capacity_event
                capacity_event('started', business_at=start, planned=current.get('scheduled_time'))
            current = update_run(run_id, active_record=current, status='running')
            if current.get('source') != 'trial':
                record_task_start(PID, task_name, group_name, folder_name, start)
                from app.bootstrap.runtime_metrics import record_delay
                record_delay('task:start_delay', current.get('scheduled_time') or current['created_at'], start)
            heartbeat = time.monotonic()
            while True:
                cancelled = runnings.is_cancelled(reservation)
                if guard and guard.expired.is_set():
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass  # The final cleanup below always escalates to SIGKILL.
                    break
                if cancelled:
                    state, cause, output = _exit_result(None, True, runnings.shutting_down(reservation))
                    kill_process(process.pid)
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        kill_process(process.pid, force=True)
                        process.wait(timeout=5)
                    break
                if time.monotonic() - heartbeat >= 5:
                    touch_run(run_id)
                    heartbeat = time.monotonic()
                try:
                    code = process.wait(timeout=0.2)
                    # A cancellation may have sent SIGTERM while wait() was blocked.
                    state, cause, output = _exit_result(code, runnings.is_cancelled(reservation),
                                                        runnings.shutting_down(reservation))
                    break
                except subprocess.TimeoutExpired:
                    continue
    except LaunchExpired as exc:
        state, cause, output = MISSED, 'launch_timeout', str(exc)
        start = None
        if current.get('source') == 'scheduled':
            from app.bootstrap.runtime_metrics import capacity_event
            capacity_event('expired')
    except (LaunchCancelled, admission.PlanCancelled) as exc:
        state, output = -15, str(exc)
    except admission.MaintenanceClosed:
        state, output = SKIPPED, '维护模式：本次计划未启动，恢复后不会自动补跑。'
    except Exception as exc:
        if cause not in ('timeout', 'cancelled', 'scheduler_shutdown'):
            state = 1
            cause = 'launch_error' if process is None else 'executor_error'
            output = str(exc)
        if start is None:
            output = '启动前检查失败，业务进程未启动。'
            raise
        logger.exception('task execution failed: %s', PID)
    finally:
        if guard:
            guard.close()
            if guard.expired.is_set():
                state, cause, output = -9, 'timeout', f'Task exceeded TIMEOUT_SECONDS={timeout_seconds}.'
        if process is not None:
            try:
                if process.poll() is None or os.name != 'nt':
                    kill_process(process.pid, force=True)
                process.wait(timeout=5)
            except Exception:
                logger.exception('process cleanup failed: %s', PID)
                cleanup_pending = True
            if cleanup_pending or cause in ('timeout', 'cancelled', 'scheduler_shutdown', 'executor_error'):
                cleanup_pending = not process_guard.stopped(current)
                if cleanup_pending:
                    runnings.block_cleanup(PID, run_id)
                    output += ' 进程清理尚未确认，该任务暂缓再次启动。'
            try:
                if reader is not None and reader.ident is not None:
                    reader.join(timeout=_LOG_DRAIN_TIMEOUT)
                    if reader.is_alive():
                        flags['error'] = True
                        stop_reader.set()
                        reader.join(timeout=1)
                elif process.stdout:
                    # Thread creation failed. No reader owns this pipe.
                    flags['error'] = True
                    process.stdout.close()
            except Exception:
                flags['error'] = True
                logger.exception('log reader cleanup failed: %s', PID)
        if reservation is not None:
            if state == -15 and runnings.shutting_down(reservation):
                state, cause, output = _exit_result(None, True, True)
            if protected:
                # Hold only the slot until failure statistics commit. The OS may
                # already reuse the PID, so cancellation must no longer signal it.
                runnings.set_process(reservation, PID, None)
            else:
                release_reservation(reservation)
        if run_id:
            end = business_now()
            try:
                if process is not None and current.get('source') != 'trial':
                    record_task_end(PID, start, end)
            except Exception:
                logger.exception('timeline completion failed')
            status = state_status(state)
            if not output and state:
                output = f'Process exited with code {state}.'
            try:
                raw_code = process.returncode if process is not None else None
                retry_pending = (not cleanup_pending and cause == 'script_error' and current.get('source') != 'trial'
                                 and not current.get('replay_of') and bool((current.get('code_version') or {}).get('task_release')))
                record = update_run(run_id, active_record=current, status=status, state=state,
                                    exit_cause=cause or status, exit_code=raw_code, retry_pending=retry_pending,
                                    cleanup_pending=cleanup_pending,
                                    exit_signal=-raw_code if os.name != 'nt' and raw_code is not None and raw_code < 0 else None,
                                    start_time=str(start) if start else '', end_time=str(end), reason=output,
                                    log_truncated=flags['truncated'], log_error=flags['error'])
                complete_run(record, failure_tail=bytes(output_tail) if status in ('failed', 'timed_out') and output_tail else None)
            except Exception:
                logger.exception('execution completion journal failed: %s', run_id)
            finally:
                forget_run_heartbeat(run_id)
        if protected and reservation is not None:
            release_reservation(reservation)
    return state
