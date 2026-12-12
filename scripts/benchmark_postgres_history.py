"""Exercise real history reads and archival on a disposable, synthetic PostgreSQL schema."""
import argparse
import atexit
import base64
from contextlib import ExitStack
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
NOW = dt.datetime(2026, 1, 15, 20, 10)
TASKS = 150


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows', type=int, default=1_000_000, help='Online rows, plus 10 percent archived')
    parser.add_argument('--repeat', type=int, default=5, help='Measured calls after one warm-up')
    parser.add_argument('--oldest-first', action='store_true', help='Insert in chronological append order')
    args = parser.parse_args(argv)
    if not 30_000 <= args.rows <= 2_000_000 or not 1 <= args.repeat <= 10:
        parser.error('Expected 30000..2000000 rows and 1..10 repetitions')
    return args


def seed(db, rows, *, oldest_first=False):
    """Keep all fixture writes within the random schema made by scripts.test_database."""
    import re
    current = db.execute_query_sql('SELECT current_database(),current_schema()')[0]
    if (os.environ.get('WFS_POSTGRES_TEST') != 'true' or current[0] != 'wfstest'
            or not re.fullmatch('test_[a-f0-9]{16}', current[1] or '')
            or os.environ.get('WFS_DB_ID') != 'wfstest_' + current[1]):
        raise RuntimeError('Disposable PostgreSQL schema required')
    for table in ('wfs_run_history', 'wfs_run_history_archive', 'wfs_job_stats', 'wfs_run_summary', 'wfs_run_totals'):
        if db.execute_query_sql(f'SELECT 1 FROM {table} LIMIT 1'):
            raise RuntimeError('Refusing to modify existing history fixtures')
    db.execute_sql('SET statement_timeout=300000')
    # 10% today, 5% tied at one timestamp, 75% older, 10% ready for archiving.
    # Repeated timestamps stress cursor seeks after import or second-precision storage.
    series = 'generate_series(n,1,-1)' if oldest_first else 'generate_series(1,n)'
    db.execute_sql(f"""
        INSERT INTO wfs_run_history(id,pid,taskname,dirname,group_name,folder_name,
                                    summary_version,state,tasklog,start_time,end_time)
        SELECT md5('online-'||g::text),'task-'||mod(g,150)::text,'Task '||mod(g,150)::text,
               'synthetic','benchmark','fixture',1,
               CASE WHEN mod(g,37)=0 THEN -9 WHEN mod(g,11)=0 THEN 1 ELSE 0 END,
               repeat('x',100), ended-interval '2 seconds',ended
        FROM (
            SELECT g,stamp - CASE
                WHEN g<=n/10 THEN g * interval '72000 seconds' / (n/10)
                WHEN g<=n*15/100 THEN interval '2 days'
                WHEN g<=n*9/10 THEN interval '3 days' + (g-n*15/100)*interval '80 days'/(n*75/100)
                ELSE interval '120 days' + (g-n*9/10)*interval '1 second' END AS ended
            FROM (SELECT CAST(? AS timestamp) AS stamp, CAST(? AS integer) AS n) fixture
            CROSS JOIN LATERAL {series} g
        ) data""", params=(NOW, rows))
    db.execute_sql("""
        INSERT INTO wfs_run_history_archive(id,pid,taskname,state,tasklog,start_time,end_time)
        SELECT md5('archive-'||g::text),'task-'||mod(g,150)::text,'Task '||mod(g,150)::text,
               0,repeat('x',100),ended-interval '2 seconds',ended
        FROM (SELECT g, CAST(? AS timestamp)-interval '180 days'-g*interval '1 second' ended
              FROM generate_series(1,CAST(? AS integer)) g) data""", params=(NOW, rows//10))
    db.execute_sql("""
        INSERT INTO wfs_run_summary(pid,bucket,status,executions)
        SELECT pid,date_trunc('hour',end_time),
               CASE state WHEN 0 THEN 'success' WHEN -9 THEN 'timed_out' ELSE 'failed' END,COUNT(*)
        FROM wfs_run_history GROUP BY 1,2,3""")
    db.execute_sql("""INSERT INTO wfs_run_totals(pid,failures)
        SELECT pid,COUNT(*) FROM wfs_run_history WHERE state<>0 GROUP BY pid""")
    db.execute_sql("""INSERT INTO wfs_job_stats(pid,task_name,last_status)
        SELECT 'task-'||g::text,'Task '||g::text,0 FROM generate_series(0,149) g""")
    for table in ('wfs_run_history', 'wfs_run_history_archive', 'wfs_run_summary', 'wfs_run_totals'):
        db.execute_sql('ANALYZE ' + table)


def plan_info(db, sql, params):
    raw = db.execute_query_sql('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' + sql, params=params)[0][0]
    plan = (json.loads(raw) if isinstance(raw, str) else raw)[0]['Plan']
    stack, indexes, scans, filtered = [plan], set(), set(), 0
    while stack:
        node = stack.pop()
        stack.extend(node.get('Plans', []))
        filtered += node.get('Rows Removed by Filter', 0) * node['Actual Loops']
        if 'Index Name' in node:
            indexes.add(node['Index Name'])
        if 'Scan' in node['Node Type']:
            scans.add(node['Node Type'])
    return dict(indexes=sorted(indexes), scans=sorted(scans), filtered=filtered,
                blocks=plan['Shared Hit Blocks'] + plan['Shared Read Blocks'])


def measure(name, call, repeat, db, *, explain=True):
    """Collect statement counts and explain the slowest SELECT outside the measured loop."""
    from app.bootstrap.database import GaussDB
    durations, counts, statements = [], [], []
    slowest = None
    query, execute = GaussDB.execute_query_sql, GaussDB.execute_sql

    def timed(handle, sql, return_json=False, params=None):
        start = time.perf_counter()
        result = query(handle, sql, return_json=return_json, params=params)
        statements.append((time.perf_counter() - start, sql, params))
        return result

    def write(handle, sql, *args, **kwargs):
        statements.append((0, '', None))
        return execute(handle, sql, *args, **kwargs)

    with patch.object(GaussDB, 'execute_query_sql', timed), patch.object(GaussDB, 'execute_sql', write):
        for i in range(repeat + 1):
            statements.clear()
            start = time.perf_counter()
            call()
            elapsed = (time.perf_counter() - start) * 1000
            if i:
                durations.append(elapsed)
                counts.append(len(statements))
                for item in statements:
                    if (item[1].lstrip(' \r\n\t(').upper().startswith(('SELECT', 'WITH'))
                            and (slowest is None or item[0] > slowest[0])):
                        slowest = item
    case = dict(case=name, median_ms=round(statistics.median(durations), 2),
                max_ms=round(max(durations), 2), statements=max(counts))
    if explain and slowest:
        case['plan'] = plan_info(db, slowest[1], slowest[2])
    print(json.dumps(case), flush=True)
    return case


def cursor_for(stamp, anchor):
    signature = hashlib.sha256(json.dumps({}).encode()).hexdigest()
    return base64.urlsafe_b64encode(json.dumps(dict(binding=signature, time=str(stamp), id=anchor)).encode()).decode()


def run(db, options):
    from flask import Flask
    from app.api.task import views
    from app.bootstrap import execution_matrix as timeline, recent_execution_matrix as recent
    from app.bootstrap import history, matrix_history, resource_peaks
    specs = [dict(pid=f'task-{i}', task_name=f'Task {i}', group_name='benchmark') for i in range(TASKS)]
    n, repeat = options.rows, options.repeat
    seed(db, n, oldest_first=options.oldest_first)
    print(json.dumps(dict(online=n, archive=n//10, tasks=TASKS, repeat=repeat,
                          oldest_first=options.oldest_first)), flush=True)

    def bench(name, call, **kwargs):
        return measure(name, call, repeat, db, **kwargs)

    def compact():
        result = views.Dashboard().get()
        if result['data']['summary']['total'] != TASKS:
            raise RuntimeError('Unexpected dashboard count')

    def surge(at):
        result = resource_peaks.executions_at(at, at - dt.timedelta(seconds=15))
        if not result['items']:
            raise RuntimeError('Expected executions during a populated sample')

    def stats(expected=None):
        result = views._recent_run_stats()
        if len(result['failure_rank']) != 8 or len(result['recent_runs']) != 8:
            raise RuntimeError('Missing recent statistics')
        first = result['failure_rank'][0]
        if expected is not None and (first['id'], first['count']) != expected:
            raise RuntimeError('Pending failures do not reconcile with the hourly summary')
        return first['id'], first['count']

    def markers(merge):
        data = views._load_task_start_markers(6, []) if merge else views._history_task_start_markers(6)
        if not data:
            raise RuntimeError('Missing timeline markers')

    def daily(cold):
        if cold:
            matrix_history.invalidate(NOW.replace(hour=0, minute=0))
        result = timeline.snapshot()
        if result['total_executions'] != n//10:
            raise RuntimeError('Matrix does not cover the full day')

    def latest():
        result = recent.snapshot(25)
        if len(result['tasks']) != TASKS or any(len(task['records']) != 25 for task in result['tasks']):
            raise RuntimeError('Missing latest runs')

    with ExitStack() as stack:
        for module in (views, timeline, recent):
            stack.enter_context(patch.object(module, 'discover_task_specs', new=lambda *args: specs))
            stack.enter_context(patch.object(module, 'business_now', new=lambda: NOW))
        stack.enter_context(patch.object(history, 'business_now', new=lambda: NOW))
        stack.enter_context(patch.object(timeline.scheduler, 'get_job', new=lambda pid: None))
        stack.enter_context(patch.object(views, 'cpu_monitor_current', new=lambda: {}))
        stack.enter_context(Flask(__name__).test_request_context('/?compact=true'))
        bench('compact', compact)
        sample = dict(current=25, current_memory=42, warning='', sample_interval_seconds=5, samples=[
            dict(time=str(NOW - dt.timedelta(seconds=5*i)), cpu=15 + i % 35, memory=42)
            for i in range(720, -1, -1)])
        with (Flask(__name__).test_request_context('/?compact=true&resource_history=true'),
              patch.object(views, 'cpu_monitor_snapshot', new=lambda **kwargs: sample),
              patch.object(resource_peaks, 'business_now', new=lambda: NOW)):
            bench('compact_with_chart', compact)
        spacing = 72000 / (n//10)
        bench('surge_recent', lambda: surge(NOW - dt.timedelta(seconds=spacing)))
        bench('surge_55m', lambda: surge(NOW - dt.timedelta(seconds=round(3300/spacing)*spacing)))
        bench('rank', stats)
        bench('markers', lambda: markers(False))
        bench('marker_merge', lambda: markers(True))
        leader, failures = stats()
        for age in (72, 1):
            stamp = NOW - dt.timedelta(hours=age)
            db.execute_sql("""INSERT INTO wfs_run_history(id,pid,state,start_time,end_time)
                              VALUES ('pending',?,1,?,?)""", params=(leader, stamp, stamp))
            expected = (leader, failures + (1 if age == 1 else 0))
            bench('rank_pending_' + str(age) + 'h', lambda: stats(expected))
            db.execute_sql("DELETE FROM wfs_run_history WHERE id='pending'")

        def probe():
            where = 'end_time>=? AND end_time<? AND pid IN (' + ','.join('?' for _ in specs) + ')'
            params = (NOW.replace(hour=0, minute=0), NOW, *(spec['pid'] for spec in specs))
            result = matrix_history._details(db, where, params, timeline.MAX_MARKS)
            if (result is None) != (n//10 > timeline.MAX_MARKS):
                raise RuntimeError('Unexpected matrix density')

        bench('matrix_probe', probe)
        bench('matrix_cold', lambda: daily(True))
        bench('matrix_warm', lambda: daily(False))
        bench('recent_25', latest)
        where = ['end_time>=?', 'end_time<=?']
        dates = [NOW - dt.timedelta(days=7), NOW]
        tied = NOW - dt.timedelta(days=2)
        anchor = db.execute_query_sql(
            'SELECT id FROM wfs_run_history WHERE end_time=? ORDER BY id LIMIT 1 OFFSET 100', params=(tied,))[0][0]

        def page(scope, cursor='', task=False):
            clauses, values = (where + ['pid=?'], dates + ['task-0']) if task else (where, dates)
            results, more, _ = history.page(clauses, values, 20, scope, cursor, {})
            if len(results) != 20 or not more:
                raise RuntimeError('Incomplete history page')
            if cursor and any(row[7] != tied or row[0] >= anchor for row in results):
                raise RuntimeError('Page crossed the requested cursor')

        bench('first_page', lambda: page('online'))
        bench('task_page', lambda: page('online', task=True))
        cursor = cursor_for(tied, anchor)
        bench('deep_tie', lambda: page('online', cursor))
        bench('deep_all', lambda: page('all', cursor))

        moved = 0
        cutoff = NOW - dt.timedelta(days=91)
        for size in (200, 1000):
            if (repeat+1)*size + moved > n//10:
                continue

            def archive():
                if history.archive_batch(cutoff, size) != size:
                    raise RuntimeError('Unexpected archive batch size')

            bench('archive_' + str(size), archive, explain=False)
            moved += size * (repeat+1)
        online, archived = db.execute_query_sql(
            'SELECT (SELECT COUNT(*) FROM wfs_run_history), (SELECT COUNT(*) FROM wfs_run_history_archive)')[0]
        if (online, archived) != (n-moved, n//10+moved):
            raise RuntimeError('Archive counts do not reconcile')
        # At the archive boundary the fixture has exactly one completion per
        # second. This range must straddle two populated tables in one page.
        boundary = db.execute_query_sql('SELECT MIN(end_time) FROM wfs_run_history')[0][0]
        if moved and n//10 - moved >= 10:
            stamps = [boundary + dt.timedelta(seconds=s) for s in range(9, -11, -1)]

            def mixed():
                records, more, _ = history.page(where, [stamps[-1], stamps[0]], 20, 'all', '', {})
                if more or [row[7] for row in records] != stamps:
                    raise RuntimeError('The page spanning the two tables lost or duplicated rows')

            bench('archive_boundary', mixed)
        differences = db.execute_query_sql("""
            SELECT COUNT(*) FROM (
                SELECT pid,COUNT(*) AS failures FROM wfs_run_history_archive WHERE state<>0 GROUP BY pid
            ) a FULL JOIN wfs_history_rollup h ON h.pid=a.pid
            LEFT JOIN wfs_run_totals t ON t.pid=h.pid
            WHERE a.failures IS DISTINCT FROM h.archived_failures
               OR h.archived_failures IS DISTINCT FROM t.archived_failures
        """)[0][0]
        if differences:
            raise RuntimeError('Archive failure counts do not reconcile')
        print(json.dumps(dict(verified=True, moved=moved, online=online, archived=archived)), flush=True)


def main():
    options = parse_args()
    from scripts.test_database import configure
    folder = tempfile.TemporaryDirectory(prefix='wfs-history-')
    atexit.register(folder.cleanup)
    configure(folder.name)
    from app.bootstrap.database import GaussDB
    with GaussDB() as db:
        run(db, options)


if __name__ == '__main__':
    main()
