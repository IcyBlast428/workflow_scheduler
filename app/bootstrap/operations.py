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
from app.bootstrap import journal
from app.bootstrap.execution_state import is_failure, SKIPPED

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
_service_state = {'ready': False, 'error': '', 'heartbeat': ''}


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


def _write_file(record):
    """旧函数名保留兼容：journal 正常写平台库，故障时才用 JSON 暂存。"""
    journal.write(_directory, record, TERMINAL)


def _persist_record(record):
    payload = json.dumps(record, ensure_ascii=False)
    with GaussDB() as db:
        if db.execute_query_sql('SELECT 1 FROM wfs_executions WHERE run_id=?', params=(record['run_id'],)):
            db.execute_sql('UPDATE wfs_executions SET status=?, payload=? WHERE run_id=?', params=(record['status'], payload, record['run_id']))
        else:
            db.execute_sql('INSERT INTO wfs_executions(run_id,pid,status,created_at,payload) VALUES(?,?,?,?,?)',
                           params=(record['run_id'], record['pid'], record['status'], record['created_at'], payload))


def update_run(run_id, persist=True, **changes):
    """先保留恢复记录再同步执行索引；索引失败由维护轮次补写。"""
    with journal.run_lock(run_id):
        record = read_run(run_id)
        record.update(changes, heartbeat=now())
        if record['status'] in TERMINAL:
            forget_run_heartbeat(run_id)
        if persist:
            record['db_synced'] = False
        _write_file(record)
        if persist:
            try:
                _persist_record(record)
                record['db_synced'] = True
                _write_file(record)
            except Exception:
                logger.exception('execution %s retained in local journal; database sync deferred', run_id)
        return record


def create_run(pid, name='', source='scheduled', actor='scheduler', **fields):
    _directory.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(_directory).free < int(os.environ.get('WFS_MIN_FREE_MB','100')) * 1024 * 1024:
        raise RuntimeError('日志目录剩余空间不足，暂不启动新执行。')
    run_id = uuid.uuid4().hex
    record = dict(run_id=run_id, pid=pid, task_name=name or pid, source=source, actor=actor,
                  status='queued', created_at=now(), start_time='', end_time='', heartbeat=now(),
                  process_id=None, state=None, reason='', log_truncated=False, history_saved=False,
                  scheduler_pid=os.getpid(), **fields)
    with journal.run_lock(run_id):
        _write_file(record)
        try:
            _persist_record(record)
            record['db_synced'] = True
            _write_file(record)
        except Exception:
            logger.exception('queued execution retained in journal: %s', run_id)
    return run_id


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


def save_history(record):
    """Idempotent completion: inserts and statistics update share a transaction."""
    if record.get('history_saved') or record['status'] not in TERMINAL:
        return
    if record.get('source')=='trial':
        update_run(record['run_id'],history_saved=True)
        return
    try:
        path = run_path(record['run_id'], 'log')
        if path.exists():
            with path.open('rb') as log:
                output = log.read(63 * 1024).decode('utf-8', errors='replace')
        else:
            output = ''
        output = record.get('reason', '') + '\n' + output
        if record.get('log_truncated') or path.exists() and path.stat().st_size >= 63 * 1024:
            output += '\nTask output was truncated at 63 KiB; retained log can be downloaded.'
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


def audit(actor, action, target, outcome='success', details=''):
    entry = dict(id=uuid.uuid4().hex, actor=actor or 'unknown', action=action, target=target or '',
                 outcome=outcome, details=str(details)[:4000], created_at=now())
    try:
        with GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_audit(id,actor,action,target,outcome,details,created_at) VALUES(?,?,?,?,?,?,?)', params=tuple(entry.values()))
    except Exception:
        logger.exception('audit write deferred')
        directory = Path(DATA_DIR) / 'audit-spool'
        directory.mkdir(parents=True, exist_ok=True)
        (directory / (entry['id'] + '.json')).write_text(json.dumps(entry), encoding='utf-8')


def mark_ready(error=''):
    _service_state.update(ready=not bool(error), error=str(error), heartbeat=now())


def service_state():
    return dict(_service_state)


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
    result = update_run(record['run_id'], status='interrupted', state=-1, end_time=now(), reason='调度服务重启，执行未正常完成；请确认业务数据后再补跑。')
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


def maintenance(recover=False):
    batch = max(1, min(5000, int(os.environ.get('WFS_MAINTENANCE_BATCH', '500'))))
    deadline = time.monotonic() + max(1, int(os.environ.get('WFS_MAINTENANCE_SECONDS', '10')))
    # A failed journal write belongs to an ordinary live execution as well as
    # to a possible orphan. Replaying it must not terminate the execution.
    journal.recover_pending(_directory, TERMINAL, batch)
    if recover:
        # Recover known active execution IDs before accepting new work.
        with GaussDB() as db:
            rows = db.execute_query_sql("SELECT run_id FROM wfs_executions WHERE status IN ('running','queued')")
        run_ids = dict.fromkeys(run_id for (run_id,) in rows)
        run_ids.update(dict.fromkeys(record['run_id'] for record in journal.active(_directory, spool_limit=None)))
        for run_id in run_ids:
            with journal.run_lock(run_id):
                _recover_record(read_run(run_id))
    processed = 0
    for record in journal.pending(_directory, batch):
        if time.monotonic() >= deadline:
            break
        try:
            with journal.run_lock(record['run_id']):
                record = read_run(record['run_id'])
                if not record.get('db_synced'):
                    _persist_record(record)
                    record['db_synced'] = True
                    _write_file(record)
                from app.bootstrap.execution_requests import retry_result
                retry_result(record)
                save_history(record)
                if record['status'] in TERMINAL and not read_run(record['run_id']).get('history_saved'):
                    journal.defer(_directory, record['run_id'])
            processed += 1
        except Exception:
            journal.defer(_directory, record['run_id'])
            logger.exception('journal maintenance failed: %s', record['run_id'])
    days = max(60, int(os.environ.get('WFS_LOG_RETENTION_DAYS', '90')))
    expired = journal.expire(_directory, (business_now()-dt.timedelta(days=days)).isoformat(' '), batch)
    _service_state['maintenance'] = {'processed':processed, 'expired':expired, 'completed_at':now()}
    from app.bootstrap.run_summary import backfill
    # 先补算统计，再允许后续归档搬移已汇总记录。
    backfill(batch)
    directory = Path(DATA_DIR) / 'audit-spool'
    import itertools
    for path in itertools.islice(directory.glob('*.json'), batch):
        try:
            entry = json.loads(path.read_text())
            with GaussDB() as db:
                if not db.execute_query_sql('SELECT 1 FROM wfs_audit WHERE id=?', params=(entry['id'],)):
                    db.execute_sql('INSERT INTO wfs_audit(id,actor,action,target,outcome,details,created_at) VALUES(?,?,?,?,?,?,?)', params=tuple(entry.values()))
            path.unlink()
        except Exception:
            logger.exception('audit recovery failed')
    cutoff = business_now() - dt.timedelta(days=int(os.environ.get('WFS_HISTORY_RETENTION_DAYS', '90')))
    with GaussDB() as db:
        # History must be archived and verified before removal. Never purge it here.
        for table, column in (('wfs_executions','created_at'), ('wfs_audit','created_at')):
            key = 'run_id' if table == 'wfs_executions' else 'id'
            sql = f'DELETE FROM {table} WHERE {key} IN (SELECT {key} FROM {table} WHERE {column} < ? ORDER BY {column} LIMIT ?)'
            db.execute_sql(sql, params=(cutoff,batch))
        db.execute_sql('DELETE FROM wfs_login_limits WHERE window_start < ?', params=(business_now() - dt.timedelta(minutes=15),))
        versions_to_keep = max(20,int(os.environ.get('WFS_CONFIG_VERSIONS_KEEP','100')))
        for pid, version in db.execute_query_sql('SELECT pid,version FROM wfs_task_config'):
            db.execute_sql('DELETE FROM wfs_config_versions WHERE pid=? AND version<=?', params=(pid,version - versions_to_keep))
    if not recover:
        from app.bootstrap import receipt_retention, storage_capacity, storage_policy
        storage_capacity.schedule()
        storage_policy.run_cycle()
        try:
            receipt_retention.run(storage_policy.load()['receipt_days'])
        except Exception:
            logger.exception('Accepted receipt retention failed')
    if _service_state['ready']:
        _reconcile_configuration()


def start_operations():
    """调度器独占恢复工作；启动恢复失败时不得转入正常接收任务。"""
    global _started
    with _start_lock:
        if _started:
            return
        _directory.mkdir(parents=True, exist_ok=True)
        if os.name != 'nt':
            import fcntl
            global _lease
            _lease = (_directory.parent / '.scheduler.lock').open('a')
            fcntl.flock(_lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            maintenance(recover=True)
        except Exception:
            if os.name != 'nt':
                _lease.close()
            raise
        _started = True
    def loop():
        while True:
            _service_state['heartbeat'] = now()
            try:
                maintenance()
            except Exception:
                logger.exception('operations maintenance unavailable')
            time.sleep(60)
    threading.Thread(target=loop, name='wfs-journal', daemon=True).start()
    from app.bootstrap.notifications import start_notifications
    start_notifications()
    from app.bootstrap.execution_requests import start as start_requests
    start_requests()
