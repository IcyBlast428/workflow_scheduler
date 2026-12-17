"""Isolated fault injection and endurance tests, launched via isolated_drill.sh."""
import argparse
import atexit
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
from types import SimpleNamespace

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.test_database import configure, connection_options


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def report(event, **values):
    print(json.dumps(dict(at=datetime.now().isoformat(timespec='seconds'), event=event, **values),
                     ensure_ascii=False), flush=True)


def wait_for(probe, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if probe():
            return
        time.sleep(.1)
    raise TimeoutError(f'Drill deadline exceeded: {probe}')


def verify_cluster():
    tag = os.environ.get('DRILL_CLUSTER', '')
    check(os.environ.get('WFS_CI_POSTGRES') == 'true' and os.environ.get('PGHOST') == '127.0.0.1'
          and re.fullmatch('drill_[a-f0-9]{24}', tag), 'Use isolated_drill.sh with a fresh container')
    options = connection_options()
    check(options['port'] not in (5432, 15433), 'Refusing standard database ports')
    with psycopg.connect(**{**options, 'dbname': 'postgres'}, autocommit=True) as admin:
        check(admin.execute('SHOW cluster_name').fetchone() == (tag,), 'Not our disposable cluster')


@contextmanager
def disconnected():
    # The control connection must attest its own cluster before changing anything.
    options = connection_options()
    with psycopg.connect(**{**options, 'dbname': 'postgres'}, autocommit=True) as admin:
        check(admin.execute('SHOW cluster_name').fetchone() == (os.environ['DRILL_CLUSTER'],),
              'Not our disposable cluster')
        admin.execute('ALTER DATABASE wfstest ALLOW_CONNECTIONS false')
        try:
            admin.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='wfstest'")
            try:
                with psycopg.connect(**options, connect_timeout=3):
                    raise RuntimeError('Test database still accepts connections')
            except psycopg.OperationalError:
                pass
            yield
        finally:
            admin.execute('ALTER DATABASE wfstest ALLOW_CONNECTIONS true')


def fixture(root):
    script = root / 'scheduled.py'
    script.write_text("print('done')\n")
    spec = dict(pid='probe_task', main_file_path=str(script), task_name='Probe', dir_name='',
                group_name='drill', folder_name='fixture', timeout_seconds=20, python_executable='',
                max_instances=1, schedule_enabled=True, config_record={'version': 1}, schedule_form={})
    job = SimpleNamespace(args=[str(script), spec['pid'], 'Probe', '', 20, 'drill', 'fixture', '', 1],
                          kwargs={'limits': {'_schedule_revision': 1}}, misfire_grace_time=600)
    return spec, job


def drain(count):
    from app.bootstrap import core, execution_requests as queue
    from app.extensions import scheduler

    completed = 0
    def step():
        nonlocal completed
        queue.dispatch()
        for task in scheduler.get_jobs():
            check(task.id.startswith('manual_probe_'), 'Unexpected task in disposable scheduler')
            scheduler.remove_job(task.id)
            core.execute_manual(*task.args, **task.kwargs)
            completed += 1
        return completed >= count

    wait_for(step, 45)
    check(completed == count, 'Unexpected number of starts')


def outage(root, job, seconds):
    from app.bootstrap import execution, execution_requests as queue, operations, schedule_spool
    from app.bootstrap.database import GaussDB
    from app.bootstrap.timebase import business_now
    from scripts.dispatch_replay_audit import audit_replay
    from scripts.dispatch_replay_soak import _checkpoint_restored

    script = root / 'running.py'
    script.write_text("""from pathlib import Path
import time
Path('ready').touch()
while not Path('release').exists():
    time.sleep(.05)
Path('finished').touch()
""")
    run = operations.create_run('inflight')
    planned = []
    with ThreadPoolExecutor(1) as worker:
        result = worker.submit(execution.execute_py, script, 'inflight', timeout_seconds=40, run_id=run)
        wait_for(lambda: (root / 'ready').exists() and operations.read_run(run)['status'] == 'running')
        with disconnected():
            started = time.monotonic()
            report('disconnected', seconds=seconds)
            (root / 'release').touch()
            check(result.result(timeout=50) == 0 and (root / 'finished').exists(), 'In-flight task failed')
            check((operations._directory / (run + '.json')).is_file(), 'Missing offline execution file')
            for offset in range(0, seconds, 60):
                time.sleep(max(0, started + offset - time.monotonic()))
                planned.append(business_now())
                queue.enqueue_scheduled(job, planned[-1])
                receipts = len(list(schedule_spool.directory().glob('*.json')))
                check(receipts == len(planned), 'Missing offline scheduled receipt')
                report('deferred', receipts=receipts)
            time.sleep(max(0, started + seconds - time.monotonic()))
    duration = time.monotonic() - started
    for _ in range(2):
        operations.maintenance()
        schedule_spool.recover(queue._persist_scheduled)
    check(_checkpoint_restored(run) and operations.read_run(run)['status'] == 'success',
          'Terminal result missing or duplicated after recovery')
    check(not list(schedule_spool.directory().glob('*.json')), 'Scheduled recovery did not drain')
    check(len(queue.snapshot()) == len(planned), 'Missing recovered requests')
    drain(len(planned))
    for when in planned:
        queue.enqueue_scheduled(job, when)
    queue.dispatch()
    with GaussDB() as db:
        audit = audit_replay(db, 'probe_', len(planned))
    report('recovered', offline_seconds=round(duration, 2), inflight_history=1, audit=audit)
    check(audit['verified'], 'Recovery did not reconcile')


def crash(root):
    """Only the scheduler process started here may be signalled."""
    import subprocess
    from app.bootstrap import operations, process_guard
    from scripts.dispatch_replay_soak import _checkpoint_restored

    script = root / 'crash.py'
    script.write_text("from pathlib import Path\nimport time\nPath('alive').touch()\ntime.sleep(45)\n")
    run = operations.create_run('crash')
    code = """
import sys, time
from app.extensions import scheduler
from app.bootstrap.execution import execute_py
scheduler.scheduler.add_job(execute_py, 'date', args=[sys.argv[1], 'crash'],
                            kwargs={'timeout_seconds': 60, 'run_id': sys.argv[2]})
scheduler.scheduler.start()
time.sleep(60)
"""
    with subprocess.Popen([sys.executable, '-c', code, str(script), run]) as child:
        try:
            wait_for(lambda: (root / 'alive').exists() and operations.read_run(run)['status'] == 'running')
            record = operations.read_run(run)
            check(record.get('process_identity') and not process_guard.stopped(record), 'Missing live worker')
        finally:
            child.kill()
            child.wait(timeout=5)
            operations.maintenance(recover=True)
    operations.maintenance(recover=True)
    record = operations.read_run(run)
    wait_for(lambda: process_guard.stopped(record))
    check(record['status'] == 'interrupted' and record['exit_cause'] == 'scheduler_restart'
          and _checkpoint_restored(run), 'Incorrect restart reconciliation')
    report('crash', status=record['status'], cause=record['exit_cause'], history=1, surviving_workers=0)


def log_flood(root):
    import resource
    from app.bootstrap import operations, execution
    script = root / 'logs.py'
    script.write_text("""import sys
block = b'x' * 65536
for _ in range(1024):
    sys.stdout.buffer.write(block)
""")
    run = operations.create_run('logs')
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    check(execution.execute_py(script, 'logs', run_id=run, timeout_seconds=60) == 0, 'Log producer failed')
    growth = (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) / 1024
    record = operations.read_run(run)
    size = operations.run_path(run, 'log').stat().st_size
    report('log_flood', produced_mib=64, stored_bytes=size, peak_rss_growth_mib=round(growth, 2))
    check(record['log_truncated'] and not record['log_error'] and record['history_saved']
          and size == 5 * 1024 ** 2 and growth < 32, 'Log retention or memory bound exceeded')


def descendants(root):
    from app.bootstrap import operations, execution, process_guard
    script = root / 'subtree.py'
    script.write_text("""import subprocess, signal, sys, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN)
children = [subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(40)']) for _ in range(4)]
Path('children').write_text(' '.join(str(child.pid) for child in children))
time.sleep(40)
""")
    run = operations.create_run('subtree')
    execution.execute_py(script, 'subtree', run_id=run, timeout_seconds=3)
    record = operations.read_run(run)
    pids = (root / 'children').read_text().split()

    def stopped(pid):
        try:
            return Path('/proc', pid, 'stat').read_text().rsplit(')', 1)[1].split()[0] in ('Z', 'X')
        except FileNotFoundError:
            return True

    wait_for(lambda: process_guard.stopped(record) and all(map(stopped, pids)))
    check(len(pids) == 4 and record['status'] == 'timed_out' and record['exit_cause'] == 'timeout'
          and not record.get('cleanup_pending'), 'Timeout cleanup incomplete')
    report('timeout', children=len(pids), status=record['status'], live_descendants=0)


def disk(job):
    from unittest.mock import patch
    from app.bootstrap import dispatch_control as control, execution_requests as queue
    from app.bootstrap import operations, operational_policy as policy
    from app.bootstrap.timebase import business_now
    from scripts.dispatch_replay_soak import _checkpoint_restored

    policy.save('dispatch', '', dict(policy.load('dispatch'), disk_min_mb=100), 'drill')
    queue.enqueue_scheduled(job, business_now())
    with patch('shutil.disk_usage', return_value=SimpleNamespace(free=50 * 1024 ** 2)):
        control.sample_disk(100)
        queue.dispatch()
        message = queue.queue_status()['resource_reason']
        check('低于保护阈值' in message and queue.snapshot()[0]['status'] == 'pending', 'Unsafe disk gate')
        try:
            operations.create_run('blocked')
        except RuntimeError as exc:
            check('空间不足' in str(exc), 'Missing disk warning')
        else:
            raise RuntimeError('New execution created below disk threshold')
    for i in range(1, 4):
        control.sample_disk(100)
        check(bool(control.reason(include_interval=False)) == (i < 3), 'Disk gate recovery mismatch')
    drain(1)
    row = queue.snapshot()[0]
    check(row['status'] == 'accepted' and _checkpoint_restored(row['run_id'])
          and operations.read_run(row['run_id'])['status'] == 'success', 'Lost queued task')
    report('disk', simulated_free_mib=50, threshold_mib=100, warning=message, recovery_samples=3, completed=1)


def growth(rows):
    """Compare typical drained states, allowing pool warmup and small allocator drift."""
    from statistics import median

    window = min(12, len(rows) // 3)
    first = rows[window:2 * window]
    last = rows[-window:]
    limits = dict(rss_mib=16, threads=1, descriptors=4, idle=2)
    delta = {key: round(median(r[key] for r in last) - median(r[key] for r in first), 2)
             for key in limits}
    return dict(window=window, delta=delta, limits=limits,
                within_limits=all(delta[key] <= limits[key] for key in limits))


def soak(job, smoke):
    from datetime import timedelta
    from app.extensions import scheduler
    from app.bootstrap import dispatch_control, execution, execution_requests as queue, operations, schedule_spool
    from app.bootstrap.database import GaussDB
    from app.bootstrap.scheduled_executor import ScheduledExecutor
    from app.bootstrap.timebase import business_now
    from scripts.dispatch_replay_audit import audit_replay
    from scripts.dispatch_replay_pool import PoolProbe
    from scripts.dispatch_replay_soak import _drained, _snapshot

    count, interval = (3, 10) if smoke else (864, 300)
    readings = []
    engine = scheduler.scheduler
    with PoolProbe() as pool:
        engine.add_executor(ScheduledExecutor(4))
        first = business_now() + timedelta(seconds=1)
        engine.add_job(execution.execute_py, 'interval', id='probe_task', seconds=interval,
                       args=job.args, kwargs=job.kwargs, start_date=first, misfire_grace_time=30,
                       end_date=first + timedelta(seconds=(count - 1) * interval))
        start = time.monotonic() + 1
        engine.start()
        try:
            report('start', plans=count, interval_seconds=interval, duration_seconds=count * interval)
            next_maintenance = 0
            for periodic in queue.dispatch_ticks():
                if periodic:
                    dispatch_control.sample()
                queue.dispatch(sweep=periodic)
                if not periodic:
                    continue
                schedule_spool.recover(queue._persist_scheduled)
                elapsed = time.monotonic() - start
                if elapsed >= next_maintenance:
                    operations.maintenance()
                    next_maintenance += 60
                index = len(readings)
                age = elapsed - index * interval
                if index < count and age >= 4:
                    row = _snapshot(pool, index + 1, age)
                    # This sample is taken after a fixed delay, not a drain timer.
                    row['sample_after_seconds'] = row.pop('drain_seconds')
                    if not _drained(row, index + 1) or schedule_spool.has_backlog():
                        check(age < min(60, interval - 1), f'Work did not drain: {row}')
                        continue
                    readings.append(row)
                    report('sample', **row)
                if elapsed >= count * interval:
                    break
        finally:
            engine.shutdown(wait=True)
        check(len(readings) == count, 'Missing soak samples')
        trend = growth(readings)
        with GaussDB() as db:
            audit = audit_replay(db, 'probe_', count)
        stats = pool.report()
        passed = (audit['verified'] and trend['within_limits']
                  and not any(stats[k] for k in ('in_use', 'waiting', 'timeouts')))
        report('final', passed=passed, seconds=round(time.monotonic() - start, 1),
               trend=trend, audit=audit, pool=stats)
        check(passed, 'Endurance acceptance checks failed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['outage', 'faults', 'soak'])
    parser.add_argument('--outage-seconds', type=int, default=300)
    parser.add_argument('--smoke', action='store_true', help='Use three 10-second intervals for soak only')
    args = parser.parse_args()
    check(1 <= args.outage_seconds <= 300, 'Invalid outage duration')
    verify_cluster()
    temp = tempfile.TemporaryDirectory(prefix='wfs-drill-')
    atexit.register(temp.cleanup)
    if args.mode == 'soak':
        # Pin the scheduler and worker sources for three days even on a branch switch.
        source = Path(__file__).resolve().parents[1] / 'app'
        snapshot = Path(temp.name) / 'source'
        shutil.copytree(source, snapshot / 'app',
                        ignore=shutil.ignore_patterns('dist', 'config', '__pycache__'))
        sys.path.insert(0, str(snapshot))
    root = configure(temp.name)
    os.environ['WFS_ENABLE_SCHEDULER'] = 'true'
    from scripts.benchmark_dispatch_capacity import synthetic_catalog
    from app.bootstrap import operational_policy as policy
    policy.save('dispatch', '', {**policy.load('dispatch'), 'max_active': 4, 'max_wait_seconds': 600,
                                 'start_interval_ms': 1000, 'load_protection': False}, 'drill')
    spec, job = fixture(root)
    with synthetic_catalog([spec]):
        if args.mode == 'outage':
            outage(root, job, args.outage_seconds)
        elif args.mode == 'faults':
            crash(root)
            log_flood(root)
            descendants(root)
            disk(job)
        else:
            soak(job, args.smoke)


if __name__ == '__main__':
    main()
