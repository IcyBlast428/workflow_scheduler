"""Replay an automatic firing burst and a staggered wave on disposable PostgreSQL."""
import argparse
import atexit
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def replay(options, spread, root):
    from app.bootstrap import core, execution_requests as queue, operational_policy as policy
    from app.bootstrap import execution, runtime_metrics, operations
    from app.bootstrap.database import GaussDB
    from app.bootstrap.timebase import business_now
    from app.extensions import scheduler

    prefix = 'stagger_' if spread else 'peak_'
    script = root / 'capacity_task.py'
    script.write_text(f'import time\ntime.sleep({options.duration})\n', encoding='utf-8')
    specs = [dict(pid=prefix + str(i), main_file_path=str(script), task_name='Capacity', dir_name='',
                  group_name='capacity', folder_name='fixture', timeout_seconds=90, python_executable='',
                  max_instances=1, schedule_enabled=True, config_record={'version':1}, schedule_form={})
             for i in range(options.catalog)]
    jobs = []
    for spec in specs[:options.plans]:
        pid = spec['pid']
        if spread:
            policy.save('task', pid, {**policy.load('task', pid), 'stagger_seconds':spread}, 'benchmark')
        jobs.append(SimpleNamespace(args=[str(script), pid, 'Capacity', '', 90, 'capacity', 'fixture', '', 1],
                                    kwargs={'limits':{'_schedule_revision':1}}, misfire_grace_time=options.expiry))
    # Fresh per-scenario collector keeps the previous wave's samples out of P95.
    collector = runtime_metrics.Collector(root / prefix)
    completion_times = []
    def complete(record):
        before = time.perf_counter()
        operations.save_history(record)
        completion_times.append((time.perf_counter() - before) * 1000)

    planned = business_now()
    started = time.monotonic()
    def register_wave():
        for wave in range(options.waves):
            time.sleep(max(0, started + wave * 60 - time.monotonic()))
            for job in jobs:
                queue.enqueue_scheduled(job, planned + timedelta(minutes=wave))
    with (patch.object(core, 'discover_task_specs', return_value=specs),
          patch.object(runtime_metrics, '_current', return_value=collector),
          patch.object(execution, 'save_history', side_effect=complete),
          patch('app.bootstrap.notifications.get_runtime_env', return_value='production'),
          ThreadPoolExecutor(max_workers=options.concurrency) as workers,
          ThreadPoolExecutor(max_workers=1) as producer):
        arrivals = producer.submit(register_wave)
        running = []
        while True:
            if arrivals.done():
                arrivals.result()
            queue.dispatch()
            for job in scheduler.get_jobs():
                if job.id.startswith('manual_' + prefix):
                    scheduler.remove_job(job.id)
                    running.append(workers.submit(core.execute_manual, *job.args, **job.kwargs))
            if arrivals.done() and all(f.done() for f in running):
                with GaussDB() as db:
                    outstanding = db.execute_query_sql(
                        "SELECT COUNT(*) FROM wfs_state_admission_work_requests WHERE status IN ('pending','dispatching')"
                    )[0][0]
                if not outstanding:
                    break
            if time.monotonic() - started > (options.waves-1)*60 + options.expiry + options.duration + 120:
                raise RuntimeError('Replay did not drain before its deadline')
            time.sleep(1)  # production dispatcher cadence
        for future in running:
            future.result()
    elapsed = time.monotonic() - started
    measurements = collector.collect()['metrics']
    capacity = collector.collect(capacity_only=True)
    with GaussDB() as db:
        committed = db.execute_query_sql("SELECT COUNT(*) FROM wfs_run_history WHERE pid LIKE ? AND state=0",
                                         params=(prefix + '%',))[0][0]
        rejected = db.execute_query_sql(
            "SELECT COUNT(*) FROM wfs_state_admission_work_requests WHERE pid LIKE ? AND status='rejected'",
            params=(prefix + '%',))[0][0]
    expected = options.plans * options.waves
    if (capacity['totals']['planned'] != expected or committed != capacity['totals']['started']
            or committed + rejected + capacity['totals']['expired'] != expected):
        raise RuntimeError(f"Replay counts did not reconcile: committed={committed}, totals={capacity['totals']}")
    return dict(stagger_seconds=spread, elapsed_seconds=round(elapsed, 2), committed=committed, rejected=rejected,
                **capacity['totals'], start_delay_p95_ms=capacity['delay_p95_ms'],
                admission_lock=measurements.get('lock:admission'),
                dispatch_wait=measurements.get('queue:dispatch_wait'),
                pool_checkout=measurements.get('database:pool_wait'),
                history_save=runtime_metrics.summarize(completion_times))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', type=int, default=150)
    parser.add_argument('--plans', type=int, default=75)
    parser.add_argument('--waves', type=int, default=1, help='Repeat each minute for 1 to 4 waves per scenario')
    parser.add_argument('--duration', type=float, default=1, help='Synthetic child running time in seconds')
    parser.add_argument('--concurrency', type=int, default=4)
    parser.add_argument('--interval-ms', type=int, default=1000)
    parser.add_argument('--spread', type=int, default=59, help='Maximum stagger offset in seconds')
    parser.add_argument('--expiry', type=int, default=180, help='Deadline from the planned time, in seconds')
    options = parser.parse_args()
    if not (1 <= options.plans <= options.catalog <= 500 and 1 <= options.waves <= 4 and 1 <= options.concurrency <= 20
            and 100 <= options.interval_ms <= 60000 and 0 <= options.duration <= 60
            and 1 <= options.spread < options.expiry <= 450 and options.spread <= 300):
        parser.error('Invalid replay bounds; see the capacity guide.')
    from scripts.test_database import configure
    temporary = tempfile.TemporaryDirectory(prefix='wfs-capacity-')
    # Remove files after the schema cleanup, pool shutdown and final metrics flush.
    atexit.register(temporary.cleanup)
    root = Path(temporary.name)
    configure(root)
    # Select the Scheduler's connection budget without starting its services.
    os.environ['WFS_ENABLE_SCHEDULER'] = 'true'
    os.environ['WFS_MAX_ACTIVE_RUNS'] = str(options.concurrency)
    from app.bootstrap import operational_policy as policy
    policy.save('dispatch', '', {**policy.load('dispatch'), 'max_active':options.concurrency,
                'start_interval_ms':options.interval_ms, 'max_wait_seconds':options.expiry}, 'benchmark')
    for spread in (0, options.spread):
        print(json.dumps(replay(options, spread, root), ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
