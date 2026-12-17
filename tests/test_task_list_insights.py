"""Read-only list filters and history use a disposable database."""
import unittest
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from flask import Flask
import test_local_integration as fixture  # Configure the disposable schema before application imports.
from app.api import operations
from app.api.task import views
from app.bootstrap.database import GaussDB
from app.bootstrap.timebase import business_now


class TaskListInsightsTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.specs = [{'pid': f'list-{n}', 'task_name': f'Job {n}'} for n in range(5)]
        self.runtime = {'tasks': [{'id': spec['pid'], 'state': 'pause' if n in (1, 3) else 'false'}
                                  for n, spec in enumerate(self.specs)]}

    def test_filters_run_before_pagination(self):
        with GaussDB() as db:
            for n, spec in enumerate(self.specs):
                db.execute_sql('INSERT INTO wfs_job_stats(pid,task_name,failed_times) VALUES(?,?,?)',
                               params=(spec['pid'], spec['task_name'], n))
        for status, count, second in [('paused', 2, 'list-3'), ('streak', 3, 'list-3')]:
            with self.subTest(status=status), self.app.test_request_context(
                    f'/?status={status}&pagesize=1&currentPage=2'), \
                    patch.object(views, '_shared_runtime', return_value=self.runtime), \
                    patch.object(views, '_view_specs', return_value=self.specs):
                data = views.State().get()['data']
                self.assertEqual(data['total'], count)
                self.assertEqual([row['id'] for row in data['items']], [second])

    def test_visible_history_is_bounded_and_does_not_forward_to_scheduler(self):
        with self.app.test_request_context('/?ids[]=list-2&ids[]=list-2&ids[]=retired'), \
                patch.object(operations, '_forward') as forward, \
                patch.object(views, '_view_specs', return_value=self.specs):
            data = operations.recent_execution_matrix()['data']
            forward.assert_not_called()
            self.assertEqual(data['limit'], 10)
            self.assertEqual([task['pid'] for task in data['tasks']], ['list-2'])
            self.assertEqual(data['tasks'][0]['records'], [])
        for query in ('ids[]=', '&'.join(['ids[]=job'] * 101)):
            with self.app.test_request_context('/?' + query):
                self.assertEqual(operations.recent_execution_matrix()[1], 400)

    def test_strip_keeps_latest_ten_from_both_stores_without_log_bodies(self):
        identifiers = [uuid4().hex for _ in range(12)]
        end = business_now()
        with GaussDB() as db:
            for n, identifier in enumerate(identifiers):
                table = 'wfs_run_history' if n % 2 else 'wfs_run_history_archive'
                when = end - timedelta(seconds=n)
                db.execute_sql(
                    f'INSERT INTO {table}(id,pid,state,tasklog,start_time,end_time) VALUES(?,?,?,?,?,?)',
                    params=(identifier, 'list-4', -9 if n == 0 else 0, 'private log', when, when))
        with self.app.test_request_context('/?ids[]=list-4'), \
                patch.object(views, '_view_specs', return_value=self.specs):
            data = operations.recent_execution_matrix()['data']
        records = data['tasks'][0]['records']
        self.assertEqual([item['run_id'] for item in records], identifiers[:10])
        self.assertEqual(records[0]['status'], 'timed_out')
        self.assertNotIn('private log', str(data))
