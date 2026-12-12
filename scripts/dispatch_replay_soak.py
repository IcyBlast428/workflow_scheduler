"""Observe drained rounds on one disposable scheduler, without retaining job objects."""
import json
from datetime import datetime
import os
import threading
import time
from unittest.mock import patch

from app.bootstrap import journal, operations, runtime_metrics, storage_capacity
from app.bootstrap.database import GaussDB
from app.bootstrap.global_vars import runnings
from app.bootstrap.system_metrics import recent_task_starts
from scripts.dispatch_replay_metrics import _rss_mib


def _snapshot(pool, index, duration):
    with GaussDB() as db:
        history, pending, size = db.execute_query_sql(
            "SELECT (SELECT COUNT(*) FROM wfs_run_history), "
            "(SELECT COUNT(*) FROM wfs_state_journal_journal WHERE pending=1), "
            "pg_total_relation_size('wfs_run_history')"
        )[0]
    pool_state = pool.report()
    try:
        descriptors = len(os.listdir('/proc/self/fd'))
    except OSError:
        descriptors = None
    markers = len(recent_task_starts(datetime.min))
    return dict(round=index, drain_seconds=round(duration, 3), rss_mib=_rss_mib(), markers=markers,
                threads=threading.active_count(), descriptors=descriptors,
                in_use=pool_state['in_use'], waiting=pool_state['waiting'], idle=pool_state['idle'],
                reconnects=pool_state['reconnects'], active=runnings.count(),
                pending=pending, files=sum(1 for _ in operations._directory.glob('*.json')),
                history=history, history_bytes=size)


def _drained(row, expected):
    return (row['history'] == expected and
            not any(row[k] for k in ('pending', 'files', 'active', 'in_use', 'waiting')))


def _probe(pool, drain_batch):
    """Make one successful task lose its final history marker, not its business result."""
    write = journal._write_execution
    before = pool.report()['reconnects']
    target = None

    def fail_once(db, record, payload):
        nonlocal target
        # The journal table lock serializes writers. Fail after its first table
        # write and let the real transaction and filesystem recovery paths run.
        if target is None and record.get('history_saved'):
            target = record['run_id']
            raise OSError('Injected test checkpoint failure after history commit')
        write(db, record, payload)

    pool.disconnect_next()
    with patch.object(journal, '_write_execution', new=fail_once):
        drain_batch()
    saved = journal.read_spooled(operations._directory, target) if target else None
    return target, dict(reconnected=pool.reconnected and pool.report()['reconnects'] > before,
                        checkpoint_retained=bool(saved and saved.get('history_saved') and not saved.get('db_synced')))


def _checkpoint_restored(target):
    if not target:
        return False
    with GaussDB() as db:
        rows = db.execute_query_sql(
            "SELECT e.payload,j.payload,j.pending,(SELECT COUNT(*) FROM wfs_run_history WHERE id=?) "
            "FROM wfs_executions e JOIN wfs_state_journal_journal j ON j.run_id=e.run_id WHERE e.run_id=?",
            params=(target, target))
    if len(rows) != 1:
        return False
    execution, indexed, pending, count = rows[0]
    record = json.loads(execution)
    return (not pending and count == 1 and record == json.loads(indexed) and record.get('run_id') == target
            and record.get('db_synced') is True and record.get('history_saved') is True)


def run_rounds(options, pool, drain_batch):
    if (os.environ.get('WFS_POSTGRES_TEST') != 'true'
            or not os.environ.get('WFS_DB_ID', '').startswith('wfstest_test_')):
        raise RuntimeError('Repeated replay requires a disposable PostgreSQL test schema')
    rows = []
    probe = None
    for index in range(1, options.rounds + 1):
        began = time.monotonic()
        inject = options.probe_recovery and index == 1 + options.rounds // 2
        if inject:
            target, probe = _probe(pool, drain_batch)
        else:
            drain_batch()
        duration = time.monotonic() - began
        # Sweep synchronously so an outstanding connection or spool is visible.
        # Suppress only the independent hourly disk scanner during measurement.
        with patch.object(storage_capacity, 'schedule', new=lambda: None):
            operations.maintenance()
        if inject:
            probe['checkpoint_restored'] = _checkpoint_restored(target)
        rows.append(_snapshot(pool, index, duration))
    verified = all(_drained(row, row['round'] * options.plans) for row in rows)
    if options.probe_recovery:
        verified = verified and bool(probe and all(probe.values()))
    return dict(verified=verified, probe=probe, rounds=rows, timing_sample_limit=runtime_metrics.MAX_SAMPLES)
