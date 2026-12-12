"""Full dashboard reads during incremental hourly history backfill."""
import datetime as dt
import unittest
from unittest.mock import patch

import test_local_integration  # Disposable PostgreSQL schema.
from app.api.task import views
from app.bootstrap import run_summary
from app.bootstrap.database import GaussDB
from app.bootstrap.execution_state import MISSED, SKIPPED
from app.bootstrap.snapshot_cache import invalidate


class DashboardHistoryTests(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2030, 1, 2, 12, 35)
        self.since = dt.datetime(2030, 1, 1, 13)
        self.enterContext(patch.object(views, 'business_now', return_value=self.now))
        self.enterContext(patch.object(views, 'discover_task_specs', return_value=[
            {'pid': 'mixed', 'task_name': 'Mixed task'},
        ]))

    def insert(self, db, identifier, pid, state, ended=None):
        ended = ended or self.now
        db.execute_sql('INSERT INTO wfs_run_history(id,pid,state,start_time,end_time) VALUES(?,?,?,?,?)',
                       params=(identifier, pid, state, ended, ended))

    def test_mixed_summary_and_pending_failures_use_one_windowed_read(self):
        with GaussDB() as db:
            self.insert(db, 'first', 'mixed', 7, self.since)
            self.insert(db, 'timeout', 'mixed', -9)
            self.insert(db, 'unknown', 'mixed', None)
            self.insert(db, 'previous', 'mixed', 3, self.since - dt.timedelta(seconds=1))
        self.assertEqual(run_summary.backfill(), 4)
        with GaussDB() as db:
            self.insert(db, 'older', 'mixed', 1, self.since - dt.timedelta(microseconds=1))
            for index, state in enumerate((1, -9, 0, -15, -1, SKIPPED, MISSED, None)):
                self.insert(db, f'pending-{index}', 'mixed', state)
        expected = [{'id': 'mixed', 'name': 'Mixed task', 'count': 4}]
        with patch.object(GaussDB, 'execute_query_sql', autospec=True,
                          side_effect=GaussDB.execute_query_sql) as query:
            self.assertEqual(views._recent_run_stats()['failure_rank'], expected)
        self.assertEqual(query.call_count, 2)  # One ranking and one latest-runs read.
        ranking = next(call for call in query.call_args_list if 'wfs_run_summary' in call.args[1])
        self.assertIn('wfs_run_history', ranking.args[1])
        self.assertEqual(ranking.kwargs['params'], (self.since, self.since))
        self.assertEqual(run_summary.backfill(), 9)
        self.assertEqual(views._recent_run_stats()['failure_rank'], expected)

    def test_completion_moves_between_sources_only_at_commit(self):
        with GaussDB() as writer:
            self.insert(writer, 'single', 'orphan', -9)
            writer.begin_transaction()
            run_summary.summarize_row(writer, 'single', 'orphan', -9, self.now)
            expected = [{'id': 'orphan', 'name': 'orphan', 'count': 1}]
            self.assertEqual(views._recent_run_stats()['failure_rank'], expected)
            writer.set_commit()
        self.assertEqual(views._recent_run_stats()['failure_rank'], expected)

    def test_ties_across_sources_have_a_stable_top_eight(self):
        pids = [f'task-{i}' for i in range(10)]
        with GaussDB() as db:
            for pid in reversed(pids):
                self.insert(db, pid, pid, 1)
        self.assertEqual(run_summary.backfill(4), 4)
        result = views._recent_run_stats()
        self.assertEqual([row['id'] for row in result['failure_rank']], pids[:8])
        self.assertEqual([row['run_id'] for row in result['recent_runs']], pids[::-1][:8])
        self.assertEqual(run_summary.backfill(), 6)
        self.assertEqual(views._recent_run_stats(), result)

    def test_cached_history_stays_independent_of_live_markers_and_callers(self):
        invalidate()
        self.addCleanup(invalidate)
        stamp = self.now.replace(microsecond=123456)
        with GaussDB() as db:
            self.insert(db, 'run', 'mixed', 1, stamp)
        later = self.now + dt.timedelta(seconds=5)
        live = {'id': 'mixed', 'source': 'memory', 'start_time': stamp.isoformat(), 'end_time': later}
        with patch.object(views, '_history_task_start_markers', wraps=views._history_task_start_markers) as read:
            merged = views._load_task_start_markers(6, [live])
            self.assertEqual(len(merged), 1)
            self.assertEqual(merged[0]['source'], 'history')
            self.assertEqual(merged[0]['end_time'], str(later))
            merged[0]['state'] = 0
            history = views._load_task_start_markers(6, [])
            self.assertEqual(history[0]['state'], 1)
            self.assertEqual(history[0]['end_time'], str(self.now))
            history[0]['name'] = 'mutated'
            self.assertEqual(views._load_task_start_markers(6, [])[0]['name'], 'mixed')
            read.assert_called_once_with(6)
        self.assertEqual(live['start_time'], stamp.isoformat())
        self.assertEqual(live['end_time'], later)

    def test_marker_times_stay_local_and_require_seconds(self):
        self.assertEqual(views._parse_datetime_value('2030-01-02T12:35:00.100'), self.now)
        for text in ('2030-01-02', '2030-01-02 12+08:00', '2030-01-02 12:35+08'):
            with self.subTest(text=text):
                self.assertIsNone(views._parse_datetime_value(text))
