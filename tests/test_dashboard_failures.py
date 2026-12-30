"""A task's most recently committed status need not be its latest completion."""
import datetime as dt
import unittest
from unittest.mock import patch, PropertyMock

import test_local_integration  # Use the disposable platform schema.
from app.bootstrap import dashboard_failures as previews, operations
from app.bootstrap.database import GaussDB
from app.bootstrap.timebase import business_now


def task(pid, status=1):
    return dict(pid=pid, name='Task ' + pid, last_status=status)


class DashboardFailuresTests(unittest.TestCase):
    def setUp(self):
        self.now = business_now().replace(microsecond=123456)

    def insert(self, db, pid, run_id, state, seconds=0, *, archive=False):
        table = 'wfs_run_history_archive' if archive else 'wfs_run_history'
        ended = self.now + dt.timedelta(seconds=seconds)
        db.execute_sql(f'INSERT INTO {table}(pid,id,state,start_time,end_time,tasklog) VALUES(?,?,?,?,?,?)',
                       params=(pid, run_id, state, ended, ended, 'private log body'))

    def complete(self, pid, state, seconds, source='manual'):
        run = operations.create_run(pid, pid, source=source, return_record=True)
        ended = self.now + dt.timedelta(seconds=seconds)
        finished = operations.update_run(run['run_id'], active_record=run, state=state,
                                         status='failed' if state else 'success',
                                         start_time=str(ended), end_time=str(ended))
        operations.save_history(finished)
        return run['run_id']

    def test_trial_is_excluded_and_late_failure_cannot_link_over_a_success(self):
        with GaussDB() as db:
            for pid in ('trial-later', 'late-recovery'):
                db.execute_sql('INSERT INTO wfs_job_stats(pid,task_name) VALUES(?,?)', params=(pid, pid))
        first = self.complete('trial-later', 1, 0)
        self.complete('trial-later', 7, 1, source='trial')
        self.complete('late-recovery', 0, 1)
        self.complete('late-recovery', 1, 0)
        with GaussDB() as db:
            stats = dict(db.execute_query_sql('SELECT pid,last_status FROM wfs_job_stats'))
        self.assertEqual(stats, {'trial-later': 1, 'late-recovery': 0})
        rows = previews.failure_previews([task(pid, code) for pid, code in stats.items()])
        self.assertEqual(rows, [
            dict(task('trial-later'), run_id=first, end_time=str(self.now)),
        ])
        self.assertEqual(previews.failure_previews([task('late-recovery')]),
                         [dict(task('late-recovery'), run_id='', end_time='')])

    def test_latest_online_and_archive_rows_must_agree_before_linking(self):
        with GaussDB() as db:
            self.insert(db, 'match', 'old', 0)
            self.insert(db, 'match', 'timeout', -9, 2, archive=True)
            self.insert(db, 'overlap', 'same', 1)
            self.insert(db, 'overlap', 'same', 1, archive=True)
            self.insert(db, 'different', 'old-match', 1, archive=True)
            self.insert(db, 'different', 'new-code', 7, 1)
            self.insert(db, 'conflict', 'conflicted', 1)
            self.insert(db, 'conflict', 'conflicted', 0, archive=True)
        tasks = [task('different'), task('conflict'), task('overlap'), task('match', -9)]
        for dialect in ('PostgreSQL', 'GaussDB/DWS'):
            with (self.subTest(dialect=dialect),
                  patch.object(GaussDB, 'dialect', new_callable=PropertyMock, return_value=dialect)):
                rows = previews.failure_previews(tasks)
                self.assertEqual(rows, [
                    dict(tasks[3], run_id='timeout', end_time=str(self.now + dt.timedelta(seconds=2))),
                    dict(tasks[2], run_id='same', end_time=str(self.now)),
                    dict(tasks[0], run_id='', end_time=''),
                    dict(tasks[1], run_id='', end_time=''),
                ])
        self.assertTrue(all('run_id' not in item for item in tasks))

    def test_missing_tied_and_superseded_failures_only_offer_task_targets(self):
        with GaussDB() as db:
            self.insert(db, 'tied', 'first', 1)
            self.insert(db, 'tied', 'second', 1)
            self.insert(db, 'cancelled', 'old-failure', 1)
            self.insert(db, 'cancelled', 'cancel', -15, 1, archive=True)
        tasks = [task('missing'), task('tied'), task('cancelled')]
        self.assertEqual(previews.failure_previews(tasks),
                         [dict(item, run_id='', end_time='') for item in tasks])

    def test_large_lists_use_bounded_seeks_and_prioritize_recent_failures(self):
        tasks = [task(f'pid-{n}') for n in range(1100)]
        with GaussDB() as db:
            for n in range(10):
                self.insert(db, f'pid-{1090+n}', f'run-{n}', 1, n, archive=n % 2 == 0)
        query = GaussDB.execute_query_sql
        calls = []

        def trace(db, sql, *args, **kwargs):
            self.assertNotRegex(sql.lower(), r'tasklog|payload')
            rows = query(db, sql, *args, **kwargs)
            calls.append((len(rows), len(kwargs.get('params', ()))))
            return rows

        for dialect in ('PostgreSQL', 'GaussDB/DWS'):
            calls.clear()
            with (self.subTest(dialect=dialect),
                  patch.object(GaussDB, 'dialect', new_callable=PropertyMock, return_value=dialect),
                  patch.object(GaussDB, 'execute_query_sql', trace)):
                rows = previews.failure_previews(tasks)
                self.assertEqual([row['run_id'] for row in rows], ['run-9', 'run-8', 'run-7', 'run-6'])
                self.assertEqual(len(calls), 2)
                self.assertLessEqual(calls[0][0], 64)
                self.assertLessEqual(calls[1][1], 64)

    def test_unavailable_history_falls_back_and_no_failures_require_no_query(self):
        tasks = [task(f'pid-{n}') for n in range(6)]
        with patch.object(previews, 'GaussDB', side_effect=OSError('unavailable')) as connection:
            self.assertEqual(previews.failure_previews([]), [])
            self.assertEqual(previews.failure_previews([task('success', 0), task('stopped', -15)]), [])
            connection.assert_not_called()
            self.assertEqual(previews.failure_previews(tasks),
                             [dict(item, run_id='', end_time='') for item in tasks[:4]])
