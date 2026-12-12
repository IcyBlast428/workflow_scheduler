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

from app.bootstrap.execution_state import SKIPPED, MISSED
from app.bootstrap.dispatch_control import LaunchExpired, LaunchCancelled
from app.bootstrap.code_version import execution_version
from app.bootstrap.global_vars import BASE_DIR, runnings
from app.bootstrap.system_metrics import record_task_end, record_task_start
from app.bootstrap.operations import OUTPUT_LIMIT, create_run, update_run, run_path, read_run, save_history, now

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
    process = reader = None
    output_tail = bytearray()
    flags = {'truncated': False, 'error': False}
    limits = limits or {}
    try:
        # 手动和队列派发进入此函数前已经预留名额，首次读策略也必须在清理范围内。
        with admission.lock:
            draining = admission.maintenance()['enabled']
            if reservation is None and not draining:
                reservation = runnings.claim(PID, max(1, int(max_instances or 1)), group_name)
        if not run_id:
            current = create_run(PID, task_name, dir_name=dir_name, group_name=group_name,
                                 folder_name=folder_name, scheduled_time=scheduled_time, return_record=True)
            run_id = current['run_id']
        elif current is None:
            current = read_run(run_id)
        if draining or reservation is None:
            state = SKIPPED
            output = ('维护模式：本次计划未启动，恢复后不会自动补跑。' if draining
                      else runnings.capacity_reason(PID, max_instances, group_name))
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
            from app.bootstrap.operational_policy import load as operational_policy
            runtime_policy=operational_policy('task',PID)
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
                child = subprocess.Popen(command, cwd=str(task_root), stdin=subprocess.DEVNULL,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0, shell=False, env=child_env, **kwargs)
                runnings.set_process(reservation, PID, child.pid)
                return child
            # The spacing reservation and Popen are atomic with maintenance and other starts.
            process = wait_for_launch(reservation,current.get('queue_expires_at',''),launch)
            start = business_now()
            # Keep launch evidence even if the running checkpoint fails and cleanup
            # has to write the terminal record from memory.
            current.update(process_id=process.pid, start_time=str(start),
                           start_delay_seconds=max(0, (start - planned).total_seconds()))
            if current.get('source') == 'scheduled':
                from app.bootstrap.runtime_metrics import capacity_event
                capacity_event('started', business_at=start, planned=current.get('scheduled_time'))
            if isolated_unit:
                from app.bootstrap.task_isolation import register
                register(process.pid, isolated_unit)
            current['process_identity'] = Path(f'/proc/{process.pid}/stat').read_text().split()[21] if os.name != 'nt' else ''
            current = update_run(run_id, active_record=current, status='running')
            if current.get('source') != 'trial':
                record_task_start(PID, task_name, group_name, folder_name, start)
                from app.bootstrap.runtime_metrics import record_delay
                record_delay('task:start_delay', current.get('scheduled_time') or current['created_at'], start)
            stop_reader = threading.Event()
            reader = threading.Thread(target=_drain_output, args=(process.stdout, output_tail, run_id, flags, stop_reader), daemon=True)
            reader.start()
            deadline = time.monotonic() + timeout_seconds if timeout_seconds else None
            heartbeat = time.monotonic()
            while True:
                cancelled = runnings.is_cancelled(reservation)
                timed_out = deadline is not None and time.monotonic() >= deadline
                if cancelled or timed_out:
                    state = -15 if cancelled else -9
                    output = 'Task stopped by administrator.' if cancelled else f'Task exceeded TIMEOUT_SECONDS={timeout_seconds}.'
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
                    state = process.wait(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    continue
    except LaunchExpired as exc:
        state, output = MISSED, str(exc)
        if current.get('source') == 'scheduled':
            from app.bootstrap.runtime_metrics import capacity_event
            capacity_event('expired')
    except LaunchCancelled as exc:
        state, output = -15, str(exc)
    except admission.MaintenanceClosed:
        state, output = SKIPPED, '维护模式：本次计划未启动，恢复后不会自动补跑。'
    except Exception as exc:
        state = 1
        if start is None:
            output = '启动前检查失败，业务进程未启动。'
            raise
        output = str(exc)
        logger.exception('task execution failed: %s', PID)
    finally:
        if process is not None:
            try:
                if process.poll() is None or os.name != 'nt':
                    kill_process(process.pid, force=True)
                process.wait(timeout=5)
            except Exception:
                logger.exception('process cleanup failed: %s', PID)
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
            release_reservation(reservation)
        if run_id:
            end = business_now()
            try:
                if process is not None and current.get('source') != 'trial':
                    record_task_end(PID, start, end)
            except Exception:
                logger.exception('timeline completion failed')
            status = {0: 'success', -9: 'timed_out', -15: 'cancelled', SKIPPED:'skipped', MISSED:'missed'}.get(state, 'failed')
            if not output and state:
                output = f'Process exited with code {state}.'
            try:
                record = update_run(run_id, active_record=current, status=status, state=state,
                                    start_time=str(start) if start else '', end_time=str(end), reason=output,
                                    log_truncated=flags['truncated'], log_error=flags['error'])
                from app.bootstrap.execution_requests import retry_result
                retry_result(record)
                if status in ('failed', 'timed_out') and output_tail:
                    save_history(record, failure_tail=bytes(output_tail))
                else:
                    save_history(record)
            except Exception:
                logger.exception('execution completion journal failed: %s', run_id)
            finally:
                forget_run_heartbeat(run_id)
    return state
