"""In-pod commands for the isolated three-node Kubernetes acceptance fixture."""
import json
import os
from pathlib import Path
import sys
import time


def dispatch(run_id, node, slow=False):
    from app.bootstrap import cluster_jobs, operations
    from app.bootstrap.global_vars import runnings
    os.environ['WFS_JOB_PINNED_NODES'] = json.dumps({'daily': node})
    record = operations.read_run(run_id)
    reservation = runnings.claim('daily')
    assert reservation is not None
    try:
        cluster_jobs.run(record, reservation, {'WFS_PARAMETERS_JSON': json.dumps({'slow': slow}),
                         'WFS_TASK_CONNECTIONS_JSON': '{}'}, {'resources': {'cpu_percent': 25, 'memory_mb': 256}},
                         {'memory_mb': 0, 'cpu_seconds': 0, 'file_mb': 8}, 150)
    finally:
        runnings.remove(reservation)
    done = operations.read_run(run_id)
    assert done['status'] == 'success' and done['execution_node'] == node and done['history_saved'], done.get('reason')


def recover_and_cancel(run_id, expected_uid):
    from app.bootstrap import cluster_jobs, operations
    from app.bootstrap.database import GaussDB
    from app.bootstrap.global_vars import runnings
    record = operations.read_run(run_id)
    assert record['cluster_job_uid'] == expected_uid and record['status'] == 'running'
    client = cluster_jobs.Client()
    try:
        job = client.call('GET', 'jobs', cluster_jobs.job_name(run_id))
        assert job['metadata']['uid'] == expected_uid
        operations._recover_record(record)
        assert runnings.count('daily') == 1
        runnings.cancel('daily')
        for _ in range(110):
            if runnings.count('daily') == 0:
                break
            time.sleep(1)
        assert runnings.count('daily') == 0, 'Observer failed to release reservation'
        done = operations.read_run(run_id)
        assert (done['cluster_job_uid'], done['status'], done['state'], done['history_saved']) == (
            expected_uid, 'cancelled', -15, True), (done.get('status'), done.get('state'), done.get('reason'))
        with GaussDB() as db:
            assert db.execute_query_sql('SELECT COUNT(*) FROM wfs_run_history WHERE id=? AND state=-15',
                                        params=(run_id,))[0][0] == 1
        name = cluster_jobs.job_name(run_id)
        for _ in range(15):
            job = client.call('GET', 'jobs', name, optional=True)
            secret = client.call('GET', 'secrets', name, optional=True)
            pods = client.call('GET', 'pods', query={'labelSelector': cluster_jobs.RUN_LABEL+'='+run_id})['items']
            if not any((job, secret, pods)):
                break
            time.sleep(1)
        else:
            raise AssertionError('Kubernetes did not finish deleting Job, Secret and Pod')
    finally:
        client.close()


def schedule(digest, version, node):
    from datetime import timedelta
    from app.bootstrap import execution_requests, operations, task_packages
    from app.bootstrap.execution import execute_py
    from app.bootstrap.scheduled_executor import ScheduledExecutor
    from app.bootstrap.schedule_config import _save_schedule_record
    from app.bootstrap.timebase import business_now
    from app.extensions import scheduler
    import shutil
    os.environ.update(WFS_JOB_TASKS='daily', WFS_JOB_PINNED_NODES=json.dumps({'daily': node}))
    cached = Path(os.environ['WFS_CLUSTER_CACHE']) / digest
    root = task_packages.release_dir('daily', version)
    root.mkdir(parents=True)
    shutil.copytree(cached / 'code', root / 'code')
    shutil.copyfile(cached / '.release.json', root / '.release.json')
    (root / 'environment').symlink_to(cached / 'environment', target_is_directory=True)
    manifest = task_packages._manifest(root / 'code')
    data = dict(pid='daily', version=version, created_at=operations.now(), status='applied', main_file='main.py',
                python='environment/bin/python', manifest=manifest, checksum=task_packages._checksum(manifest),
                cluster_bundle=digest)
    task_packages._write_release(data, insert=True)
    task = task_packages.task('daily')
    task.update(active_version=version, group_name='fixture', folder_name='daily', task_name='Daily')
    task_packages._write_task(task)
    spec = dict(pid='daily', task_dir=root/'code', main_file='main.py', task_name='Daily',
                group_name='fixture', folder_name='daily')
    _save_schedule_record(spec, 'date', {}, 'once', dict(enabled=True, timeout_seconds=90))
    scheduler.scheduler.add_executor(ScheduledExecutor(max_workers=2))
    scheduler.scheduler.start()
    try:
        planned = business_now() + timedelta(seconds=2)
        scheduler.scheduler.add_job(execute_py, 'date', run_date=planned,
                                    args=[str(root/'code/main.py'), 'daily', 'Daily', '/fixture/daily', 90,
                                          'fixture', 'daily', str(root/data['python']), 1],
                                    kwargs={'limits': {'_schedule_revision': 1}}, misfire_grace_time=60)
        for _ in range(60):
            execution_requests.dispatch()
            rows = [r for r in execution_requests.snapshot('daily') if r['kind'] == 'scheduled']
            if rows and rows[0]['status'] not in ('pending', 'dispatching'):
                assert len(rows) == 1 and rows[0]['status'] == 'accepted', rows
                done = operations.read_run(rows[0]['run_id'])
                if done['history_saved']:
                    assert (done['status'], done['source'], done.get('execution_node'), done['execution_backend']) == (
                        'success', 'scheduled', node, 'kubernetes'), done.get('reason')
                    assert done['cluster_job_uid']
                    print(done['run_id'], flush=True)
                    return
            time.sleep(1)
        raise AssertionError('Automatic firing did not complete')
    finally:
        scheduler.scheduler.shutdown()


if __name__ == '__main__':
    command, *params = sys.argv[1:]
    if command == 'dispatch':
        dispatch(params[0], params[1], slow='slow' in params[2:])
    elif command == 'recover':
        recover_and_cancel(*params)
    elif command == 'schedule':
        schedule(*params)
