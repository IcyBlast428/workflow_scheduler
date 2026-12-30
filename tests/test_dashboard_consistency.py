"""Dashboard cards and list filters must classify the same task snapshot."""
from collections import Counter
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from flask import Flask
import test_local_integration  # Disposable PostgreSQL schema.
from app.api.task import views
from app.bootstrap import task_schema
from app.bootstrap.database import GaussDB
from app.bootstrap.execution_state import MISSED, SKIPPED


class DashboardConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.specs = [
            {'pid': 'broken-live', 'error': 'invalid schedule'},
            {'pid': 'missing', 'main_file_error': 'entry missing'},
            {'pid': 'paused'}, {'pid': 'interrupted'}, {'pid': 'new'},
            {'pid': 'manual'}, {'pid': 'skipped'}, {'pid': 'missed'}, {'pid': 'failed'},
        ]
        self.results = [3, -9, -15, -1, None, 0, SKIPPED, MISSED, 1]
        self.jobs = {pid: SimpleNamespace(id=pid) for pid in ('broken-live', 'interrupted', 'skipped', 'failed')}
        self.paused = {'paused', 'missing'}
        self.counts = Counter({'broken-live': 3, 'manual': 1, 'paused': 2})
        with GaussDB() as db:
            for spec, result in zip(self.specs, self.results):
                pid = spec['pid']
                spec['task_name'] = pid
                db.execute_sql('INSERT INTO wfs_job_stats(pid,task_name,last_status) VALUES(?,?,?)',
                               params=(pid, pid, result))
            db.execute_sql("INSERT INTO wfs_job_stats(pid,task_name,last_status) VALUES('deleted','deleted',1)")
        self.enterContext(patch.object(views, 'discover_task_specs', return_value=self.specs))
        self.enterContext(patch.object(views, 'cpu_monitor_current', return_value={}))
        self.enterContext(patch.object(views, '_failure_totals', return_value={}))
        self.enterContext(patch.object(views, '_scheduler_control_enabled', return_value=False))

    def dashboard(self):
        with self.app.test_request_context('/?compact=true'):
            return views.Dashboard().get()['data']['summary']

    def tasks(self, status='', page=1, size=100):
        with self.app.test_request_context('/', query_string=dict(status=status, currentPage=page, pagesize=size)):
            return views.State().get()['data']

    def check_cards(self):
        summary = self.dashboard()
        self.assertEqual(summary, dict(total=9, running=3, pending=3, paused=1, stopped=3,
                                       invalid=2, failed_jobs=3))
        for key, status, ids in [
                ('total', '', [spec['pid'] for spec in self.specs]),
                ('pending', 'active', ['broken-live', 'paused', 'manual']),
                ('failed_jobs', 'failed', ['broken-live', 'missing', 'failed']),
                ('invalid', 'invalid', ['broken-live', 'missing']),
                ('running', 'enabled', ['interrupted', 'skipped', 'failed'])]:
            with self.subTest(status=status):
                result = self.tasks(status)
                self.assertEqual(result['total'], summary[key])
                self.assertEqual([row['id'] for row in result['items']], ids)
        row = self.tasks('invalid', size=1)['items'][0]
        self.assertEqual(row['state'], 'invalid')
        self.assertEqual(row['running_instances'], 3)
        self.assertEqual(row['last_status'], 3)
        self.assertTrue(row['pending'])

    def test_local_cards_count_each_live_task_once_even_when_invalid_or_paused(self):
        with (patch.object(views, '_shared_runtime', return_value=None),
              patch('app.bootstrap.runtime_query.ignores', self.paused),
              patch.object(views.scheduler, 'get_job', side_effect=self.jobs.get),
              patch.object(views.scheduler, 'get_jobs', return_value=list(self.jobs.values())),
              patch.object(views.runnings, 'count', side_effect=self.counts.__getitem__),
              patch.object(views.runnings, 'counts_by_task', return_value=self.counts)):
            self.check_cards()

    def test_local_bulk_filters_share_one_index_and_plain_pages_only_read_visible_rows(self):
        with (patch.object(views, '_shared_runtime', return_value=None),
              patch.object(views.scheduler, 'get_jobs', return_value=list(self.jobs.values())) as jobs,
              patch.object(views.runnings, 'counts_by_task', return_value=self.counts) as counts,
              patch.object(views.scheduler, 'get_job', side_effect=self.jobs.get) as job,
              patch.object(views.runnings, 'count', side_effect=self.counts.__getitem__) as count):
            self.dashboard()
            self.tasks('active', size=1)
            self.tasks('enabled', size=1)
            job.assert_not_called()
            count.assert_not_called()
            self.tasks(page=2, size=1)
            job.assert_called_once_with('missing')
            count.assert_called_once_with('missing')
            self.assertEqual(jobs.call_count, 3)
            self.assertEqual(counts.call_count, 3)

    def test_shared_cards_match_filters_with_old_and_current_activity_fields(self):
        snapshot = {'resource_usage': {}, 'tasks': [
            {'id': 'broken-live', 'state': 'true', 'running_instances': 3},
            {'id': 'missing', 'state': 'pause', 'pending': False},
            {'id': 'paused', 'state': 'pause', 'running_instances': 2, 'pending': True},
            {'id': 'manual', 'state': 'false', 'pending': True},
            {'id': 'deleted', 'state': 'invalid', 'pending': True},
            *[{'id': pid, 'state': 'true'} for pid in ('interrupted', 'skipped', 'failed')],
        ]}
        with (patch.object(views, '_shared_runtime', return_value=snapshot),
              patch.object(views.scheduler, 'get_job', side_effect=AssertionError('local scheduler lookup'))):
            self.check_cards()
            self.assertEqual(snapshot['tasks'][0]['state'], 'true')

    def test_only_visible_invalid_rows_load_metadata_including_snapshot_errors(self):
        snapshot = {'resource_usage': {}, 'tasks': [{'id': 'manual', 'state': 'invalid'}]}
        with (patch.object(views, '_shared_runtime', return_value=snapshot),
              patch.object(views, '_load_job_stats', wraps=views._load_job_stats) as stats,
              patch.object(task_schema, 'tags_all', wraps=task_schema.tags_all) as tags):
            page = self.tasks('invalid', page=3, size=1)
            self.assertEqual(page['total'], 3)
            self.assertEqual([(row['id'], row['state']) for row in page['items']], [('manual', 'invalid')])
            stats.assert_called_once_with(pids=('manual',))
            tags.assert_called_once_with(('manual',))
            self.assertEqual(self.dashboard()['invalid'], page['total'])
