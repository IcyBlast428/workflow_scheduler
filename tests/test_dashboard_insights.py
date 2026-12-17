"""Compact dashboard contract with an isolated catalog and real test history."""
import datetime as dt
import unittest
from unittest.mock import patch

from flask import Flask
import test_local_integration  # Disposable PostgreSQL schema.
from app.api.task import views
from app.bootstrap import snapshot_cache
from app.bootstrap.database import GaussDB
from app.bootstrap.execution_state import SKIPPED


class DashboardInsightsTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.now = dt.datetime(2030, 1, 2, 9)
        self.specs = []
        self.snapshot = dict(catalog_revision='rev', resource_usage={'current': 12}, tasks=[])
        self.enterContext(patch.object(snapshot_cache, '_entries', {}))
        self.enterContext(patch.object(views, 'business_now', return_value=self.now))
        self.runtime = self.enterContext(patch.object(views, '_shared_runtime', return_value=self.snapshot))
        self.catalog = self.enterContext(patch.object(views, 'discover_task_specs', return_value=self.specs))
        self.enterContext(patch.object(views, '_local_runtime_index', side_effect=AssertionError('local lookup')))

    def task(self, pid, when=None, state='true', **runtime):
        self.specs.append(dict(pid=pid, task_name='Task ' + pid))
        item = dict(id=pid, state=state, **runtime)
        if when is not None:
            item['next_run_time'] = when
        self.snapshot['tasks'].append(item)

    def dashboard(self, *, insights=True):
        with self.app.test_request_context('/?compact=true' + ('&insights=true' if insights else '')):
            result = views.Dashboard().get()
        self.assertEqual(result['code'], 20000)
        return result['data']

    def test_old_compact_client_skips_all_preview_reads(self):
        self.task('active', '2030-01-02 09:30:00')
        with patch.object(GaussDB, 'execute_query_sql', autospec=True, side_effect=GaussDB.execute_query_sql) as read:
            data = self.dashboard(insights=False)
        self.assertEqual(set(data), {'summary', 'cpu_timeline'})
        read.assert_called_once()
        self.assertIn('wfs_job_stats', read.call_args.args[1])

    def test_overview_distinguishes_tasks_instances_and_queued_requests(self):
        self.task('overview-instance', running_instances=3)
        with self.app.test_request_context('/?compact=true&insights=true&overview=true'):
            data = views.Dashboard().get()['data']
        self.assertEqual(data['summary']['pending'], 1)
        activity = data['insights']['activity']
        self.assertEqual(activity['active'], 3)
        self.assertGreater(activity['maximum'], 0)
        self.assertGreaterEqual(activity['waiting'], 0)
        with patch('app.bootstrap.dashboard_insights.dispatch_counts', return_value=None), \
                self.app.test_request_context('/?compact=true&insights=true&overview=true'):
            partial = views.Dashboard().get()['data']
        self.assertEqual(partial['insights']['activity'], {'active': 3})

    def test_daily_request_does_not_read_the_scheduler(self):
        with self.app.test_request_context('/?trend_days=7'):
            self.assertEqual(len(views.Dashboard().get()['data']['trend']), 7)
        with self.app.test_request_context('/?trend_days=8'):
            self.assertEqual(views.Dashboard().get()[1], 400)
        self.runtime.assert_not_called()

    def test_counters_and_next_four_use_one_snapshot_and_business_time(self):
        self.task('late', '2030-01-02 10:00:00')
        self.task('c', '2030-01-02 09:03:00')
        self.task('b', '2030-01-02T09:02:00+08:00')
        self.task('a', '2030-01-02 09:02:00', pending=True)
        self.task('utc', '2030-01-02T01:01:00Z')
        self.task('invalid', '2030-01-02 09:00:01', running_instances=3)
        self.specs[-1]['main_file_error'] = 'missing entry'
        self.task('paused', '2030-01-02 09:00:02', 'pause')
        self.task('past', '2030-01-02T00:59:59Z')
        self.task('now', str(self.now))
        self.task('missing')
        self.task('malformed', 'unknown')
        self.specs.append({'pid': 'absent'})
        self.snapshot['tasks'].append(dict(id='deleted', state='true', next_run_time='2030-01-02 09:00:03'))
        data = self.dashboard()
        self.runtime.assert_called_once()
        self.catalog.assert_called_once_with(views.TASK_DIR, revision='rev')
        self.assertEqual(data['summary'], dict(total=12, running=9, pending=2, paused=1,
                                               invalid=1, stopped=1, failed_jobs=0))
        self.assertEqual(data['insights']['as_of'], str(self.now))
        self.assertEqual(data['insights']['upcoming'], [
            dict(pid=pid, name='Task ' + pid, next_run_time=f'2030-01-02 09:0{minute}:00')
            for pid, minute in [('utc', 1), ('a', 2), ('b', 2), ('c', 3)]])

    def test_recent_and_failure_links_keep_exact_times_without_log_bodies(self):
        for pid in ('failed', 'timeout', 'skipped'):
            self.task(pid)
        end = self.now - dt.timedelta(microseconds=1)
        earlier = end - dt.timedelta(seconds=1)
        with GaussDB() as db:
            db.cursor.executemany('INSERT INTO wfs_job_stats(pid,task_name,last_status) VALUES(?,?,?)',
                                  [(pid, pid, state) for pid, state in
                                   [('failed', 1), ('timeout', -9), ('skipped', SKIPPED), ('deleted', 7)]])
            for archive, key, pid, state, stamp in [
                    (True, 'z', 'timeout', -9, end), (False, 'a', 'failed', 1, earlier),
                    (True, 'a', 'failed', 1, earlier), (False, 'b', 'skipped', SKIPPED, earlier),
                    (True, 'archive', 'old', 0, earlier - dt.timedelta(seconds=1)),
                    (False, 'oldest', 'old', 0, earlier - dt.timedelta(seconds=2))]:
                table = 'wfs_run_history_archive' if archive else 'wfs_run_history'
                db.execute_sql(f'INSERT INTO {table}(id,pid,state,start_time,end_time,tasklog) VALUES(?,?,?,?,?,?)',
                               params=(key, pid, state, stamp, stamp, 'private log body'))
        with patch.object(GaussDB, 'execute_query_sql', autospec=True, side_effect=GaussDB.execute_query_sql) as read:
            data = self.dashboard()
        self.assertFalse(any('tasklog' in call.args[1].lower() for call in read.call_args_list))
        self.assertNotIn('private log body', str(data))
        self.assertEqual(data['summary']['failed_jobs'], 2)
        insights = data['insights']
        self.assertEqual(insights['failures'], [
            dict(pid='timeout', name='Task timeout', last_status=-9, run_id='z', end_time=str(end)),
            dict(pid='failed', name='Task failed', last_status=1, run_id='a', end_time=str(earlier))])
        self.assertEqual([row['run_id'] for row in insights['recent']], ['z', 'b', 'a', 'archive'])
        self.assertEqual(insights['recent'][0], dict(run_id='z', pid='timeout', name='timeout',
                                                    last_status=-9, end_time=str(end)))

    def unavailable(self, table):
        query = GaussDB.execute_query_sql

        def read(db, sql, *args, **kwargs):
            if table in sql:
                raise RuntimeError('optional source unavailable')
            return query(db, sql, *args, **kwargs)

        with patch.object(GaussDB, 'execute_query_sql', read), self.assertLogs(level='WARNING'):
            return self.dashboard()

    def test_unavailable_history_keeps_counters_and_failure_task_without_a_run_link(self):
        self.task('failed', '2030-01-02 09:30:00')
        with GaussDB() as db:
            db.execute_sql("INSERT INTO wfs_job_stats(pid,task_name,last_status) VALUES('failed','Task failed',1)")
        data = self.unavailable('wfs_run_history')
        self.assertEqual(data['summary']['failed_jobs'], 1)
        insights = data['insights']
        self.assertEqual(insights['upcoming'][0]['pid'], 'failed')
        self.assertEqual(insights['failures'], [dict(pid='failed', name='Task failed', last_status=1,
                                                    run_id='', end_time='')])
        self.assertIsNone(insights['recent'])
        self.assertIsNone(insights['trend'])

    def test_unavailable_stats_are_null_without_hiding_healthy_history(self):
        self.task('active')
        data = self.unavailable('wfs_job_stats')
        self.assertIsNone(data['summary']['failed_jobs'])
        self.assertEqual(data['summary']['running'], 1)
        self.assertIsNone(data['insights']['failures'])
        self.assertEqual(data['insights']['recent'], [])
        self.assertEqual(len(data['insights']['trend']), 24)

    def test_trend_failure_does_not_hide_recent_or_cache_the_error(self):
        partial = self.unavailable('wfs_run_summary')['insights']
        self.assertIsNone(partial['trend'])
        self.assertEqual(partial['recent'], [])
        self.assertEqual(partial['failures'], [])
        self.assertEqual(len(self.dashboard()['insights']['trend']), 24)
