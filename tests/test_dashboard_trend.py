"""Business-hour outcome counts across a transactional backfill in PostgreSQL."""
import datetime as dt
import unittest
from unittest.mock import patch

import test_local_integration  # Disposable PostgreSQL schema.
from app.bootstrap import run_summary, snapshot_cache
from app.bootstrap.dashboard_trend import daily_trend, execution_trend
from app.bootstrap.database import GaussDB
from app.bootstrap.execution_state import MISSED, SKIPPED


class DashboardTrendTests(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2030, 1, 1, 0, 35, 42, 123456)
        self.start = dt.datetime(2029, 12, 31, 1)
        self.stop = dt.datetime(2030, 1, 1, 1)
        self.enterContext(patch.object(snapshot_cache, '_entries', {}))
        self.clock = self.enterContext(patch.object(snapshot_cache, 'time'))
        self.clock.monotonic.return_value = 100

    def insert(self, db, key, state, ended, pid='task'):
        db.execute_sql('INSERT INTO wfs_run_history(id,pid,state,start_time,end_time) VALUES(?,?,?,?,?)',
                       params=(key, pid, state, ended - dt.timedelta(hours=2), ended))

    def test_all_empty_buckets_are_in_order_across_midnight(self):
        expected = [dict(hour=str(self.start + dt.timedelta(hours=i)), success=0, failed=0, other=0)
                    for i in range(24)]
        self.assertEqual(execution_trend(self.now), expected)

    def test_daily_views_keep_each_completion_on_its_own_date_across_sunday(self):
        now = dt.datetime(2026, 12, 30, 11)
        days = (25, 28, 29, 30)
        with GaussDB() as db:
            for day in days:
                self.insert(db, f'run-{day}', 0, dt.datetime(2026, 12, day, 5, 10, 44))
        self.assertEqual(run_summary.backfill(limit=2), 2)
        with patch.object(GaussDB, 'execute_query_sql', autospec=True,
                          side_effect=GaussDB.execute_query_sql) as read:
            week = daily_trend(now, 7)
            month = daily_trend(now, 30)
        self.assertEqual(week, month[-7:])
        self.assertEqual([row['success'] for row in week], [0, 1, 0, 0, 1, 1, 1])
        self.assertEqual(sum(row['success'] for row in month), 4)
        self.assertEqual(read.call_count, 2)
        for call in read.call_args_list:
            # PostgreSQL alone would also pass with a DAY truncation that can
            # group these runs on the preceding Sunday in a compatibility mode.
            self.assertNotRegex(call.args[1], r"(?i)date_trunc\s*\(\s*'day'")

    def test_daily_windows_roll_over_midnight_and_cache_separately(self):
        now = dt.datetime(2034, 1, 1, 10)
        with GaussDB() as db:
            self.insert(db, 'daily-outside-week', 1, now - dt.timedelta(days=7))
            self.insert(db, 'daily-first', 0, now - dt.timedelta(days=6, hours=10))
            self.insert(db, 'daily-a', 0, now - dt.timedelta(hours=9))
            self.insert(db, 'daily-b', -9, now)
            self.insert(db, 'daily-c', SKIPPED, now)
        with patch.object(GaussDB, 'execute_query_sql', autospec=True,
                          side_effect=GaussDB.execute_query_sql) as read:
            week = daily_trend(now, 7)
            self.assertEqual(week, daily_trend(now, 7))
            month = daily_trend(now, 30)
            self.assertEqual(read.call_count, 2)
        self.assertEqual(len(month), 30)
        self.assertEqual(week, month[-7:])
        self.assertEqual(week[0]['success'], 1)
        self.assertEqual(week[-1], dict(hour='2034-01-01 00:00:00', success=1, failed=1, other=1))
        self.assertEqual(month[-8]['failed'], 1)
        with self.assertRaises(ValueError):
            daily_trend(now, 365)

    def test_single_windowed_read_includes_pending_and_summarized_outcomes_once(self):
        for source in ('summarized', 'pending'):
            with GaussDB() as db:
                self.insert(db, source + '-before', 1, self.start - dt.timedelta(microseconds=1))
                self.insert(db, source + '-first', 0, self.start)
                self.insert(db, source + '-next', 1, self.stop)
                for index, state in enumerate((0, 7, -9, -15, -1, SKIPPED, MISSED, None)):
                    self.insert(db, f'{source}-{index}', state, self.now, pid=f'task-{index % 2}')
            if source == 'summarized':
                self.assertEqual(run_summary.backfill(), 11)
        with patch.object(GaussDB, 'execute_query_sql', autospec=True,
                          side_effect=GaussDB.execute_query_sql) as query:
            trend = execution_trend(self.now)
        query.assert_called_once()
        self.assertEqual(query.call_args.kwargs['params'], (self.start, self.stop, self.start, self.stop))
        self.assertEqual(trend[0], dict(hour='2029-12-31 01:00:00', success=2, failed=0, other=0))
        self.assertEqual(trend[-1], dict(hour='2030-01-01 00:00:00', success=2, failed=4, other=10))
        self.assertTrue(all(row['success'] + row['failed'] + row['other'] == 0 for row in trend[1:-1]))
        self.assertTrue(all(type(row[key]) is int for row in trend for key in ('success', 'failed', 'other')))
        self.assertEqual(run_summary.backfill(), 11)
        self.clock.monotonic.return_value = 111
        self.assertEqual(execution_trend(self.now), trend)

    def test_in_progress_backfill_and_committed_summary_both_count_one_timeout(self):
        with GaussDB() as writer:
            self.insert(writer, 'timeout', -9, self.now)
            writer.begin_transaction()
            run_summary.summarize_row(writer, 'timeout', 'task', -9, self.now)
            before = execution_trend(self.now)
            self.assertEqual(before[-1]['failed'], 1)
            writer.set_commit()
        self.clock.monotonic.return_value = 111
        self.assertEqual(execution_trend(self.now), before)

    def test_short_cache_is_isolated_from_callers_and_turns_over_at_the_hour(self):
        first = execution_trend(self.now)
        first[-1]['success'] = 999
        with GaussDB() as db:
            self.insert(db, 'latest', 0, self.now)
        self.clock.monotonic.return_value = 109
        with patch.object(GaussDB, 'execute_query_sql', side_effect=AssertionError('unexpected cache miss')):
            self.assertEqual(execution_trend(self.now + dt.timedelta(seconds=9))[-1]['success'], 0)
        self.clock.monotonic.return_value = 111
        self.assertEqual(execution_trend(self.now)[-1]['success'], 1)
        shifted = execution_trend(self.stop)
        self.assertEqual(shifted[-2]['success'], 1)
        self.assertEqual(shifted[-1], dict(hour='2030-01-01 01:00:00', success=0, failed=0, other=0))

    def test_database_failure_propagates_and_is_not_cached(self):
        with patch.object(GaussDB, 'execute_query_sql', side_effect=RuntimeError('offline')), \
                self.assertRaisesRegex(RuntimeError, 'offline'):
            execution_trend(self.now)
        self.assertEqual(len(execution_trend(self.now)), 24)
