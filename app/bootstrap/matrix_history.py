"""Bounded daily timeline reads, with reusable totals for completed time buckets."""
from collections import OrderedDict
import datetime as dt
import math
import threading
from time import monotonic as _clock

_lock = threading.Lock()
_closed = OrderedDict()
_generation = 0
_CLOSED_TTL = 60


def generation():
    with _lock:
        # Both cache layers roll over on the same minute. A different worker's
        # backfill, direct correction or deletion is visible after one expiry.
        return _generation, int(_clock() // _CLOSED_TTL)


def invalidate(begin, end=None):
    """Call only after the history transaction commits. Open buckets are never cached."""
    global _generation
    begin = dt.datetime.fromisoformat(str(begin))
    end = dt.datetime.fromisoformat(str(end)) if end is not None else begin
    with _lock:
        for key in list(_closed):
            if key[0] <= end and begin < key[1]:
                del _closed[key]
                _generation += 1


def _group_sql(where, bucket):
    minute = 'CAST(EXTRACT(HOUR FROM end_time) AS INTEGER)*60+CAST(EXTRACT(MINUTE FROM end_time) AS INTEGER)'
    slot = f'CAST(({minute}) / {bucket} AS INTEGER)'
    return f"""SELECT pid,{slot} AS slot,COUNT(*),
        SUM(CASE WHEN state=0 THEN 1 ELSE 0 END),
        SUM(CASE WHEN state IS NOT NULL AND state NOT IN (0,-15,-1,-10001,-10002) THEN 1 ELSE 0 END),
        SUM(CASE WHEN state=-15 THEN 1 ELSE 0 END), MAX(end_time),
        SUM(CASE WHEN state=-1 THEN 1 ELSE 0 END), SUM(CASE WHEN state=-9 THEN 1 ELSE 0 END),
        SUM(CASE WHEN state=-10001 THEN 1 ELSE 0 END), SUM(CASE WHEN state=-10002 THEN 1 ELSE 0 END)
        FROM wfs_run_history WHERE {where} GROUP BY pid,{slot} ORDER BY pid,slot"""


def read(db, pids, start, stop, max_marks):
    where = 'end_time>=? AND end_time<? AND pid IN (' + ','.join('?' for _ in pids) + ')'
    bucket = max(15, math.ceil(1440 * len(pids) / max_marks / 5) * 5)
    while math.ceil(1440 / bucket) * len(pids) > max_marks and bucket < 1440:
        bucket += 5
    day_end = start + dt.timedelta(days=1)
    closed = day_end if stop == day_end else start + ((stop - start) // dt.timedelta(minutes=bucket)) * dt.timedelta(minutes=bucket)
    key = start, closed, tuple(pids), bucket
    with _lock:
        now = _clock()
        entry = _closed.get(key)
        if entry and entry[0] <= now:
            _closed.pop(key)
            entry = None
    if not entry or entry[2] <= max_marks:
        rows = db.execute_query_sql(
            f'SELECT id,pid,state,start_time,end_time FROM wfs_run_history WHERE {where} '
            'ORDER BY end_time DESC,id DESC LIMIT ?', params=(start, stop, *pids, max_marks + 1))
        if len(rows) <= max_marks:
            return 0, rows
    sql = _group_sql(where, bucket)
    records = []
    if closed > start:
        if entry is None:
            # Register a marker before querying so a concurrent late commit can
            # invalidate the in-flight result too. No map lock spans SQL.
            expires = (int(now // _CLOSED_TTL) + 1) * _CLOSED_TTL
            marker = (expires, None, 0)
            with _lock:
                _closed[key] = marker
                _closed.move_to_end(key)
                while len(_closed) > 8:
                    _closed.popitem(last=False)
            try:
                closed_rows = db.execute_query_sql(sql, params=(start, closed, *pids))
            except Exception:
                with _lock:
                    if _closed.get(key) is marker:
                        del _closed[key]
                raise
            entry = (expires, closed_rows, sum(row[2] for row in closed_rows))
            with _lock:
                if _closed.get(key) is marker:
                    _closed[key] = entry
        elif entry[1] is None:
            # Another caller is loading this range. Its SQL owns no lock here.
            return bucket, db.execute_query_sql(sql, params=(start, stop, *pids))
        records.extend(entry[1])
    if closed < stop:
        current = db.execute_query_sql(sql, params=(closed, stop, *pids))
        records.extend(current)
        if current and entry:
            records.sort(key=lambda row: (row[0], row[1]))
    return bucket, records
