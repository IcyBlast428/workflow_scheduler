"""GaussDB execution index with bounded JSON outage recovery.

JSON files are only temporary recovery spools while the platform database is unavailable;
normal records and indices live in GaussDB.
"""
import contextlib
import json
from pathlib import Path
import re
import threading
import time
import logging
from app.bootstrap.recovery_files import ReplayOrder, open_shared_read, recovery_ids as _spool_ids, write_json
logger = logging.getLogger(__name__)
_run_id = re.compile(r'[a-f0-9]{32}')
_locks = tuple(threading.RLock() for _ in range(256))
_EXPIRY_BATCH = 64
_EXPIRY_RETRY_SECONDS = 300
_replay_order = ReplayOrder()

def run_lock(run_id):
    if not _run_id.fullmatch(str(run_id)):
        raise ValueError('invalid run ID')
    return _locks[int(run_id[:2], 16)]

def _spooled(directory, limit=1000, *, strict=False):
    path = Path(directory)
    records = []
    for run_id in _spool_ids(directory, limit):
        record = _load_spool(path / (run_id + '.json'), run_id)
        if record is not None:
            records.append(record)
        elif strict:
            raise RuntimeError(f'Cannot read execution recovery record {run_id}')
    return records

def _spool(directory, record):
    write_json(directory, record.get('run_id'), record)

def _records(directory, sql, params=(), *, spool_limit=1000, strict=False):
    try:
        with connection(directory) as db:
            rows = [json.loads(row[0]) for row in db.execute(sql, params)]
    except Exception:
        if strict:
            raise
        logger.warning('GaussDB journal unavailable; retained recovery files remain pending', exc_info=True)
        rows = []
    # 未补写的恢复文件可能比数据库行更新；合并时必须让同 run_id 的文件覆盖旧行。
    by_id = {row['run_id']: row for row in rows}
    if spool_limit != 0:
        by_id.update({row['run_id']: row for row in _spooled(directory, spool_limit, strict=strict)})
    rows = list(by_id.values())
    return rows

@contextlib.contextmanager
def connection(directory):
    from app.bootstrap.auxiliary_store import gauss_store
    with gauss_store('journal') as db:
        yield db

def read_spooled(directory, run_id):
    if not _run_id.fullmatch(str(run_id)):
        raise ValueError('invalid run ID')
    pending_file = Path(directory) / (run_id + '.json')
    if pending_file.is_file() and (not pending_file.is_symlink()):
        return _load_spool(pending_file, run_id)
    return None

def _load_spool(path, run_id):
    try:
        with open_shared_read(path) as source:
            record = json.load(source)
        if isinstance(record, dict) and record.get('run_id') == run_id and all(
            isinstance(record.get(key), str) and record[key]
            for key in ('pid', 'status', 'created_at')
        ):
            return record
    except (ValueError, OSError):
        pass
    return None

def read(directory, run_id):
    record = read_spooled(directory, run_id)
    if record is not None:
        return record
    with connection(directory) as db:
        row = db.execute('SELECT payload FROM journal WHERE run_id=?', (run_id,)).fetchone()
    return json.loads(row[0]) if row else None

def read_many(directory, run_ids):
    """Look up a bounded set of run IDs after merging the recent lists."""
    records = {}
    missing = []
    for run_id in run_ids:
        record = read_spooled(directory, run_id)
        if record is None:
            missing.append(run_id)
        else:
            records[run_id] = record
    if missing:
        placeholders = ','.join('?' for _ in missing)
        try:
            with connection(directory) as db:
                for (payload,) in db.execute(f'SELECT payload FROM journal WHERE run_id IN ({placeholders})', tuple(missing)):
                    record = json.loads(payload)
                    records[record['run_id']] = record
        except Exception:
            logger.warning('GaussDB journal batch lookup unavailable', exc_info=True)
    return records

def write(directory, record, terminal, *, sync_execution=False):
    """先落可恢复文件，再写平台索引；索引写入失败时保留文件供后台重试。

    pending 同时涵盖执行状态未同步和终态历史未保存，
    不能仅因进程结束就把记录标为可清理。
    """
    with run_lock(record['run_id']):
        # A crash or ambiguous commit must always leave a replayable checkpoint.
        if sync_execution:
            record['db_synced'] = False
        record['log_path'] = _log_path(record)
        _spool(directory, record)
        return _write_index(directory, record, terminal, sync_execution=sync_execution)

def _log_path(record):
    run_id = record['run_id']
    return record.get('log_path') or f"logs/{record['created_at'][:10]}/{run_id[:2]}/{run_id}.log"

def _write_execution(db, record, payload):
    """Use the journal transaction's existing connection. Never commit here."""
    values = (record['run_id'], record['pid'], record['status'], record['created_at'], payload)
    insert = 'INSERT INTO wfs_executions(run_id,pid,status,created_at,payload) VALUES(?,?,?,?,?)'
    if db.dialect == 'PostgreSQL':
        db.execute_sql(insert + ' ON CONFLICT (run_id) DO UPDATE SET status=EXCLUDED.status,payload=EXCLUDED.payload',
                       params=values)
    elif db.execute_query_sql('SELECT run_id FROM wfs_executions WHERE run_id=? FOR UPDATE', params=(record['run_id'],)):
        # The namespace lock already serializes checkpoint writers. Do not rely
        # on an ODBC row count to distinguish an update from a missing row.
        db.execute_sql('UPDATE wfs_executions SET status=?,payload=? WHERE run_id=?',
                       params=(record['status'], payload, record['run_id']))
    else:
        db.execute_sql(insert, params=values)


def _write_index(directory, record, terminal, *, sync_execution=False):
    synced = sync_execution or record.get('db_synced')
    pending = not synced or (record['status'] in terminal and
                             (not record.get('history_saved') or record.get('retry_pending', False)
                              or record.get('cleanup_pending', False)))
    run_id = record['run_id']
    path = _log_path(record)
    record['log_path'] = path
    try:
        payload = json.dumps(dict(record, db_synced=True) if sync_execution else record, ensure_ascii=False)
        with connection(directory) as db:
            db.replace('journal', ('run_id', 'pid', 'status', 'created_at', 'pending', 'retry_at', 'payload', 'log_path'),
                       (run_id, record['pid'], record['status'], record['created_at'], int(pending), 0, payload,
                        None if record.get('log_cleaned_at') else path))
            if sync_execution:
                _write_execution(db.database, record, payload)
    except Exception:
        logger.warning('GaussDB journal write deferred; recovery file retained', exc_info=True)
        return False
    if sync_execution:
        record['db_synced'] = True
    try:
        (Path(directory) / (run_id + '.json')).unlink(missing_ok=True)
    except OSError:
        # Both tables committed. Replaying the same checkpoint is idempotent.
        logger.warning('Committed recovery file could not be removed: %s', run_id, exc_info=True)
    return True

def recent(directory, pid=None, limit=50):
    rows = _records(directory, 'SELECT payload FROM journal ' + ('WHERE pid=? ' if pid else '') + 'ORDER BY created_at DESC LIMIT ?', (pid, limit) if pid else (limit,))
    return sorted((row for row in rows if not pid or row['pid'] == pid), key=lambda row: row['created_at'], reverse=True)[:limit]

def pending(directory, limit, *, include_spooled=True):
    return _records(directory, 'SELECT payload FROM journal WHERE pending=1 AND retry_at<=? ORDER BY retry_at,created_at LIMIT ?',
                    (time.time(), limit), spool_limit=1000 if include_spooled else 0)[:limit]

def defer(directory, run_id, seconds=60):
    with connection(directory) as db:
        db.execute('UPDATE journal SET retry_at=? WHERE run_id=?', (time.time() + seconds, run_id))

def cleanup_pending(directory):
    return _records(directory, "SELECT payload FROM journal WHERE pending=1 AND payload LIKE '%cleanup_pending%true%'",
                    spool_limit=None, strict=True)

def active(directory, *, spool_limit=1000, strict=False):
    """Startup requires both sources. Operator views can still show partial data."""
    rows = _records(directory, "SELECT payload FROM journal WHERE status IN ('running','queued')",
                    spool_limit=spool_limit, strict=strict)
    return [row for row in rows if row['status'] in ('running', 'queued')]

def _unlink_expired(root, run_id, relative):
    # Hash stripes can be busy with live tasks. Skip them rather than stalling cleanup.
    lock = run_lock(run_id)
    if not lock.acquire(blocking=False):
        return False
    try:
        # A newer recovery file takes precedence over an apparently settled SQL row.
        try:
            (root / (run_id + '.json')).lstat()
        except FileNotFoundError:
            pass
        else:
            return False
        if relative:
            relative = Path(relative)
            if relative.anchor or '..' in relative.parts or relative.name != run_id + '.log':
                raise ValueError('invalid execution log path')
            path = root / relative
            if path.resolve() != path:
                raise ValueError('linked execution log path')
            path.unlink(missing_ok=True)
        return True
    finally:
        lock.release()


def expire(directory, cutoff, limit, *, deadline=None):
    """Expire settled logs in small batches, without holding a DB lock during file I/O."""
    if deadline is not None and time.monotonic() >= deadline:
        return 0
    root = Path(directory).resolve()
    eligible = ("created_at<? AND pending=0 AND status IN "
                "('success','failed','timed_out','cancelled','interrupted','skipped','missed')")
    with connection(directory) as db:
        rows = db.execute(f'SELECT run_id,log_path FROM journal WHERE {eligible} AND retry_at<=? '
                          'ORDER BY retry_at,created_at,run_id LIMIT ?', (cutoff, time.time(), limit)).fetchall()
    expired = 0
    for offset in range(0, len(rows), _EXPIRY_BATCH):
        removed, deferred = [], []
        for run_id, relative in rows[offset:offset + _EXPIRY_BATCH]:
            if deadline is not None and time.monotonic() >= deadline:
                break
            try:
                if _unlink_expired(root, run_id, relative):
                    removed.append(run_id)
                    continue
            except (OSError, ValueError, RuntimeError) as error:
                logger.warning('Cannot expire execution log %s. Will retry. %s', run_id, error)
            deferred.append(run_id)
        if not removed and not deferred:
            break
        # Recheck eligibility at deletion. A failed commit can safely retry missing files.
        with connection(directory) as db:
            if removed:
                placeholders = ','.join('?' for _ in removed)
                result = db.execute(f'DELETE FROM journal WHERE {eligible} AND run_id IN ({placeholders})',
                                    (cutoff, *removed))
                expired += result.rowcount
            if deferred:
                # Keep a permanently locked file from monopolizing a small batch.
                placeholders = ','.join('?' for _ in deferred)
                db.execute(f'UPDATE journal SET retry_at=? WHERE {eligible} AND run_id IN ({placeholders})',
                           (time.time() + _EXPIRY_RETRY_SECONDS, cutoff, *deferred))
    return expired

def recover_pending(directory, terminal, limit):
    recovered = []
    for run_id in _replay_order.candidates(directory, limit, _spool_ids):
        with run_lock(run_id):
            # A lifecycle update can replace or remove the file after enumeration.
            record = read_spooled(directory, run_id)
            if record is not None and _write_index(directory, record, terminal,
                                                   sync_execution=not record.get('db_synced')):
                recovered.append(record)
            if (Path(directory) / (run_id + '.json')).is_file():
                _replay_order.defer(directory, run_id)
    return recovered

def health(directory):
    try:
        with connection(directory) as db:
            due = db.execute('SELECT COUNT(*),MIN(created_at) FROM journal WHERE pending=1').fetchone()
    except Exception:
        due = (0, None)
    files = _spooled(directory)
    oldest = min([value for value in [due[1], *[item['created_at'] for item in files]] if value], default='')
    recovery_bytes = 0
    for path in Path(directory).glob('*.json'):
        try:
            recovery_bytes += path.stat().st_size
        except FileNotFoundError:
            # A successful database write can remove a spool while health is sampled.
            continue
    return {'pending_writes': due[0] + len(files), 'oldest_pending': oldest, 'journal_bytes': recovery_bytes, 'pending_recovery_files': len(files), 'oldest_recovery_file': oldest}
