from apscheduler.schedulers.background import BackgroundScheduler
from flask_apscheduler import APScheduler

from app.settings import WFS_ENABLE_SCHEDULER
from app.bootstrap.scheduled_executor import ScheduledExecutor
from app.bootstrap.scheduler_health import monitor
from app.bootstrap.timebase import TIMEZONE_NAME


class MonitoredScheduler(BackgroundScheduler):
    def _process_jobs(self):
        # Even an empty job store must periodically demonstrate progress. Do not
        # add a watchdog job to the user job store or occupy an execution slot.
        wait = super()._process_jobs()
        monitor.pulse('trigger')
        return min(wait, 10) if wait is not None else 10


scheduler = APScheduler(MonitoredScheduler(timezone=TIMEZONE_NAME))


def ext_init(app):
    if WFS_ENABLE_SCHEDULER:
        scheduler.init_app(app=app)
        scheduler.scheduler.add_executor(ScheduledExecutor(max_workers=20))
        scheduler.start()
        from app.bootstrap.gitlab_updates import start as start_gitlab_monitor
        start_gitlab_monitor()
        from app.bootstrap.ai_precompute import start as start_ai_precompute
        start_ai_precompute()
