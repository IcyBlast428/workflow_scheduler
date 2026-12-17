"""Optional dashboard previews from the same catalog and runtime as the counters."""
import logging
from bisect import insort

from app.bootstrap.dashboard_failures import failure_previews
from app.bootstrap.dashboard_trend import execution_trend
from app.bootstrap.database import GaussDB
from app.bootstrap.snapshot_cache import cached
from app.bootstrap.timebase import business_time


def _recent():
    # Limit each index scan before merging online and archived completions.
    branches = ' UNION '.join(
        f'(SELECT id,pid,taskname,state,end_time FROM {table} ORDER BY end_time DESC,id DESC LIMIT 4)'
        for table in ('wfs_run_history', 'wfs_run_history_archive')
    )
    with GaussDB() as db:
        rows = db.execute_query_sql(f'{branches} ORDER BY end_time DESC,id DESC LIMIT 4')
    return [dict(run_id=run, pid=pid, name=name or pid, last_status=state, end_time=str(end))
            for run, pid, name, state, end in rows]


def _optional(section, read):
    try:
        return read()
    except Exception:
        logging.getLogger(__name__).warning('Dashboard %s unavailable', section, exc_info=True)
        return None


def _dispatch_counts():
    from app.bootstrap import admission, dispatch_control, operational_policy
    maximum = dispatch_control.effective_max(operational_policy.load('dispatch'))
    with admission.store() as db:
        waiting = db.execute("SELECT COUNT(*) FROM work_requests WHERE status='pending'").fetchone()[0]
    return dict(waiting=waiting, maximum=maximum)


def dispatch_counts():
    return _optional('dispatch counts', lambda: cached('dashboard-dispatch-counts', 10,
                                                       _dispatch_counts, mutable=False))


class DashboardInsights:
    def __init__(self, now):
        self.now = now
        self.upcoming = []
        self.failed = []

    def add(self, pid, spec, runtime, last_failure):
        name = spec.get('task_name') or spec.get('folder_name') or pid
        if last_failure is not None:
            self.failed.append(dict(pid=pid, name=name, last_status=last_failure))
        if runtime['state'] != 'true' or not runtime.get('next_run_time'):
            return
        try:
            when = business_time(runtime['next_run_time'])
            if when > self.now:
                insort(self.upcoming, (when, pid, name))
                del self.upcoming[4:]
        except (TypeError, ValueError, AttributeError, OverflowError):
            # Incomplete or older snapshots need not supply a usable next time.
            return

    def payload(self, stats_available):
        return {
            'as_of': self.now.isoformat(' ', timespec='seconds'),
            'upcoming': [dict(pid=pid, name=name, next_run_time=when.isoformat(' ', timespec='seconds'))
                         for when, pid, name in self.upcoming],
            'failures': failure_previews(self.failed) if stats_available else None,
            'recent': _optional('recent runs', lambda: cached('dashboard-recent', 10, _recent, mutable=False)),
            'trend': _optional('execution trend', lambda: execution_trend(self.now)),
        }
