"""Bounded links from failed task cards to verified, non-trial history."""
from collections import defaultdict
from itertools import islice

from app.bootstrap.database import GaussDB
from app.bootstrap.execution_state import is_failure


_PREVIEWS = 4
_CANDIDATES = 32
_TABLES = ('wfs_run_history', 'wfs_run_history_archive')


def _candidates(db, tasks):
    if len(tasks) <= _CANDIDATES:
        return list(tasks)

    # Keep the most recent tasks in contention even if they appear late in
    # the catalog. No filter on state or PID can force a long backwards scan.
    branches = ' UNION ALL '.join(
        f'(SELECT pid,id,end_time FROM {table} ORDER BY end_time DESC,id DESC LIMIT {_CANDIDATES})'
        for table in _TABLES
    )
    recent = db.execute_query_sql(
        f'SELECT pid FROM ({branches}) latest ORDER BY end_time DESC,id DESC')
    selected = dict.fromkeys(pid for pid, in recent if pid in tasks)
    for pid in tasks:
        if len(selected) >= _CANDIDATES:
            break
        selected[pid] = None
    return list(islice(selected, _CANDIDATES))


def _latest_rows(db, pids):
    # Only official executions enter either history table. Read both tables
    # together so an archive move cannot split the result across snapshots.
    # The second row detects ties even on databases with second precision.
    if db.dialect == 'PostgreSQL':
        values = ','.join('(?)' for _ in pids)
        branches = ' UNION ALL '.join(
            f'(SELECT id,state,end_time FROM {table} WHERE pid=t.pid ORDER BY end_time DESC,id DESC LIMIT 2)'
            for table in _TABLES
        )
        return db.execute_query_sql(
            f'SELECT t.pid,h.id,h.state,h.end_time FROM (VALUES {values}) t(pid) '
            f'CROSS JOIN LATERAL ({branches}) h', params=tuple(pids))
    # DWS need not support correlated LATERAL. Keep its plan bounded too.
    sql = ' UNION ALL '.join(
        f'(SELECT pid,id,state,end_time FROM {table} WHERE pid=? ORDER BY end_time DESC,id DESC LIMIT 2)'
        for _ in pids for table in _TABLES
    )
    return db.execute_query_sql(sql, params=tuple(pid for pid in pids for _ in _TABLES))


def failure_previews(failed):
    """Link only a unique latest completion matching the task's recorded exit code.

    last_status follows history commit order. A later recovery of an older
    failure can overwrite a success, so never search for a past matching error.
    """
    tasks = {}
    for item in failed:
        if is_failure(item['last_status']):
            tasks[item['pid']] = dict(pid=item['pid'], name=item['name'],
                                      last_status=item['last_status'], run_id='', end_time='')
    if not tasks:
        return []
    try:
        with GaussDB() as db:
            rows = _latest_rows(db, _candidates(db, tasks))
    except Exception:
        # The dashboard still has a task target when history is unavailable.
        return list(islice(tasks.values(), _PREVIEWS))

    history = defaultdict(set)
    for pid, run_id, state, ended in rows:
        history[pid].add((str(ended), run_id, state))
    for pid, records in history.items():
        last = max(row[0] for row in records)
        latest = [row for row in records if row[0] == last]
        if len(latest) == 1:
            _, run_id, state = latest[0]
            if run_id and state == tasks[pid]['last_status']:
                tasks[pid].update(run_id=run_id, end_time=last)
    return sorted(tasks.values(), key=lambda task: task['end_time'], reverse=True)[:_PREVIEWS]
