import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_local_integration
from app import create_app
from app.bootstrap import runtime_snapshot, task_loader
from app.bootstrap.timebase import business_now
from app.api.task import views


class RuntimeReadModelTests(unittest.TestCase):
    def test_manifest_entry_is_used_verbatim_and_checked_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            entry = root / ' entry.py'
            entry.touch()
            with patch.object(task_loader, 'resolve_main_file', wraps=task_loader.resolve_main_file) as resolve:
                spec = task_loader.load_task_spec('reports', 'daily', root, main_file=entry.name,
                                                  main_file_options=[entry.name])
            self.assertEqual(spec['main_file_path'], entry)
            resolve.assert_called_once_with(root, entry.name)

    def test_runtime_snapshot_reuses_task_descriptions_until_invalidated(self):
        metrics = {'current': 12, 'current_memory': 50, 'warning': ''}
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(runtime_snapshot, 'snapshot_path', return_value=Path(directory) / 'state.json'), \
                patch('app.settings.WFS_ENABLE_SCHEDULER', True), \
                patch('app.bootstrap.system_metrics.cpu_monitor_current', return_value=metrics), \
                patch.object(task_loader, '_discover_task_specs', side_effect=[[{'pid': 'old'}], [{'pid': 'new'}]]) as discover, \
                patch.object(task_loader, 'time') as clock, \
                patch.object(views, '_event_snapshot', side_effect=lambda specs: {'tasks': specs}):
            clock.monotonic.side_effect = [0, 5, 6]
            task_loader.invalidate_task_cache()
            self.addCleanup(task_loader.invalidate_task_cache)
            runtime_snapshot.publish()
            runtime_snapshot.publish()
            self.assertEqual(discover.call_count, 1)
            task_loader.invalidate_task_cache()
            runtime_snapshot.publish()
            self.assertEqual(discover.call_count, 2)
            state = json.loads(runtime_snapshot.snapshot_path().read_text(encoding='utf-8'))
        self.assertEqual(state['tasks'], [{'pid': 'new'}])
        self.assertEqual(state['resource_usage'], metrics)

    def test_task_options_read_one_consistent_task_snapshot(self):
        specs = [{'pid': 'z', 'task_name': '任务 Z', 'folder_name': 'folder-z'},
                 {'pid': 'a', 'task_name': '', 'folder_name': 'folder-a'}]
        with patch.object(views, 'discover_task_specs', return_value=specs) as discover:
            self.assertEqual(views._task_id_options(), [{'id': 'a', 'name': 'folder-a'}, {'id': 'z', 'name': '任务 Z'}])
            discover.assert_called_once()

    def test_marker_deduplication_keeps_boundaries_and_history_priority(self):
        markers = [
            {'id': 'b', 'start_time': '2030-01-01 10:00:00', 'end_time': '', 'source': 'running'},
            {'id': 'a', 'start_time': '2030-01-01 10:00:02', 'end_time': '2030-01-01 10:00:09', 'source': 'history', 'state': 0, 'name': '历史名称'},
            {'id': 'a', 'start_time': '2030-01-01 10:00:00', 'end_time': '2030-01-01 10:00:08', 'source': 'memory', 'name': '运行名称'},
            {'id': 'a', 'start_time': '2030-01-01 10:00:03', 'end_time': '2030-01-01 10:00:10', 'source': 'history', 'state': 1},
            {'id': 'a', 'start_time': 'invalid', 'source': 'running'},
            {'id': 'a', 'start_time': ''}, {'start_time': '2030-01-01 10:00:00'},
        ]
        result = views._dedupe_task_markers(markers)
        self.assertEqual(len(result), 4)
        self.assertEqual(result[0]['start_time'], 'invalid')
        self.assertEqual(result[1], {'id': 'a', 'start_time': '2030-01-01 10:00:00', 'end_time': '2030-01-01 10:00:09', 'source': 'history', 'state': 0, 'name': '历史名称'})
        self.assertEqual(result[2]['start_time'], '2030-01-01 10:00:03')
        self.assertEqual(result[3]['id'], 'b')

    def test_marker_deduplication_does_not_compare_unrelated_old_runs(self):
        began = dt.datetime(2030, 1, 1)
        markers = []
        for index in range(1000):
            stamp = (began + dt.timedelta(seconds=index * 10)).isoformat(' ')
            item = {'id': 'frequent-task', 'start_time': stamp, 'end_time': stamp, 'source': 'history', 'state': index % 2}
            markers.append(item)
            if index % 10 == 0:
                markers.append({**item, 'source': 'memory'})
        with patch.object(views, '_same_task_marker', wraps=views._same_task_marker) as compare:
            result = views._dedupe_task_markers(list(reversed(markers)))
        self.assertEqual(len(result), 1000)
        self.assertEqual(compare.call_count, 100)
        self.assertEqual([item['state'] for item in result], [index % 2 for index in range(1000)])
        self.assertTrue(all(item['source'] == 'history' for item in result))

    def test_shared_snapshot_rejects_missing_stale_and_unready_data(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'runtime-state.json'
            with patch.object(runtime_snapshot, 'snapshot_path', return_value=path):
                self.assertIsNone(runtime_snapshot.read_snapshot())
                data = {'schema':1, 'published_at':business_now().isoformat(' '), 'service':{'ready':True}, 'tasks':[]}
                path.write_text(json.dumps(data), encoding='utf-8')
                self.assertEqual(runtime_snapshot.read_snapshot(), data)
                data['published_at'] = (business_now()-dt.timedelta(seconds=20)).isoformat(' ')
                path.write_text(json.dumps(data), encoding='utf-8')
                self.assertIsNone(runtime_snapshot.read_snapshot())
                data.update(published_at=business_now().isoformat(' '), service={'ready':False})
                path.write_text(json.dumps(data), encoding='utf-8')
                self.assertIsNone(runtime_snapshot.read_snapshot())

    def test_web_status_queries_use_read_model_and_fall_back_when_missing(self):
        client = create_app().test_client()
        client.post('/api/user/login', json={'username':'admin','password':'test-password'})
        current = {'current': 12, 'current_memory': 50, 'warning': '资源历史采样暂不可用'}
        data = {'tasks':[{'id':'testJob__test_job1','state':'true','pending':True,'running_instances':1,'next_run_time':'2030-01-01 10:00:00'}],
                'scheduler':{'enabled':True,'job_count':1}, 'server_time':str(business_now()), 'logs':{},
                'task_starts':[], 'resource_usage': current}
        metrics = {**current, 'samples': [], 'cursor': '', 'incremental': False,
                   'sample_interval_seconds': 5, 'retention_hours': 6}
        with patch.object(views, 'WFS_ENABLE_SCHEDULER', False), patch.object(views, 'WFS_SCHEDULER_CONTROL_URL', 'http://control'), \
                patch.object(runtime_snapshot, 'read_snapshot', return_value=data), \
                patch.object(views, 'cpu_monitor_snapshot', return_value=metrics) as full_metrics, \
                patch.object(views, '_proxy_scheduler_resource', side_effect=AssertionError('query reached control thread')):
            state = client.get('/api/taskinfo/state').json['data']
            row = next(item for item in state['items'] if item['id'] == 'testJob__test_job1')
            self.assertEqual(row['state'], 'true')
            self.assertEqual(row['running_instances'], 1)
            events = client.get('/api/taskinfo/events').json['data']
            self.assertEqual(events['tasks'], data['tasks'])
            self.assertEqual(events['scheduler'], data['scheduler'])
            with patch.object(views, '_failure_totals') as load_totals:
                dashboard = client.get('/api/taskinfo/dashboard').json['data']
                load_totals.assert_not_called()
            self.assertEqual(dashboard['summary']['pending'], 1)
            self.assertEqual(set(dashboard), {'summary', 'failure_rank', 'recent_runs', 'cpu_timeline'})
            self.assertEqual(dashboard['cpu_timeline']['warning'], metrics['warning'])
            self.assertEqual(dashboard['cpu_timeline']['current_memory'], 50)
            full_metrics.reset_mock()
            with patch.object(views, '_load_recent_run_stats') as history, \
                    patch.object(views, '_load_task_start_markers') as markers:
                compact = client.get('/api/taskinfo/dashboard?compact=true').json['data']
                self.assertEqual(compact, {'summary': dashboard['summary'], 'cpu_timeline': current})
                full_metrics.assert_not_called()
                data.pop('resource_usage')
                self.assertEqual(client.get('/api/taskinfo/dashboard?compact=true').json['data'], compact)
                full_metrics.assert_called_once_with(hours=0)
                history.assert_not_called()
                markers.assert_not_called()
        with patch.object(views, 'WFS_ENABLE_SCHEDULER', False), patch.object(views, 'WFS_SCHEDULER_CONTROL_URL', 'http://control'), \
                patch.object(runtime_snapshot, 'read_snapshot', return_value=None), \
                patch.object(views, '_proxy_scheduler_resource', return_value=({'code':100},503)) as forward:
            self.assertEqual(client.get('/api/taskinfo/state').status_code, 503)
            forward.assert_called_once()

    def test_compact_dashboard_reads_local_current_sample_without_history(self):
        client = create_app().test_client()
        client.post('/api/user/login', json={'username':'admin','password':'test-password'})
        current = {'current': 0, 'current_memory': None, 'warning': ''}
        with patch.object(views, '_shared_runtime', return_value=None), \
                patch.object(views, '_scheduler_control_enabled', return_value=False), \
                patch.object(views, 'cpu_monitor_current', return_value=current) as latest, \
                patch.object(views, 'cpu_monitor_snapshot') as full_metrics, \
                patch.object(views, '_load_recent_run_stats') as history, \
                patch.object(views, '_load_task_start_markers') as markers:
            response = client.get('/api/taskinfo/dashboard?compact=true')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(set(response.json['data']), {'summary', 'cpu_timeline'})
            self.assertEqual(response.json['data']['cpu_timeline'], current)
            latest.assert_called_once_with()
            full_metrics.assert_not_called()
            history.assert_not_called()
            markers.assert_not_called()

    def test_compact_dashboard_forwards_query_when_shared_state_is_unavailable(self):
        client = create_app().test_client()
        client.post('/api/user/login', json={'username':'admin','password':'test-password'})
        with patch.object(views, 'WFS_ENABLE_SCHEDULER', False), \
                patch.object(views, 'WFS_SCHEDULER_CONTROL_URL', 'http://control'), \
                patch.object(runtime_snapshot, 'read_snapshot', return_value=None), \
                patch.object(views.requests, 'request') as forward:
            forward.return_value.json.return_value = {'code': 20000, 'data': {'summary': {}, 'cpu_timeline': {}}}
            forward.return_value.status_code = 200
            response = client.get('/api/taskinfo/dashboard?compact=true')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(forward.call_args.kwargs['url'], 'http://control/api/taskinfo/dashboard')
            self.assertEqual(forward.call_args.kwargs['params'].get('compact'), 'true')

    def test_dashboard_history_failure_remains_diagnosable_after_removing_legacy_warning(self):
        with patch.object(views, 'GaussDB', side_effect=RuntimeError('simulated statistics failure')), \
                self.assertLogs(views.__name__, level='WARNING') as logged:
            result = views._recent_run_stats()
        self.assertEqual(result, {'failure_rank': [], 'recent_runs': []})
        self.assertIn('Recent dashboard execution statistics could not be loaded', logged.output[0])
        self.assertIn('simulated statistics failure', logged.output[0])

    def test_readiness_reports_component_failure_without_leaking_exception(self):
        from app.bootstrap.global_vars import DATA_DIR
        Path(DATA_DIR).mkdir(parents=True, exist_ok=True)
        client = create_app().test_client()
        healthy = client.get('/api/user/ready')
        self.assertEqual(healthy.status_code, 200)
        self.assertEqual(healthy.json['data']['components']['database']['status'], 'ready')
        with patch('app.bootstrap.database.GaussDB', side_effect=RuntimeError('private-host-and-secret')):
            response = client.get('/api/user/ready')
        self.assertEqual(response.status_code, 503)
        self.assertFalse(response.json['data']['ready'])
        self.assertEqual(response.json['data']['components']['api']['status'], 'ready')
        self.assertEqual(response.json['data']['components']['database']['status'], 'unavailable')
        self.assertNotIn('private-host-and-secret', response.get_data(as_text=True))
