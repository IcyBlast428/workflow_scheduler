"""Bounded archival and idle maintenance using the disposable test schema."""
import datetime as dt
import unittest
from unittest.mock import patch

import test_local_integration as shared
from app.bootstrap import history, receipt_retention, run_summary
from app.bootstrap.auxiliary_store import Store, gauss_store
from app.bootstrap.database import GaussDB
from app.bootstrap.timebase import business_now


class StorageMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.stamp = business_now() - dt.timedelta(days=120)
        self.cutoff = business_now() - dt.timedelta(days=90)

    def insert(self, logs, summarized=1):
        with GaussDB() as db:
            db.cursor.executemany(
                'INSERT INTO wfs_run_history(id,pid,state,tasklog,start_time,end_time,summary_version) '
                'VALUES(?,?,?,?,?,?,?)',
                [(key, 'history', 0, log, self.stamp, self.stamp, summarized) for key, log in logs.items()])

    def test_all_pages_use_one_snapshot_while_archive_moves_rows(self):
        self.insert({'a': '1', 'b': '2', 'c': '3'})
        self.assertEqual(history.archive_batch(self.cutoff, 1), 1)
        query = GaussDB.execute_query_sql
        reads = []

        def move_after_first_read(db, sql, *args, **kwargs):
            rows = query(db, sql, *args, **kwargs)
            if 'ORDER BY end_time DESC,id DESC' in sql:
                reads.append(len(rows))
                if len(reads) == 1:
                    self.assertEqual(history.archive_batch(self.cutoff), 2)
            return rows

        with patch.object(GaussDB, 'execute_query_sql', move_after_first_read):
            rows, more, cursor = history.page(['pid=?'], ['history'], 2, 'all', '', {})
            self.assertTrue(more)
            rest, more, _ = history.page(['pid=?'], ['history'], 2, 'all', cursor, {})
            self.assertFalse(more)
        self.assertEqual([row[0] for row in rows + rest], ['c', 'b', 'a'])
        self.assertEqual(reads, [3, 1])

    def test_archive_bounds_legacy_text_per_read_and_preserves_every_character(self):
        logs = {f'id-{i:03}': '旧日志' for i in range(history._VERIFY_ROWS + 1)}
        logs.update({'large': '字🙂' * history._VERIFY_CHARS + '尾部  ', 'empty': '', 'missing': None})
        self.insert(logs)
        query = GaussDB.execute_query_sql
        parts = []

        def check_reads(db, sql, *args, **kwargs):
            rows = query(db, sql, *args, **kwargs)
            if 'substr(' in sql:
                parts.append(len(rows))
                self.assertLessEqual(len(rows), history._VERIFY_ROWS)
            for row in rows:
                for value in row:
                    if isinstance(value, str):
                        self.assertLessEqual(len(value), history._VERIFY_CHARS)
            return rows

        with patch.object(GaussDB, 'execute_query_sql', check_reads):
            self.assertEqual(history.archive_batch(self.cutoff), len(logs))
        self.assertEqual(sum(parts), history._VERIFY_ROWS + 1 + 3)
        with GaussDB() as db:
            self.assertEqual(dict(db.execute_query_sql('SELECT id,tasklog FROM wfs_run_history_archive')), logs)

    def test_same_length_mismatch_in_last_slice_rolls_back_the_batch(self):
        prefix = '中' * history._VERIFY_CHARS
        self.insert({'a': 'keep', 'b': prefix + 'x'})
        with GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_run_history_archive(id,pid,state,tasklog,start_time,end_time) '
                           "SELECT id,pid,state,?,start_time,end_time FROM wfs_run_history WHERE id='b'",
                           params=(prefix + 'y',))
        with self.assertRaisesRegex(RuntimeError, 'verification'):
            history.archive_batch(self.cutoff)
        with GaussDB() as db:
            self.assertEqual(db.execute_query_sql('SELECT id FROM wfs_run_history ORDER BY id'), [('a',), ('b',)])
            self.assertEqual(db.execute_query_sql('SELECT id FROM wfs_run_history_archive'), [('b',)])

    def test_dws_idle_poll_skips_exclusive_locks_but_pending_work_still_runs(self):
        with patch.object(GaussDB, 'dialect', 'GaussDB/DWS'):
            with patch.object(GaussDB, 'execute_sql', side_effect=AssertionError('unexpected lock')):
                self.assertEqual(run_summary.backfill(), 0)
            self.insert({'a': 'pending'}, summarized=0)
            self.assertEqual(run_summary.backfill(), 1)
            self.assertEqual(run_summary.backfill(), 0)
            self.assertEqual(history.archive_batch(self.cutoff), 1)
            with GaussDB() as db:
                self.assertEqual(db.execute_query_sql('SELECT executions FROM wfs_run_summary'), [(1,)])

    def test_receipt_retirement_rechecks_after_probe_and_skips_idle_lock(self):
        with gauss_store('admission') as db:
            db.execute('INSERT INTO receipts VALUES(?,?,?,?,?,?,?)',
                       ('actor', 'key', 'task', 'accepted', 'run', None, str(self.stamp)))
        acquire = Store._lock

        def add_protected_work(db):
            with GaussDB() as other:
                other.execute_sql('INSERT INTO wfs_state_admission_work_requests VALUES(?,?,?,?,?,?,?,?,?,?)',
                                  params=('key', 'task', 'manual', 'unknown', '{}', 'a', 'b', None, None, 'c'))
            return acquire(db)

        with patch.object(Store, '_lock', add_protected_work):
            self.assertEqual(receipt_retention.run(10), 0)
        with patch.object(Store, '_lock', side_effect=AssertionError('unexpected admission lock')):
            self.assertEqual(receipt_retention.run(10), 0)
        with gauss_store('admission') as db:
            self.assertEqual(db.execute('SELECT key FROM receipts').fetchall(), [('key',)])
            self.assertFalse(receipt_retention.retired(db, 'actor', 'key'))
