"""Hourly execution outcomes for the dashboard, in business wall time."""
import datetime as dt

from app.bootstrap.database import GaussDB
from app.bootstrap.execution_state import FAILURE_SQL
from app.bootstrap.snapshot_cache import cached
from app.bootstrap.timebase import business_time


def execution_trend(now):
    """Return 23 complete hours and the current hour, including empty buckets."""
    hour = now.replace(minute=0, second=0, microsecond=0)
    return cached('dashboard-execution-trend', 10, lambda: _load(hour),
                  mutable=False, revision=hour)


def daily_trend(now, days):
    """Calendar days including today. Only requested when a longer view is open."""
    if days not in (7, 30):
        raise ValueError('仅支持近 7 天或 30 天。')
    hour = now.replace(minute=0, second=0, microsecond=0)
    return cached(('dashboard-days', days), 60, lambda: _load(hour, days),
                  mutable=False, revision=hour)


def _load(hour, days=None):
    step = dt.timedelta(days=1) if days else dt.timedelta(hours=1)
    count = days or 24
    start = (hour.replace(hour=0) if days else hour) - step * (count - 1)
    stop = hour + dt.timedelta(hours=1)
    period = "date_trunc('day',bucket)" if days else 'bucket'
    # Backfill increments the summary and marks the matching history in one
    # transaction. Read both sides in one statement so a run is counted once.
    with GaussDB() as db:
        rows = db.execute_query_sql(f"""
            SELECT {period},
                   SUM(CASE WHEN status='success' THEN executions ELSE 0 END),
                   SUM(CASE WHEN status IN ('failed','timed_out') THEN executions ELSE 0 END),
                   SUM(executions)
            FROM (
                SELECT bucket,status,executions FROM wfs_run_summary
                WHERE bucket >= ? AND bucket < ?
                UNION ALL
                SELECT date_trunc('hour',end_time),
                       CASE WHEN state=0 THEN 'success' WHEN {FAILURE_SQL} THEN 'failed' ELSE 'other' END,
                       1
                FROM wfs_run_history
                WHERE summary_version=0 AND end_time >= ? AND end_time < ?
            ) runs
            GROUP BY {period}
        """, params=(start, stop, start, stop))
    counts = {business_time(bucket): (int(success), int(failed), int(total))
              for bucket, success, failed, total in rows}
    trend = []
    for offset in range(count):
        bucket = start + step * offset
        success, failed, total = counts.get(bucket, (0, 0, 0))
        trend.append(dict(hour=bucket.isoformat(' ', timespec='seconds'),
                          success=success, failed=failed, other=total - success - failed))
    return trend
