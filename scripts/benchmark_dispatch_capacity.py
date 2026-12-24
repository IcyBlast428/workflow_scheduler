"""Replay an automatic firing burst and a staggered wave on disposable PostgreSQL."""
import argparse
import atexit
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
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


@contextmanager
def synthetic_catalog(specs):
    # Keep the production cache and PID lookup on the dispatch path for both waves.
    from app.bootstrap import task_loader
    with patch.object(task_loader, '_discover_task_specs', new=lambda task_root: specs):
        task_loader.invalidate_task_cache()
        try:
            yield
        finally:
            task_loader.invalidate_task_cache()


def replay(options, spread, root):
    from scripts.dispatch_replay_metrics import ReplayMetrics
    from scripts.dispatch_replay_pool import PoolProbe
    from app.bootstrap import core, execution_requests as queue, operational_policy as policy
    from app.bootstrap import runtime_metrics, operations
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
    collector = ReplayMetrics(root / prefix, bounded=options.rounds > 1)

    save_history = operations.save_history

    def complete(record, **kwargs):
        before = time.perf_counter()
        save_history(record, **kwargs)
        collector.record('task:history_save', (time.perf_counter() - before) * 1000)

    registration = []
    ticks = queue.dispatch_ticks()

    def register_wave(started, planned):
        for wave in range(options.waves):
            time.sleep(max(0, started + wave * 60 - time.monotonic()))
            before = time.monotonic()
            for job in jobs:
                queue.enqueue_scheduled(job, planned + timedelta(minutes=wave))
            registration.append(round(time.monotonic() - before, 3))

    def drain_batch():
        batch_start = time.monotonic()
        arrivals = producer.submit(register_wave, batch_start, business_now())
        running = set()
        for periodic in ticks:
            if arrivals.done():
                arrivals.result()
            if periodic:
                collector.sample()
            queue.dispatch(sweep=periodic)
            for job in scheduler.get_jobs():
                if job.id.startswith('manual_' + prefix):
                    scheduler.remove_job(job.id)
                    running.add(workers.submit(core.execute_manual, *job.args, **job.kwargs))
            for future in tuple(running):
                if future.done():
                    future.result()
                    running.remove(future)
            if arrivals.done() and not running:
                arrivals.result()
                with GaussDB() as db:
                    outstanding = db.execute_query_sql(
                        "SELECT COUNT(*) FROM wfs_state_admission_work_requests WHERE status IN ('pending','dispatching')"
                    )[0][0]
                if not outstanding:
                    break
            if time.monotonic() - batch_start > (options.waves-1)*60 + options.expiry + options.duration + 120:
                raise RuntimeError('Replay did not drain before its deadline')

    # Plain callables avoid retaining every DB measurement and execution in Mock.call_args_list.
    soak = None
    with (PoolProbe() as pool, synthetic_catalog(specs),
          patch.object(runtime_metrics, '_current', new=lambda: collector),
          patch.object(operations, 'save_history', new=complete),
          patch('app.bootstrap.notifications.get_runtime_env', new=lambda: 'production'),
          ThreadPoolExecutor(max_workers=options.concurrency) as workers,
          ThreadPoolExecutor(max_workers=1) as producer):
        collector.begin()
        started = time.monotonic()
        if options.rounds == 1:
            drain_batch()
        else:
            from scripts.dispatch_replay_soak import run_rounds
            soak = run_rounds(options, pool, drain_batch)
        elapsed = time.monotonic() - started
        resources = collector.finish()
        if soak:
            readings = [resources['scheduler_rss_peak_mib'], *(row['rss_mib'] for row in soak['rounds'])]
            resources['scheduler_rss_peak_mib'] = max((rss for rss in readings if rss is not None), default=None)
    from scripts.dispatch_replay_audit import audit_replay
    expected = options.plans * options.waves * options.rounds
    with GaussDB() as db:
        audit = audit_replay(db, prefix, expected)
    return dict(stagger_seconds=spread, elapsed_seconds=round(elapsed, 2),
                **({'soak': soak} if soak else {}),
                committed=audit['committed'], rejected=audit['rejected'],
                concurrency=options.concurrency, interval_ms=options.interval_ms, duration=options.duration,
                interval_mode=options.interval_mode, adaptive_min_ms=options.adaptive_min_ms,
                expiry=options.expiry, waves=options.waves, catalog=options.catalog, load_protection=options.load_protection,
                registration_seconds=registration, resources=resources, pool=pool.report(), audit=audit,
                **collector.totals, start_delay_p95_ms=(audit['start_delay'] or {}).get('p95_ms'),
                admission_lock=collector.summary('lock:admission'),
                journal_lock=collector.summary('lock:journal'),
                dispatch_wait=collector.summary('queue:dispatch_wait'),
                pool_checkout=collector.summary('database:pool_wait'),
                history_save=collector.summary('task:history_save'))


def check_result(result, strict):
    """Always reconcile counts, and optionally require every plan to succeed."""
    expected = result['audit']['expected']
    if (result['planned'] != expected or result['committed'] != result['started']
            or result['committed'] + result['rejected'] + result['expired'] != expected):
        raise SystemExit('Replay counts did not reconcile. See replay metrics above.')
    pool = result['pool']
    if strict and (not result['audit']['verified'] or result['committed'] != expected
                   or result['audit']['timed_executions'] != expected
                   or result['audit']['peak_active'] > result['concurrency']
                   or not result.get('soak', {}).get('verified', True)
                   or pool['timeouts'] or pool['in_use'] or pool['waiting']):
        raise SystemExit('Not all plans completed cleanly. See replay metrics above.')


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', type=int, default=150)
    parser.add_argument('--plans', type=int, default=75)
    parser.add_argument('--waves', type=int, default=1, help='Repeat each minute for 1 to 4 waves per scenario')
    parser.add_argument('--rounds', type=int, default=1,
                        help='Repeat peak batches after draining, sharing one pool and worker group (up to 200)')
    parser.add_argument('--probe-recovery', action='store_true',
                        help='In a middle round, inject a stale test connection and a failed checkpoint')
    parser.add_argument('--duration', type=float, default=1, help='Synthetic child running time in seconds')
    parser.add_argument('--concurrency', type=int, default=4)
    parser.add_argument('--interval-ms', type=int, default=1000)
    parser.add_argument('--interval-mode', choices=('fixed', 'adaptive'), default='fixed')
    parser.add_argument('--adaptive-min-ms', type=int, choices=(100, 250, 500), default=250)
    parser.add_argument('--spread', type=int, default=59, help='Maximum stagger offset in seconds')
    parser.add_argument('--expiry', type=int, default=180, help='Deadline from the planned time, in seconds')
    parser.add_argument('--scenario', choices=['both', 'peak', 'stagger'], default='both')
    parser.add_argument('--strict', action='store_true', help='Fail unless all plans ran successfully and reconciled')
    parser.add_argument('--load-protection', action='store_true', help='Enable the configured CPU and memory gates')
    options = parser.parse_args(argv)
    if not (1 <= options.plans <= options.catalog <= 1000 and 1 <= options.waves <= 4 and 1 <= options.concurrency <= 20
            and 100 <= options.interval_ms <= 60000 and 0 <= options.duration <= 60
            and 1 <= options.expiry <= 600 and 1 <= options.spread <= 300
            and (options.scenario == 'peak' or options.spread < options.expiry)
            and 1 <= options.rounds <= 200 and options.rounds * options.plans <= 10000
            and (options.rounds == 1 or (options.waves == 1 and options.scenario == 'peak'))
            and (not options.probe_recovery or options.rounds >= 3)):
        parser.error('Invalid replay bounds; see the capacity guide.')
    return options


def main():
    options = parse_args()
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
                'start_interval_ms':options.interval_ms, 'max_wait_seconds':options.expiry,
                'interval_mode':options.interval_mode, 'adaptive_min_ms':options.adaptive_min_ms,
                'load_protection':options.load_protection}, 'benchmark')
    scenarios = {'both': (0, options.spread), 'peak': (0,), 'stagger': (options.spread,)}
    for spread in scenarios[options.scenario]:
        result = replay(options, spread, root)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        check_result(result, options.strict)


if __name__ == '__main__':
    main()
