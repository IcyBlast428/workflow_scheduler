"""Scoped polling must stay small and compatible with rolling upgrades."""
import datetime as dt
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from flask import Flask
import test_local_integration  # Disposable database settings before application imports.
from app.api.task import views
from app.bootstrap import runtime_snapshot, task_loader, runtime_query


class TaskEventTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.jobs, self.counts = {}, {}
        self.logs = {'latest_end_time': '2026-01-01 01:02:03', 'latest_id': 'a' * 32, 'count': 1}
        self.enterContext(patch.object(runtime_query, 'local_runtime_index', return_value=(self.jobs, self.counts)))
        self.enterContext(patch.object(views, '_latest_log_marker', return_value=self.logs))
        self.enterContext(patch.object(runtime_query, 'latest_log_marker', return_value=self.logs))
        self.enterContext(patch.object(runtime_query, 'ignores', set()))
        self.enterContext(patch.object(views, 'WFS_ENABLE_SCHEDULER', True))

    def events(self, scope=''):
        with self.app.test_request_context('/api/taskinfo/events', query_string={'scope': scope} if scope else {}):
            return views.Events().get()['data']

    def test_log_poll_skips_task_discovery_and_runtime_scan(self):
        with patch.object(views, '_event_snapshot', side_effect=AssertionError('unneeded task scan')):
            self.assertEqual(self.events('logs'), {'logs': self.logs})

    def test_task_revision_tracks_state_and_catalog_but_ignores_order_clock_and_history(self):
        now = dt.datetime(2026, 1, 1)
        specs = [{'pid': 'b'}, {'pid': 'a', 'task_release': '1', 'config_record': {'version': 1}}]
        with patch.object(runtime_query, 'business_now', return_value=now):
            before = views._event_snapshot(specs)
        revision = before['task_revision']
        self.assertEqual([item['id'] for item in before['tasks']], ['a', 'b'])
        with (patch.object(runtime_query, 'business_now', return_value=now + dt.timedelta(seconds=2)),
              patch.object(runtime_query, 'latest_log_marker', return_value={'count': 2})):
            after = views._event_snapshot(list(reversed(specs)))
        self.assertNotEqual(after['server_time'], before['server_time'])
        self.assertNotEqual(after['logs'], before['logs'])
        self.assertEqual(after['task_revision'], revision)
        for changes in ({'task_name': '改名'}, {'task_release': '2'}, {'config_record': {'version': 2}},
                        {'error': 'bad entry'}, {'max_instances': 2}, {'schedule_enabled': True}):
            with self.subTest(changes=changes):
                changed = views._event_snapshot([specs[0], dict(specs[1], **changes)])
                self.assertNotEqual(changed['task_revision'], revision)
        self.assertNotEqual(views._event_snapshot(specs[:1])['task_revision'], revision)
        self.counts['a'] = 1
        running = views._event_snapshot(specs)['task_revision']
        self.assertNotEqual(running, revision)
        self.counts['a'] = 2
        self.assertNotEqual(views._event_snapshot(specs)['task_revision'], running)
        self.jobs['a'] = SimpleNamespace(next_run_time=now)
        scheduled = views._event_snapshot(specs)['task_revision']
        self.jobs['a'].next_run_time += dt.timedelta(minutes=1)
        self.assertNotEqual(views._event_snapshot(specs)['task_revision'], scheduled)

    def test_published_revision_is_reused_and_legacy_response_remains_unchanged(self):
        specs = [{'pid': f'task_{i:04d}'} for i in range(1000)]
        with patch.object(views, 'discover_task_specs', return_value=specs):
            full, compact = self.events(), self.events('tasks')
        self.assertEqual(set(full), {'tasks', 'server_time', 'scheduler', 'logs'})
        self.assertEqual(len(full['tasks']), 1000)
        self.assertEqual(set(compact), {'task_revision', 'logs'})
        self.assertLess(len(json.dumps(compact)), 256)
        self.assertEqual(compact['logs'], self.logs)
        shared = dict(full, **compact, service={'ready': True}, task_starts=[{'id': 'private'}])
        with (patch.object(views, '_scheduler_control_enabled', return_value=True),
              patch.object(views, '_shared_runtime', return_value=shared),
              patch.object(views, '_proxy_scheduler_resource', side_effect=AssertionError('unexpected proxy'))):
            with patch.object(views, '_task_revision', side_effect=AssertionError('unexpected recomputation')):
                self.assertEqual(self.events(), full)
                self.assertEqual(self.events('tasks'), compact)
                self.assertEqual(self.events('logs'), {'logs': self.logs})
            del shared['task_revision']
            legacy = self.events('tasks')
            self.assertTrue(legacy['task_revision'])
            shared['tasks'].pop()
            self.assertNotEqual(self.events('tasks')['task_revision'], legacy['task_revision'])

    def test_web_refreshes_a_renamed_task_before_acknowledging_the_new_marker(self):
        task_loader.invalidate_task_cache()
        self.addCleanup(task_loader.invalidate_task_cache)
        old = [{'pid': 'task', 'task_name': 'old'}]
        new = [{'pid': 'task', 'task_name': 'new'}]
        snapshot = views._event_snapshot(old)
        with (patch.object(task_loader, '_discover_task_specs', side_effect=[old, new]) as discover,
              patch.object(task_loader, 'time') as clock,
              patch.object(views, '_shared_runtime', return_value=snapshot),
              patch.object(views, 'cpu_monitor_current', return_value={}),
              self.app.test_request_context('/?compact=true')):
            clock.monotonic.return_value = 10
            self.assertEqual(views.State().get()['data']['items'][0]['name'], 'old')
            self.counts['task'] = 1
            snapshot.update(views._event_snapshot(old))
            snapshot['resource_usage'] = {}
            self.assertEqual(views.Dashboard().get()['data']['summary']['pending'], 1)
            self.assertEqual(discover.call_count, 1)
            snapshot.update(views._event_snapshot(new))
            self.assertEqual(views.State().get()['data']['items'][0]['name'], 'new')
            self.assertEqual(discover.call_count, 2)

    def test_missing_or_incomplete_snapshot_forwards_scope_to_scheduler(self):
        with (patch.object(views, 'WFS_ENABLE_SCHEDULER', False),
              patch.object(views, 'WFS_SCHEDULER_CONTROL_URL', 'http://control'),
              patch.object(runtime_snapshot, 'read_snapshot', side_effect=[None, {'tasks': []}]),
              patch.object(views.requests, 'request') as forward,
              self.app.test_request_context('/api/taskinfo/events?scope=logs')):
            forward.return_value.status_code = 200
            forward.return_value.json.return_value = {'data': {'logs': self.logs}}
            for _ in range(2):
                response, status = views.Events().get()
                self.assertEqual(status, 200)
                self.assertEqual(response['data'], {'logs': self.logs})
                self.assertEqual(dict(forward.call_args.kwargs['params']), {'scope': 'logs'})
            self.assertEqual(forward.call_count, 2)

    def test_worker_decodes_once_per_publication_and_still_expires_cached_data(self):
        now = dt.datetime(2026, 1, 1)
        data = {'schema': 1, 'service': {'ready': True}, 'published_at': now.isoformat(), 'task_revision': 'a'}
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(runtime_snapshot, 'snapshot_path', return_value=Path(folder) / 'snapshot.json'),
              patch.object(runtime_snapshot, 'business_now', return_value=now) as clock,
              patch.object(runtime_snapshot.json, 'loads', wraps=json.loads) as decode):
            path = runtime_snapshot.snapshot_path()
            path.write_text(json.dumps(data), encoding='utf-8')
            for _ in range(10):
                self.assertEqual(runtime_snapshot.read_snapshot()['task_revision'], 'a')
            self.assertEqual(decode.call_count, 1)
            new = path.with_suffix('.tmp')
            new.write_text(json.dumps(dict(data, task_revision='b')), encoding='utf-8')
            new.replace(path)
            self.assertEqual(runtime_snapshot.read_snapshot()['task_revision'], 'b')
            clock.return_value = now + dt.timedelta(seconds=runtime_snapshot.MAX_AGE_SECONDS + 1)
            self.assertIsNone(runtime_snapshot.read_snapshot())
            self.assertEqual(decode.call_count, 2)
