"""Shared task and event read model for HTTP polling and scheduler snapshots."""
import hashlib
import json

from app.bootstrap.database import GaussDB
from app.bootstrap.global_vars import TASK_DIR
from app.bootstrap.running_state import ignores, runnings
from app.bootstrap.task_loader import discover_task_specs
from app.bootstrap.timebase import business_now
from app.extensions import scheduler
from app.settings import WFS_ENABLE_SCHEDULER


def local_runtime_index():
    return {job.id: job for job in scheduler.get_jobs()}, runnings.counts_by_task()


def task_invalid(spec, snapshot):
    # The scheduler and Web task catalogs may have refreshed at different times.
    return bool(spec.get('error') or spec.get('main_file_error') or snapshot.get('state') == 'invalid')


def task_runtime(spec, shared=None, *, local=None):
    pid = spec.get('pid') or spec.get('folder_name')
    if shared is not None:
        value = shared.get(pid, {})
        # Older snapshots may only carry the pending flag.
        active = bool(value.get('running_instances', value.get('pending')))
        result = {**value, 'state': value.get('state', 'false'), 'pending': active,
                  'running_instances': value.get('running_instances', 0), 'next_run_time': value.get('next_run_time', '')}
    else:
        if local is None:
            job, instances = scheduler.get_job(pid), runnings.count(pid)
        else:
            jobs, counts = local
            job, instances = jobs.get(pid), counts.get(pid, 0)
        next_time = getattr(job, 'next_run_time', None)
        result = {'state': 'pause' if pid in ignores else 'true' if job else 'false', 'pending': bool(instances), 'running_instances': instances, 'next_run_time': next_time.strftime('%Y-%m-%d %H:%M:%S') if next_time else ''}
    if task_invalid(spec, result):
        result['state'] = 'invalid'
    return result


def latest_log_marker():
    try:
        with GaussDB() as db:
            rows = db.execute_query_sql('''
                SELECT end_time, MAX(id), COUNT(*) FROM wfs_run_history
                WHERE end_time = (SELECT MAX(end_time) FROM wfs_run_history)
                GROUP BY end_time
                ''')
        if not rows:
            return {'latest_end_time': '', 'count': 0}
        end_time, run_id, count = rows[0]
        return {'latest_end_time': str(end_time or ''), 'latest_id': run_id, 'count': int(count)}
    except Exception as exc:
        return {'latest_end_time': '', 'count': 0, 'error': str(exc)}

def task_revision(rows):
    # Stable across Web workers and scheduler restarts. Only the digest is public.
    encoded = json.dumps(rows, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.blake2s(encoded.encode('utf-8'), digest_size=16).hexdigest()

def event_snapshot(specs=None):
    if specs is None:
        specs = discover_task_specs(TASK_DIR)
    local = local_runtime_index()
    tasks, catalog = [], []
    for spec in sorted(specs, key=lambda item: item.get('pid') or item.get('folder_name') or ''):
        pid = spec.get('pid') or spec.get('folder_name')
        runtime = task_runtime(spec, local=local)
        if runtime['state'] != 'true':
            runtime['next_run_time'] = ''
        task = dict(runtime, id=pid, max_instances=spec.get('max_instances') or 1,
                    schedule_configured=spec.get('schedule_configured'), schedule_enabled=spec.get('schedule_enabled'))
        tasks.append(task)
        # Invalidate the Web catalog after a rename or deployment, not every time a job starts.
        catalog.append((pid, spec.get('task_release'), (spec.get('config_record') or {}).get('version'),
                        spec.get('task_name'), spec.get('group_name'), spec.get('folder_name'),
                        spec.get('main_file'), spec.get('error') or spec.get('main_file_error'),
                        task['max_instances'], task['schedule_configured'], task['schedule_enabled']))
    catalog_revision = task_revision(catalog)
    return {'server_time': business_now().strftime('%Y-%m-%d %H:%M:%S'), 'tasks': tasks,
            'catalog_revision': catalog_revision, 'task_revision': task_revision((catalog_revision, tasks)),
            'logs': latest_log_marker(),
            'scheduler': {'enabled': WFS_ENABLE_SCHEDULER, 'job_count': len(local[0]) if WFS_ENABLE_SCHEDULER else 0}}
