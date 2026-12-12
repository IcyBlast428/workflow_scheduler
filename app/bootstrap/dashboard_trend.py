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


def _load(hour):
    start = hour - dt.timedelta(hours=23)
    stop = hour + dt.timedelta(hours=1)
    # Backfill increments the summary and marks the matching history in one
    # transaction. Read both sides in one statement so a run is counted once.
    with GaussDB() as db:
        rows = db.execute_query_sql(f"""
            SELECT bucket,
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
            GROUP BY bucket
        """, params=(start, stop, start, stop))
    counts = {business_time(bucket): (int(success), int(failed), int(total))
              for bucket, success, failed, total in rows}
    trend = []
    for offset in range(24):
        bucket = start + dt.timedelta(hours=offset)
        success, failed, total = counts.get(bucket, (0, 0, 0))
        trend.append(dict(hour=bucket.isoformat(' ', timespec='seconds'),
                          success=success, failed=failed, other=total - success - failed))
    return trend
