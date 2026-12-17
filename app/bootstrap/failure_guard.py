"""Use committed failure counters. The default path never changes admission."""
import datetime as dt

from app.bootstrap import admission
from app.bootstrap.database import GaussDB
from app.bootstrap.execution_state import FAILURE_SQL
from app.bootstrap.timebase import business_now


def automatic_limit(pid, policy, limit):
    """Called under the configuration lock, immediately before reserving a slot."""
    if not policy.get('failure_pause'):
        return limit
    with GaussDB() as db:
        rows = db.execute_query_sql('SELECT failed_times FROM wfs_job_stats WHERE pid=?', params=(pid,))
        if not rows or (rows[0][0] or 0) < policy['failure_limit']:
            return limit
        failures = db.execute_query_sql(
            f'SELECT end_time FROM wfs_run_history WHERE pid=? AND {FAILURE_SQL} ORDER BY end_time DESC LIMIT 1',
            params=(pid,))
    if failures:
        until = dt.datetime.fromisoformat(str(failures[0][0])) + dt.timedelta(minutes=policy['cooldown_minutes'])
        if business_now() < until:
            raise admission.PlanCancelled(f'连续失败保护，暂停自动启动至 {until:%Y-%m-%d %H:%M:%S}。')
    # The reservation is held through the history checkpoint. Only one automatic
    # probe can be in flight, even when the regular task limit is greater than one.
    return 1
