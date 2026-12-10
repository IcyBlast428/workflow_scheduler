from apscheduler.schedulers.background import BackgroundScheduler
from flask_apscheduler import APScheduler

from app.settings import WFS_ENABLE_SCHEDULER
from app.bootstrap.scheduled_executor import ScheduledExecutor
from app.bootstrap.timebase import TIMEZONE_NAME


scheduler = APScheduler(BackgroundScheduler(timezone=TIMEZONE_NAME))


def ext_init(app):
    if WFS_ENABLE_SCHEDULER:
        scheduler.init_app(app=app)
        scheduler.scheduler.add_executor(ScheduledExecutor(max_workers=20))
        scheduler.start()
        from app.bootstrap.gitlab_updates import start as start_gitlab_monitor
        start_gitlab_monitor()
        from app.bootstrap.cluster_releases import start as start_cluster_releases
        start_cluster_releases()
        from app.bootstrap.ai_precompute import start as start_ai_precompute
        start_ai_precompute()
