"""Indexed history continuation and exact batched transfers in a throwaway schema."""
from collections import Counter
import datetime as dt
import unittest
from unittest.mock import patch

import test_local_integration as shared
from app.bootstrap import history
from app.bootstrap.database import GaussDB
from app.bootstrap.timebase import business_now


class HistoryQueryScaleTests(unittest.TestCase):
    def setUp(self):
        self.ended = business_now() - dt.timedelta(days=120)
        self.cutoff = business_now() - dt.timedelta(days=90)

    def insert(self, rows):
        with GaussDB() as db:
            db.cursor.executemany(
                'INSERT INTO wfs_run_history(id,pid,summary_version,state,tasklog,start_time,end_time) '
                'VALUES(?,?,?,?,?,?,?)',
                [(key, pid, summarized, state, '日志-' + key, stamp, stamp)
                 for key, pid, summarized, state, stamp in rows])

    def test_cursor_seeks_both_keys_across_equal_times_and_older_rows(self):
        previous = self.ended - dt.timedelta(microseconds=1)
        self.insert([('z', 'test', 1, 0, previous), ('x', 'other', 1, 0, self.ended)] +
                    [(str(i).zfill(3), 'test', 1, 0, self.ended) for i in range(40)])
        self.assertEqual(history.archive_batch(self.cutoff, 20), 20)
        filters = ['pid=?', 'end_time>=?', 'end_time<=?']
        values = ['test', previous, self.ended]
        sql_reads = []
        query = GaussDB.execute_query_sql

        def read(db, sql, *args, **kwargs):
            sql_reads.append(''.join(sql.lower().split()))
            return query(db, sql, *args, **kwargs)

        with patch.object(GaussDB, 'execute_query_sql', read):
            page, more, cursor = history.page(filters, values, 23, 'all', '', values)
            self.assertTrue(more)
            rest, more, _ = history.page(filters, values, 23, 'all', cursor, values)
        self.assertFalse(more)
        self.assertEqual([row[0] for row in page + rest], [f'{i:03}' for i in reversed(range(40))] + ['z'])
        self.assertEqual(len(sql_reads), 2)
        self.assertEqual(sql_reads[0].count('limit?'), 3)
        self.assertEqual(sql_reads[1].count('end_time=?andid<?'), 2)
        self.assertEqual(sql_reads[1].count('end_time<?'), 2)
        self.assertEqual(sql_reads[1].count('limit?'), 5)
        with patch.object(GaussDB, 'dialect', 'GaussDB/DWS'):
            self.assertEqual(history.page(filters, values, 23, 'all', cursor, values)[0], rest)

    def test_range_limits_keep_page_size_and_cursor_order_in_each_table(self):
        previous = self.ended - dt.timedelta(days=1)
        ids = ["a'0", "a'1", "a'2", "a'3", "a'4"]
        self.insert([(key, 'test', 1, 0, stamp) for stamp in (previous, self.ended) for key in ids])
        for scope in ('online', 'archive'):
            if scope == 'archive':
                self.assertEqual(history.archive_batch(self.cutoff), 10)
            seen, cursor = [], ''
            for index in range(4):
                rows, more, cursor = history.page([], [], 3, scope, cursor, scope)
                self.assertEqual(len(rows), 3 if index < 3 else 1)
                self.assertEqual(more, index < 3)
                seen.extend((row[7], row[0]) for row in rows)
            self.assertEqual(seen, [(stamp, key) for stamp in (self.ended, previous) for key in reversed(ids)])

    def test_archival_never_crosses_key_pairs_or_includes_unsummarized_rows(self):
        later = self.ended + dt.timedelta(seconds=1)
        for dialect in ('PostgreSQL', 'GaussDB/DWS'):
            with self.subTest(dialect=dialect), patch.object(GaussDB, 'dialect', dialect):
                a, b = dialect + '-a', dialect + '-b'
                self.insert([(a, dialect, 1, 0, self.ended), (a, dialect, 0, 0, later),
                             (b, dialect, 0, 0, self.ended), (b, dialect, 1, 0, later)])
                self.assertEqual(history.archive_batch(self.cutoff), 2)
                with GaussDB() as db:
                    def pairs(table):
                        return db.execute_query_sql(
                            f'SELECT id,end_time FROM {table} WHERE pid=? ORDER BY id', params=(dialect,))
                    self.assertEqual(pairs('wfs_run_history'), [(a, later), (b, self.ended)])
                    self.assertEqual(pairs('wfs_run_history_archive'), [(a, self.ended), (b, later)])

    def test_many_failing_tasks_move_in_bounded_statements_with_exact_counters(self):
        pids = [f'task-{i % 120:03}' for i in range(200)]
        counts = Counter(pids)
        self.insert([(f'run-{i}', pid, 1, -9, self.ended) for i, pid in enumerate(pids)])
        with GaussDB() as db:
            db.cursor.executemany('INSERT INTO wfs_run_totals(pid,failures) VALUES(?,?)', list(counts.items()))
            db.execute_sql("INSERT INTO wfs_history_rollup(pid,archived_failures) VALUES('task-000',5)")
            db.execute_sql("UPDATE wfs_run_totals SET archived_failures=5,failures=failures+5 WHERE pid='task-000'")
        calls = []

        def record(method):
            def wrapped(db, sql, *args, **kwargs):
                calls.append(sql)
                return method(db, sql, *args, **kwargs)
            return wrapped

        with patch.object(GaussDB, 'execute_sql', record(GaussDB.execute_sql)), \
                patch.object(GaussDB, 'execute_query_sql', record(GaussDB.execute_query_sql)):
            self.assertEqual(history.archive_batch(self.cutoff, 200), 200)
        self.assertLessEqual(len(calls), 12, 'avoid two database calls per failing task')
        self.assertLess(max(sql.count(' OR ') for sql in calls), 10, 'avoid expanding every key into an OR')
        counts['task-000'] += 5
        with GaussDB() as db:
            rollup = db.execute_query_sql('SELECT pid,archived_failures FROM wfs_history_rollup')
            totals = db.execute_query_sql('SELECT pid,failures,archived_failures FROM wfs_run_totals')
        self.assertEqual(dict(rollup), counts)
        self.assertEqual({pid: (total, archived) for pid, total, archived in totals},
                         {pid: (n, n) for pid, n in counts.items()})

    def test_error_after_source_delete_rolls_back_both_counters_and_copy(self):
        write = GaussDB.execute_sql

        def interrupted(db, sql, *args, **kwargs):
            write(db, sql, *args, **kwargs)
            if sql.startswith('DELETE FROM wfs_run_history '):
                raise OSError('commit interrupted')

        for dialect in ('PostgreSQL', 'GaussDB/DWS'):
            with self.subTest(dialect=dialect), patch.object(GaussDB, 'dialect', dialect):
                self.insert([(dialect, dialect, 1, 1, self.ended)])
                with GaussDB() as db:
                    db.execute_sql('INSERT INTO wfs_run_totals(pid,failures) VALUES(?,1)', params=(dialect,))
                with patch.object(GaussDB, 'execute_sql', interrupted), self.assertRaisesRegex(OSError, 'interrupted'):
                    history.archive_batch(self.cutoff)
                with GaussDB() as db:
                    for table, count in [('wfs_run_history', 1), ('wfs_run_history_archive', 0), ('wfs_history_rollup', 0)]:
                        self.assertEqual(db.execute_query_sql(
                            f'SELECT COUNT(*) FROM {table} WHERE pid=?', params=(dialect,)), [(count,)])
                    self.assertEqual(db.execute_query_sql(
                        'SELECT failures,archived_failures FROM wfs_run_totals WHERE pid=?', params=(dialect,)), [(1, 0)])
                self.assertEqual(history.archive_batch(self.cutoff), 1)
