"""History recovery must not move the current failure streak backwards."""
import datetime as dt
import itertools
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import test_local_integration  # disposable platform schema
from app.bootstrap import failure_guard, notifications, operations
from app.bootstrap.database import GaussDB
from app.bootstrap.timebase import business_now


class CompletionOrderTests(unittest.TestCase):
    def records(self, pid, states, *, tied=False):
        with GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_job_stats(pid,task_name,failed_times,email_receiver) VALUES(?,?,0,?)',
                           params=(pid, pid, 'ops@example.invalid'))
        now = business_now().replace(microsecond=0)
        ids = sorted(operations.create_run(pid, pid) for _ in states)
        records = []
        for index, (key, state) in enumerate(zip(ids, states)):
            ended = now if tied else now - dt.timedelta(seconds=len(states)-index)
            records.append(operations.update_run(key, state=state, status='success' if not state else 'failed',
                                                start_time=str(ended), end_time=str(ended)))
        return records

    def check(self, pid, status, failures, count):
        with GaussDB() as db:
            self.assertEqual(db.execute_query_sql('SELECT last_status,failed_times FROM wfs_job_stats WHERE pid=?',
                                                  params=(pid,)), [(status, failures)])
            self.assertEqual(db.execute_query_sql('SELECT COUNT(*) FROM wfs_run_history WHERE pid=?',
                                                  params=(pid,)), [(count,)])
            self.assertEqual(db.execute_query_sql('SELECT failures FROM wfs_alert_incidents WHERE pid=?',
                                                  params=(pid,)), [(failures,)] if failures else [])

    @patch.object(notifications, 'get_runtime_env', return_value='production')
    def test_all_write_orders_repeated_and_simultaneous_completions(self, _):
        for i, order in enumerate(itertools.permutations(range(3))):
            with self.subTest(order=order):
                pid = 'order-' + str(i)
                records = self.records(pid, (1, 7, 0), tied=i % 2 == 1)
                for n in (*order, *order):
                    operations.save_history(records[n])
                self.check(pid, 0, 0, 3)
                policy = dict(failure_pause=True, failure_limit=2, cooldown_minutes=15)
                self.assertEqual(failure_guard.automatic_limit(pid, policy, 3), 3)
                if order[0] == 2:
                    with GaussDB() as db:
                        self.assertFalse(db.execute_query_sql('SELECT id FROM wfs_notifications WHERE pid=?', params=(pid,)))

    @patch.object(notifications, 'get_runtime_env', return_value='production')
    def test_late_success_splits_failures_and_neutral_status_does_not_reset(self, _):
        pid = 'late-success'
        records = self.records(pid, (3, 0, 7, 1, -10001))
        for index in (0, 3, 4, 1, 2):
            operations.save_history(records[index])
        self.check(pid, -10001, 2, 5)
        with GaussDB() as db:
            self.assertFalse(db.execute_query_sql("SELECT id FROM wfs_notifications WHERE kind='recovery'"))

    @patch.object(notifications, 'get_runtime_env', return_value='production')
    def test_parallel_writes_preserve_newest_streak(self, _):
        records = self.records('parallel', (1, 0, 7, 1, -9))
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(operations.save_history, reversed(records)))
        self.check('parallel', -9, 3, 5)

    @patch.object(notifications, 'get_runtime_env', return_value='production')
    def test_archived_success_and_duplicate_do_not_reopen_incident(self, _):
        pid = 'archived'
        failure, success = self.records(pid, (1, 0))
        operations.save_history(success)
        with GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_run_history_archive(id,pid,state,start_time,end_time) '
                           'SELECT id,pid,state,start_time,end_time FROM wfs_run_history WHERE pid=?', params=(pid,))
            db.execute_sql('DELETE FROM wfs_run_history WHERE pid=?', params=(pid,))
        operations.save_history(success)
        operations.save_history(failure)
        self.check(pid, 0, 0, 1)
