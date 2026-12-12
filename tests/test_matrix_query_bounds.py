"""Matrix reads stay bounded without losing tied completions or archive copies."""
import datetime as dt
import unittest
from unittest.mock import patch, PropertyMock
import uuid

import test_local_integration  # Configure a new PostgreSQL schema before app imports.
from app.bootstrap import execution_matrix as timeline, matrix_history, recent_execution_matrix as recent, snapshot_cache
from app.bootstrap.database import GaussDB


class MatrixQueryBoundsTests(unittest.TestCase):
    def setUp(self):
        self.pid = 'matrix-' + uuid.uuid4().hex
        self.start = dt.datetime(2026, 1, 1)
        self.end = self.start + dt.timedelta(days=1)
        self.queries = []
        query = GaussDB.execute_query_sql

        def trace(db, sql, *args, **kwargs):
            rows = query(db, sql, *args, **kwargs)
            if 'wfs_run_history' in sql:
                self.queries.append((sql, len(rows)))
            return rows

        self.enterContext(patch.object(GaussDB, 'execute_query_sql', trace))
        self.enterContext(patch.object(matrix_history, '_closed', matrix_history.OrderedDict()))

    def test_dense_day_transfers_only_groups_and_a_bounded_probe(self):
        edge = self.start + dt.timedelta(minutes=75)
        with GaussDB() as db:
            db.execute_sql("""INSERT INTO wfs_run_history(id,pid,state,start_time,end_time)
                SELECT md5(g::text), ?, 0, ?, ? FROM generate_series(1,100) g""",
                params=(self.pid, self.start, edge - dt.timedelta(microseconds=1)))
            for i, state in enumerate([None, 1, -9, -15, -1, -10001, -10002]):
                db.execute_sql("""INSERT INTO wfs_run_history(id,pid,state,start_time,end_time)
                    VALUES(?,?,?,?,?)""", params=(str(i), self.pid, state, self.start, edge))
            for dialect in ('PostgreSQL', 'GaussDB/DWS'):
                self.queries.clear()
                with (self.subTest(dialect=dialect),
                      patch.object(GaussDB, 'dialect', new_callable=PropertyMock, return_value=dialect)):
                    matrix_history.invalidate(self.start)
                    bucket, rows = matrix_history.read(db, [self.pid], self.start, self.end, 20)
                    self.assertEqual(bucket, 75)
                    self.assertEqual([tuple(row[1:5]) for row in rows], [(0, 100, 100, 0), (1, 7, 0, 2)])
                    self.assertEqual(tuple(rows[1][5:]), (1, edge, 1, 1, 1, 1))
                    self.assertLessEqual(sum(size for _, size in self.queries), len(rows) + 1)

    def test_exact_limit_stays_raw_and_tied_times_have_stable_order(self):
        with GaussDB() as db:
            db.execute_sql("""INSERT INTO wfs_run_history(id,pid,state,start_time,end_time)
                SELECT g::text, ?, 0, ?, ? FROM generate_series(1,5) g""",
                params=(self.pid, self.start, self.start))
            bucket, rows = matrix_history.read(db, [self.pid], self.start, self.end, 5)
            self.assertEqual(bucket, 0)
            self.assertEqual([row[0] for row in rows], ['5', '4', '3', '2', '1'])

    def test_midnight_refreshes_yesterday_and_preserves_full_run_keys(self):
        day = self.start.date().isoformat()
        with GaussDB() as db:
            for micros in (1, 2):
                db.execute_sql("""INSERT INTO wfs_run_history(id,pid,state,start_time,end_time)
                    VALUES('same-id',?,0,?,?)""",
                    params=(self.pid, self.start, self.end - dt.timedelta(microseconds=micros)))
            db.execute_sql("""INSERT INTO wfs_run_history(id,pid,state,start_time,end_time)
                VALUES('tomorrow',?,0,?,?)""", params=(self.pid, self.end, self.end))
        with (patch.object(timeline, 'discover_task_specs', return_value=[dict(pid=self.pid)]),
              patch.object(timeline.scheduler, 'get_job', return_value=None),
              patch.object(timeline, 'business_now', return_value=self.end - dt.timedelta(seconds=1)) as now,
              patch.object(matrix_history, '_clock', return_value=100),
              patch.object(snapshot_cache, '_entries', {}),
              patch.object(timeline, '_revisions', timeline.OrderedDict())):
            before = timeline.cached_snapshot(day)
            self.assertEqual(before['records'], [])
            now.return_value = self.end
            after = timeline.cached_snapshot(day, before['cursor'])
            self.assertTrue(after['incremental'])
            self.assertEqual(after['total_executions'], 2)
            self.assertEqual(len({row['key'] for row in after['records']}), 2)
            self.assertEqual({row['run_id'] for row in after['records']}, {'same-id'})

    def test_recent_merges_overlaps_before_limiting_each_task(self):
        specs = [dict(pid=self.pid), dict(pid='empty'), dict(pid='archive-only')]
        with GaussDB() as db:
            for table, first in [('wfs_run_history', 5), ('wfs_run_history_archive', 0)]:
                db.execute_sql(f"""INSERT INTO {table}(id,pid,state,start_time,end_time)
                    SELECT 'r' || lpad(g::text,2,'0'), ?, 0, ?, ? FROM generate_series(?,12) g""",
                    params=(self.pid, self.start, self.start, first))
            db.execute_sql("""INSERT INTO wfs_run_history_archive(id,pid,state,start_time,end_time)
                VALUES('r12','archive-only',-9,?,?)""", params=(self.start, self.end))
        for dialect in ('PostgreSQL', 'GaussDB/DWS'):
            self.queries.clear()
            with (self.subTest(dialect=dialect), patch.object(recent, 'discover_task_specs', return_value=specs),
                  patch.object(GaussDB, 'dialect', new_callable=PropertyMock, return_value=dialect)):
                data = recent.snapshot(10)
                records = {task['pid']: task['records'] for task in data['tasks']}
                self.assertEqual([r['run_id'] for r in records[self.pid]], [f'r{i:02}' for i in range(12, 2, -1)])
                self.assertEqual(records['empty'], [])
                self.assertEqual(records['archive-only'][0]['status'], 'timed_out')
                self.assertFalse(any('tasklog' in sql.lower() for sql, _ in self.queries))
                if dialect == 'PostgreSQL':
                    self.assertEqual([size for _, size in self.queries], [11])
