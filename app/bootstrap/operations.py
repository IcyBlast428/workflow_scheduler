"""Durable execution journal, audit and housekeeping for the single scheduler."""
from app.bootstrap.timebase import business_now

import datetime as dt
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
import uuid
import signal
import shutil
from app.bootstrap import journal, recovery_files
from app.bootstrap.execution_state import is_failure

from app.bootstrap.database import GaussDB
from app.bootstrap.global_vars import DATA_DIR

logger = logging.getLogger(__name__)
TERMINAL = {'success', 'failed', 'timed_out', 'cancelled', 'interrupted', 'skipped', 'missed'}
_locks = journal._locks
_heartbeats = {}
_heartbeat_lock = threading.Lock()
_directory = Path(DATA_DIR) / 'executions'
_started = False
_start_lock = threading.Lock()
_lease = None
_service_state = {'ready': False, 'error': '', 'heartbeat': ''}
_audit_order = recovery_files.ReplayOrder()


def now():
    return business_now().isoformat(' ', timespec='microseconds')


def touch_run(run_id):
    """Refresh live telemetry without rewriting the recoverable execution state."""
    with _heartbeat_lock:
        _heartbeats[run_id] = now()


def forget_run_heartbeat(run_id):
    with _heartbeat_lock:
        _heartbeats.pop(run_id, None)


def _with_heartbeat(record):
    if record['status'] == 'running':
        with _heartbeat_lock:
            heartbeat = _heartbeats.get(record['run_id'])
        if heartbeat and heartbeat > (record.get('heartbeat') or ''):
            return {**record, 'heartbeat': heartbeat}
    return record


def run_path(run_id, suffix='json'):
    if not re.fullmatch(r'[a-f0-9]{32}', str(run_id)):
        raise ValueError('invalid execution identifier')
    if suffix == 'json':
        return _directory / f'{run_id}.json'  # JSON outage-recovery location.
    record = journal.read(_directory, run_id)
    relative = record.get('log_path') if record else f'{run_id}.{suffix}'
    path = (_directory / relative).resolve()
    path.relative_to(_directory.resolve())
    if suffix == 'log':
        path.parent.mkdir(parents=True, exist_ok=True)
    return path


def read_run(run_id):
    run_path(run_id)  # Validate before touching the index.
    indexed = journal.read(_directory, run_id)
    if indexed is not None:
        return _with_heartbeat(indexed)
    with GaussDB() as db:
        rows = db.execute_query_sql('SELECT payload FROM wfs_executions WHERE run_id=?', params=(run_id,))
    if not rows:
        raise ValueError('execution not found')
    return _with_heartbeat(json.loads(rows[0][0]))


def _persist_record(record):
    """每个检查点只落一次恢复文件，执行表与恢复索引一起提交。"""
    return journal.write(_directory, record, TERMINAL, sync_execution=True)


def update_run(run_id, persist=True, *, active_record=None, **changes):
    """普通更新读最新记录。独占执行器可用上次检查点，在断库期间继续写恢复文件。"""
    with journal.run_lock(run_id):
        if active_record is None:
            record = read_run(run_id)
        else:
            if (active_record['run_id'] != run_id or active_record['status'] not in ('queued', 'running')
                    or not persist):
                raise ValueError('Invalid active execution checkpoint')
            record = dict(active_record)
        record.update(changes, heartbeat=now())
        if record['status'] in TERMINAL:
            forget_run_heartbeat(run_id)
        if persist:
            _persist_record(record)
        else:
            journal.write(_directory, record, TERMINAL)
        return record


def create_run(pid, name='', source='scheduled', actor='scheduler', *, return_record=False, **fields):
    _directory.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(_directory).free < int(os.environ.get('WFS_MIN_FREE_MB','100')) * 1024 * 1024:
        raise RuntimeError('日志目录剩余空间不足，暂不启动新执行。')
    run_id = uuid.uuid4().hex
    record = dict(run_id=run_id, pid=pid, task_name=name or pid, source=source, actor=actor,
                  status='queued', created_at=now(), start_time='', end_time='', heartbeat=now(),
                  process_id=None, state=None, reason='', log_truncated=False, history_saved=False,
                  scheduler_pid=os.getpid(), **fields)
    _persist_record(record)
    return record if return_record else run_id


def list_runs(pid=None, limit=50):
    limit = min(100, max(1, int(limit)))
    rows = []
    try:
        with GaussDB() as db:
            sql = 'SELECT payload FROM wfs_executions'
            params = []
            if pid:
                sql += ' WHERE pid=?'
                params.append(pid)
            rows = db.execute_query_sql(sql + ' ORDER BY created_at DESC LIMIT ?', params=tuple(params + [limit]))
    except Exception:
        logger.exception('execution listing uses local journal while database is unavailable')
    records = {item['run_id']: item for row in rows for item in [json.loads(row[0])]}
    recent = {record['run_id']: record for record in journal.recent(_directory, pid, limit)}
    records.update(journal.read_many(_directory, records.keys() - recent.keys()))
    for run_id, record in recent.items():
        records[run_id] = journal.read_spooled(_directory, run_id) or record
    return [_with_heartbeat(record) for record in
            sorted(records.values(), key=lambda item: item['created_at'], reverse=True)[:limit]]


def read_log(run_id, offset=0):
    record = read_run(run_id)
    path = run_path(run_id, 'log')
    size = path.stat().st_size if path.is_file() else 0
    offset = max(0, size - 64 * 1024) if offset == 'tail' else min(size, max(0, int(offset)))
    data = b''
    if path.is_file():
        with path.open('rb') as source:
            source.seek(offset)
            data = source.read(64 * 1024)
            # A tail/page may begin within a multibyte character.
            if offset:
                while data and data[0] & 0xc0 == 0x80:
                    data = data[1:]
                    offset += 1
            # Do not split a valid UTF-8 character between polling responses.
            import codecs
            decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
            content = decoder.decode(data, final=record['status'] in TERMINAL and source.tell() >= path.stat().st_size)
            pending = decoder.getstate()[0]
            if pending:
                data = data[:-len(pending)]
    if not path.is_file():
        content = ''
    return dict(record=record, content=content, start_offset=offset, log_size=size,
                log_unavailable=not path.is_file(), next_offset=offset + len(data),
                has_more=path.is_file() and path.stat().st_size > offset + len(data))


OUTPUT_LIMIT = 63 * 1024


def _history_output(record, failure_tail=None):
    """Prefer the live error tail. Retries can still seek the retained log on disk."""
    failure = record['status'] in ('failed', 'timed_out')
    incomplete = record.get('log_truncated') or record.get('log_error')
    raw = b''
    if failure and failure_tail is not None:
        raw = failure_tail
    else:
        try:
            with run_path(record['run_id'], 'log').open('rb') as log:
                if failure:
                    size = log.seek(0, os.SEEK_END)
                    log.seek(max(0, size - OUTPUT_LIMIT - 1))
                raw = log.read(OUTPUT_LIMIT + 1)
        except FileNotFoundError:
            # A skipped or rejected launch may legitimately have no output file.
            incomplete = incomplete or bool(record.get('process_id'))
        except Exception:
            # A log path lookup or read failure must not block terminal accounting.
            logger.warning('Execution log unavailable for %s', record['run_id'], exc_info=True)
            incomplete = True
    if len(raw) > OUTPUT_LIMIT:
        raw = raw[-OUTPUT_LIMIT:] if failure else raw[:OUTPUT_LIMIT]
        incomplete = True
    # Both the file cap and the excerpt boundary can cut through a UTF-8 character.
    text = raw.decode('utf-8', errors='ignore').replace('\x00', '\u2400')
    output = (record.get('reason') or '') + '\n' + text
    if incomplete:
        output += '\nTask output excerpt is incomplete.'
    return output


def complete_run(record, *, failure_tail=None):
    """History/notifications and retry admission have independent completion markers."""
    from app.bootstrap.execution_requests import retry_result
    run_id = record['run_id']
    # A legacy pending failure predates the separate marker. Save its intent before
    # completing history so a restart between the two steps cannot lose the retry.
    if ('retry_pending' not in record and record['status'] == 'failed' and not record.get('history_saved')
            and (record.get('code_version') or {}).get('task_release')):
        record = update_run(run_id, retry_pending=True)
    if not record.get('history_saved'):
        save_history(record, failure_tail=failure_tail)
    if record.get('retry_pending'):
        try:
            retry_result(record)
            # Re-read under the run lock to preserve any completed history checkpoint.
            update_run(run_id, retry_pending=False)
        except Exception:
            logger.warning('Automatic retry admission deferred: %s', run_id, exc_info=True)
            return False
    return True


def save_history(record, *, failure_tail=None):
    """Idempotent completion: inserts and statistics update share a transaction."""
    if record.get('history_saved') or record['status'] not in TERMINAL:
        return
    if record.get('source')=='trial':
        update_run(record['run_id'],history_saved=True)
        return
    try:
        output = _history_output(record, failure_tail)
        from app.bootstrap.storage_policy import history_excerpt
        # 数据库摘要与告警输入分开：缩小历史占用不应同步削减告警排障内容。
        excerpt = history_excerpt(record, output)
        stored_end = None
        with GaussDB() as db:
            db.begin_transaction()
            try:
                if not db.execute_query_sql('SELECT 1 FROM wfs_run_history WHERE id=?', params=(record['run_id'],)):
                    db.execute_sql('INSERT INTO wfs_run_history(id,pid,taskname,dirname,group_name,folder_name,state,tasklog,start_time,end_time) VALUES(?,?,?,?,?,?,?,?,?,?)',
                                   params=(record['run_id'], record['pid'], record['task_name'], record.get('dir_name',''), record.get('group_name',''), record.get('folder_name',''), record.get('state',1), excerpt, record.get('start_time') or record['created_at'], record['end_time']))
                    if record.get('state') == 0:
                        db.execute_sql('UPDATE wfs_job_stats SET last_status=0, last_sms_alarm=NULL, failed_times=0 WHERE pid=?', params=(record['pid'],))
                    elif not is_failure(record.get('state')):
                        db.execute_sql('UPDATE wfs_job_stats SET last_status=? WHERE pid=?', params=(record.get('state'), record['pid']))
                    else:
                        db.execute_sql('UPDATE wfs_job_stats SET last_status=?, failed_times=failed_times+1 WHERE pid=?', params=(record.get('state',1), record['pid']))
                    from app.bootstrap.run_summary import summarize_row
                    # Old GaussDB schemas use timestamp(0); read the stored key
                    # rather than comparing an unrounded microsecond timestamp.
                    stored_end = db.execute_query_sql('SELECT end_time FROM wfs_run_history WHERE id=?',params=(record['run_id'],))[0][0]
                    summarize_row(db, record['run_id'], record['pid'], record.get('state'), stored_end)
                    from app.bootstrap.notifications import enqueue_result
                    enqueue_result(db, record, output)
                db.set_commit()
            except Exception:
                db.set_rollback()
                raise
        # A recovered completion can belong to an already closed matrix bucket.
        if stored_end is not None:
            from app.bootstrap.matrix_history import invalidate as invalidate_timeline
            invalidate_timeline(stored_end)
        # 事务提交后才标记完成；标记写入失败时仍可按 run_id 幂等补记。
        update_run(record['run_id'], history_saved=True)
        from app.bootstrap.snapshot_cache import invalidate
        invalidate()
    except Exception:
        logger.exception('completion retained for retry: %s', record['run_id'])


def _insert_audit(db, entry):
    values = tuple(entry[key] for key in ('id', 'actor', 'action', 'target', 'outcome', 'details', 'created_at'))
    db.execute_sql('INSERT INTO wfs_audit(id,actor,action,target,outcome,details,created_at) VALUES(?,?,?,?,?,?,?)',
                   params=values)


def audit(actor, action, target, outcome='success', details=''):
    entry = dict(id=uuid.uuid4().hex, actor=actor or 'unknown', action=action, target=target or '',
                 outcome=outcome, details=str(details)[:4000], created_at=now())
    try:
        with GaussDB() as db:
            _insert_audit(db, entry)
    except Exception:
        logger.exception('audit write deferred')
        recovery_files.write_json(Path(DATA_DIR) / 'audit-spool', entry['id'], entry)


def _recover_audits(batch):
    directory = Path(DATA_DIR) / 'audit-spool'
    for identifier in _audit_order.candidates(directory, batch):
        path = directory / (identifier + '.json')
        try:
            with recovery_files.open_shared_read(path) as stream:
                entry = json.load(stream)
            if not isinstance(entry, dict) or entry.get('id') != identifier:
                raise ValueError('audit ID does not match recovery file')
            with GaussDB() as db:
                # A lost reply or a locked file after commit can leave a duplicate.
                if not db.execute_query_sql('SELECT 1 FROM wfs_audit WHERE id=?', params=(identifier,)):
                    _insert_audit(db, entry)
            path.unlink(missing_ok=True)
        except Exception:
            _audit_order.defer(directory, identifier)
            logger.exception('audit recovery failed: %s', identifier)


def mark_ready(error=''):
    _service_state.update(ready=not bool(error), error=str(error), heartbeat=now())


def service_state():
    from app.bootstrap.scheduler_health import monitor
    return dict(_service_state, progress=monitor.snapshot())


def _recover_record(record):
    if record['status'] in TERMINAL:
        return
    if record.get('systemd_unit'):
        from app.bootstrap.task_isolation import stop, unit_name
        if record['systemd_unit'] == unit_name(record['run_id']):
            stop(record['systemd_unit'])
    process_id = record.get('process_id')
    if process_id and os.name != 'nt':
        proc = Path(f'/proc/{process_id}')
        try:
            # PID 可能已被系统重用，启动标识和 worker 命令同时匹配才清理进程组。
            if proc.exists() and record.get('process_identity') == proc.joinpath('stat').read_text().split()[21] and b'worker.py' in proc.joinpath('cmdline').read_bytes():
                os.killpg(process_id, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            logger.warning('orphan process cleanup unavailable: %s', process_id)
    result = update_run(record['run_id'], status='interrupted', state=-1, exit_cause='scheduler_restart',
                        end_time=now(), reason='调度服务重启，执行未正常完成；请确认业务数据后再补跑。')
    save_history(result)


def _reconcile_configuration():
    from app.bootstrap.core import _configuration_lock, aps_start
    # Serialize the check and refresh with recycle/restore. A recycled task's
    # disabled configuration remains in the database for a future restore.
    with _configuration_lock:
        with GaussDB() as db:
            pending = db.execute_query_sql(
                'SELECT c.pid, t.payload FROM wfs_task_config c '
                'LEFT JOIN wfs_config_application a ON c.pid=a.pid '
                'LEFT JOIN wfs_package_tasks t ON c.pid=t.pid '
                'WHERE a.pid IS NULL OR c.version<>a.version OR a.status<>?',
                params=('applied',),
            )
        for pid, task_payload in pending:
            try:
                if task_payload and json.loads(task_payload).get('deleted_at'):
                    continue
                aps_start(task_pid=pid, action='refresh')
            except Exception:
                logger.exception('configuration reconciliation failed: %s', pid)


def _recover_active():
    """Before accepting new work, reconcile both indexes and every local recovery file."""
    with GaussDB() as db:
        rows = db.execute_query_sql("SELECT run_id FROM wfs_executions WHERE status IN ('running','queued')")
    from app.bootstrap.global_vars import runnings
    for record in journal.cleanup_pending(_directory):
        if record.get('cleanup_pending'):
            runnings.block_cleanup(record['pid'], record['run_id'])
    run_ids = dict.fromkeys(run_id for (run_id,) in rows)
    active = journal.active(_directory, spool_limit=None, strict=True)
    run_ids.update(dict.fromkeys(record['run_id'] for record in active))
    for run_id in run_ids:
        with journal.run_lock(run_id):
            _recover_record(read_run(run_id))


def _prune_config_versions(db, keep, batch):
    # Fetch only expired keys and bound work even for a long-neglected task.
    rows = db.execute_query_sql(
        'SELECT v.pid,v.version FROM wfs_task_config c JOIN wfs_config_versions v ON v.pid=c.pid '
        'WHERE c.version>? AND v.version<=c.version-? ORDER BY v.pid,v.version LIMIT ?',
        params=(keep, keep, batch))
    for offset in range(0, len(rows), 200):
        keys = rows[offset:offset + 200]
        predicate = ' OR '.join('(pid=? AND version=?)' for _ in keys)
        db.execute_sql('DELETE FROM wfs_config_versions WHERE ' + predicate,
                       params=tuple(value for row in keys for value in row))


def maintenance(recover=False):
    batch = max(1, min(5000, int(os.environ.get('WFS_MAINTENANCE_BATCH', '500'))))
    began = time.monotonic()
    # Only startup owns orphan recovery. The periodic worker can replay live runs.
    journal.recover_pending(_directory, TERMINAL, batch)
    if recover:
        _recover_active()
        return

    deadline = began + max(1, int(os.environ.get('WFS_MAINTENANCE_SECONDS', '10')))
    processed = 0
    # Files have already had their own bounded pass above. Never restage a
    # failed file from an older SQL row or retry it twice in this pass.
    for record in journal.pending(_directory, batch, include_spooled=False):
        if time.monotonic() >= deadline:
            break
        try:
            with journal.run_lock(record['run_id']):
                if run_path(record['run_id']).exists():
                    journal.defer(_directory, record['run_id'], seconds=300)
                    continue
                record = read_run(record['run_id'])
                if record.get('cleanup_pending'):
                    from app.bootstrap import process_guard
                    from app.bootstrap.global_vars import runnings
                    if process_guard.stopped(record):
                        record = update_run(record['run_id'], cleanup_pending=False, cleanup_confirmed_at=now(),
                                            reason=record['reason'].removesuffix(' 进程清理尚未确认，该任务暂缓再次启动。'))
                        runnings.confirm_cleanup(record['run_id'])
                if not record.get('db_synced') and not _persist_record(record):
                    journal.defer(_directory, record['run_id'])
                    continue
                completed = complete_run(record)
                if (record.get('cleanup_pending') or not completed
                        or (record['status'] in TERMINAL and not read_run(record['run_id']).get('history_saved'))):
                    # Keep unconfirmed processes blocked, but rotate them behind fresh completions.
                    journal.defer(_directory, record['run_id'])
            processed += 1
        except Exception:
            journal.defer(_directory, record['run_id'])
            logger.exception('journal maintenance failed: %s', record['run_id'])
    days = max(60, int(os.environ.get('WFS_LOG_RETENTION_DAYS', '90')))
    expired = journal.expire(_directory, (business_now()-dt.timedelta(days=days)).isoformat(' '),
                             batch, deadline=deadline)
    _service_state['maintenance'] = {'processed':processed, 'expired':expired, 'completed_at':now()}
    from app.bootstrap.run_summary import backfill
    # 先补算统计，再允许后续归档搬移已汇总记录。
    backfill(batch)
    _recover_audits(batch)
    cutoff = business_now() - dt.timedelta(days=int(os.environ.get('WFS_HISTORY_RETENTION_DAYS', '90')))
    with GaussDB() as db:
        # History must be archived and verified before removal. Never purge it here.
        db.execute_sql(
            "DELETE FROM wfs_executions WHERE run_id IN (SELECT e.run_id FROM wfs_executions e "
            "WHERE e.created_at<? AND e.status NOT IN ('running','queued') "
            "AND NOT EXISTS (SELECT 1 FROM wfs_state_journal_journal j WHERE j.run_id=e.run_id "
            "AND (j.pending=1 OR j.status IN ('running','queued'))) ORDER BY e.created_at LIMIT ?)",
            params=(cutoff,batch))
        db.execute_sql('DELETE FROM wfs_audit WHERE id IN (SELECT id FROM wfs_audit '
                       'WHERE created_at<? ORDER BY created_at LIMIT ?)', params=(cutoff,batch))
        db.execute_sql('DELETE FROM wfs_login_limits WHERE window_start < ?', params=(business_now() - dt.timedelta(minutes=15),))
        versions_to_keep = max(20,int(os.environ.get('WFS_CONFIG_VERSIONS_KEEP','100')))
        _prune_config_versions(db, versions_to_keep, batch)
    from app.bootstrap import receipt_retention, storage_capacity, storage_policy
    storage_capacity.schedule()
    storage_policy.run_cycle()
    try:
        receipt_retention.run(storage_policy.load()['receipt_days'])
    except Exception:
        logger.exception('Accepted receipt retention failed')
    if _service_state['ready']:
        _reconcile_configuration()


def _scheduler_lease():
    """Hold the data-directory lock until the scheduler exits, including during recovery."""
    stream = (_directory.parent / '.scheduler.lock').open('a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            if stream.tell() == 0:
                stream.write(b'0')
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        stream.close()
        raise
    return stream


def start_operations():
    """调度器独占恢复工作，启动恢复失败时不得转入正常接收任务。"""
    global _started, _lease
    with _start_lock:
        if _started:
            return
        _directory.mkdir(parents=True, exist_ok=True)
        lease = _scheduler_lease()
        try:
            from app.bootstrap.task_packages import recover
            recover()
            maintenance(recover=True)
        except BaseException:
            lease.close()
            raise
        _lease = lease
        _started = True
    def loop():
        from app.bootstrap.scheduler_health import monitor
        monitor.watch('maintenance')
        # aps_start marks readiness only after registering the initial schedules.
        while not _service_state.get('ready'):
            time.sleep(1)
        while True:
            _service_state['heartbeat'] = now()
            try:
                maintenance()
            except Exception:
                monitor.pulse('maintenance', success=False)
                logger.exception('operations maintenance unavailable')
            else:
                monitor.pulse('maintenance')
            _service_state['heartbeat'] = now()
            time.sleep(60)
    threading.Thread(target=loop, name='wfs-journal', daemon=True).start()
    from app.bootstrap.notifications import start_notifications
    start_notifications()
    from app.bootstrap.execution_requests import start as start_requests
    start_requests()
