"""Shared development filter for initial registration and downtime reconciliation."""
import os

from configobj import ConfigObj

from app.bootstrap.global_vars import CONFIG_DIR
from app.settings import FLASK_ENV

if FLASK_ENV == 'development':
    dev_ini = os.path.join(CONFIG_DIR, 'development.ini')
    config_base = ConfigObj(dev_ini, encoding='utf-8')
    dev_run_job = config_base.get('dev_run_job') or {}
    dev_run_job_pid = dev_run_job.get('pid')
    dev_run_all = dev_run_job.get('run_all')


def should_process_in_dev(pid):
    if os.environ.get('WFS_DEV_RUN_ALL', '').lower() in {'1', 'true', 'yes'}:
        return True
    if FLASK_ENV != 'development' or dev_run_all != 'false':
        return True
    if isinstance(dev_run_job_pid, list):
        return pid in dev_run_job_pid
    if isinstance(dev_run_job_pid, str):
        return pid == dev_run_job_pid
    return True
