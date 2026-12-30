"""Synchronize the scheduler's job set and statistics under the configuration lock."""
import json
import logging

from app.bootstrap import coordination, scheduler_registration, task_loader
from app.bootstrap.database import GaussDB
from app.bootstrap.schedule_scope import should_process_in_dev
from app.bootstrap.scheduler_events import ensure_listener_registered
from app.extensions import scheduler

logger = logging.getLogger(__name__)


def remove_schedule(pid):
    """Remove a single registration under the configuration lock."""
    scheduler_registration.remove_job(scheduler, pid)


def _sync_job_stats(job_list, *, prune_missing):
    with GaussDB() as db:
        existing = {row[0] for row in db.execute_query_sql('SELECT pid FROM wfs_job_stats')}
        db.begin_transaction()
        try:
            if prune_missing:
                missing = existing - {row[0] for row in job_list}
                if missing:
                    # This includes recycled tasks. Read only their IDs on this connection.
                    preserved = {row[0] for row in db.execute_query_sql('SELECT pid FROM wfs_package_tasks')}
                    for pid in missing - preserved:
                        db.execute_sql('DELETE FROM wfs_job_stats WHERE pid=?', params=(pid,))
            for pid, group, folder, name, enabled in job_list:
                if pid in existing:
                    db.execute_sql('UPDATE wfs_job_stats SET group_name=?,folder_name=?,task_name=?,'
                                   'scheduling_stat=? WHERE pid=?', params=(group, folder, name, enabled, pid))
                else:
                    db.execute_sql('INSERT INTO wfs_job_stats(pid,group_name,folder_name,task_name,'
                                   'scheduling_stat,failed_times) VALUES(?,?,?,?,?,0)',
                                   params=(pid, group, folder, name, enabled))
            db.set_commit()
        except Exception:
            db.set_rollback()
            raise


def sync_schedules(task_pid=None, action='refresh', *, task_root=None):
    """Callers hold the configuration lock across discovery, registration and stats."""
    task_loader.invalidate_task_cache()
    full_refresh = task_pid is None
    discovered = set()
    rows = []
    for spec in task_loader.discover_task_specs(task_root):
        pid = spec.get('pid')
        if not pid:
            continue
        discovered.add(pid)
        if task_pid and pid != task_pid:
            continue
        if full_refresh and not should_process_in_dev(pid):
            continue
        if scheduler_registration.apply_schedule(scheduler, spec, targeted=bool(task_pid), action=action):
            rows.append((pid, spec.get('group_name'), spec.get('folder_name'),
                         spec.get('task_name'), spec.get('raw_start', 'false')))

    if task_pid and task_pid not in discovered:
        raise ValueError('task not found: {}'.format(task_pid))
    if full_refresh:
        for job in scheduler.get_jobs():
            if not str(job.id).startswith('manual_') and job.id not in discovered:
                scheduler_registration.remove_job(scheduler, job.id)

    ensure_listener_registered()
    logger.info('lens(job_list):%s', len(rows))
    _sync_job_stats(rows, prune_missing=full_refresh)


def reconcile_configuration():
    """Retry only unapplied revisions. Release the database connection before registration."""
    # Serialize the check and refresh with recycle/restore. A recycled task's
    # disabled configuration remains in the database for a future restore.
    with coordination.configuration_lock:
        with GaussDB() as db:
            pending = db.execute_query_sql(
                'SELECT c.pid, t.payload FROM wfs_task_config c '
                'LEFT JOIN wfs_config_application a ON c.pid=a.pid '
                'LEFT JOIN wfs_package_tasks t ON c.pid=t.pid '
                'WHERE a.pid IS NULL OR c.version<>a.version OR a.status<>?',
                params=('applied',),
            )
        for pid, task_payload in pending:
            try:
                if task_payload and json.loads(task_payload).get('deleted_at'):
                    continue
                sync_schedules(task_pid=pid, action='refresh')
            except Exception:
                logger.exception('configuration reconciliation failed: %s', pid)
