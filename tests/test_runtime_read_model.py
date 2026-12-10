import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_local_integration
from app import create_app
from app.bootstrap import resource_peaks, runtime_snapshot, task_loader
from app.bootstrap.database import GaussDB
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
                full_metrics.return_value = {**metrics, 'current': 3, 'current_memory': 30, 'warning': ''}
                series = client.get('/api/taskinfo/dashboard?compact=true&resource_history=true').json['data']['cpu_timeline']
                self.assertEqual({key: series[key] for key in current}, current)
                full_metrics.assert_called_once_with(hours=1)
                full_metrics.return_value = metrics
                full_metrics.reset_mock()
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

    def test_task_placement_is_scoped_revisioned_and_follows_enrollment(self):
        from werkzeug.security import generate_password_hash
        from app.bootstrap import cluster_releases, task_access
        client = create_app().test_client()
        pid = 'testJob__test_job1'
        other = 'testJob__test_job2'
        with GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_users(username,password_hash,role,enabled) VALUES(?,?,?,1)',
                           params=('node-editor', generate_password_hash('test-password'), 'maintainer'))
        task_access.save('node-editor', {'revision': 0, 'tasks': [pid], 'capabilities': ['schedule']}, 'admin')
        login = client.post('/api/user/login', json={'username': 'node-editor', 'password': 'test-password'})
        headers = {'X-CSRF-Token': login.json['data']['csrf_token']}
        endpoint = '/api/taskinfo/placement'
        form = {'pid': pid, 'node': 'worker-d', 'revision': 0}
        with patch.dict(os.environ, WFS_CLUSTER_NODES='worker-a,worker-b,worker-c,worker-d',
                        WFS_JOB_TASKS=pid, WFS_JOB_PINNED_NODES='{}'):
            cluster_releases.node_record('worker-d', {'register': True})
            state = client.get('/api/taskinfo/state').json['data']
            self.assertEqual(len(state['placement_nodes']), 4)
            self.assertEqual(state['placement_nodes'][-1], {'name': 'worker-d', 'online': True})
            rows = {row['id']: row for row in state['items']}
            self.assertEqual(rows[pid]['placement']['nodes'], [])
            self.assertNotIn('placement', rows[other])
            self.assertEqual(client.put(endpoint, json=form).status_code, 403)
            self.assertEqual(client.put(endpoint, query_string={'pid': pid}, headers=headers,
                                        json={**form, 'pid': other}).status_code, 403)
            bound = client.put(endpoint, json=form, headers=headers)
            self.assertEqual(bound.status_code, 200)
            self.assertEqual(bound.json['data']['nodes'], ['worker-d'])
            revision = bound.json['data']['revision']
            self.assertGreater(revision, 0)
            self.assertEqual(client.put(endpoint, json={**form, 'node': None}, headers=headers).status_code, 409)
            edit = {'pid': pid, 'revision': revision}
            for invalid in ({}, {'nodes': None}, {'nodes': 'worker-a'}, {'nodes': [None]},
                            {'nodes': [], 'node': None}, {'node': ['worker-a']}):
                with self.subTest(invalid=invalid):
                    self.assertEqual(client.put(endpoint, json={**edit, **invalid}, headers=headers).status_code, 400)
            multiple = client.put(endpoint, json={**edit, 'nodes': ['worker-b', 'worker-d']}, headers=headers)
            self.assertEqual(multiple.status_code, 200)
            self.assertEqual(multiple.json['data']['nodes'], ['worker-b', 'worker-d'])
            revision = multiple.json['data']['revision']
            with patch.dict(os.environ, WFS_CLUSTER_NODES='worker-a,worker-b'):
                state = client.get('/api/taskinfo/state', query_string={'taskid': pid}).json['data']
                self.assertEqual([n['name'] for n in state['placement_nodes']], ['worker-a', 'worker-b'])
                self.assertEqual(state['items'][0]['placement']['nodes'], ['worker-b', 'worker-d'])
                updated = client.put(endpoint, json={'pid': pid, 'nodes': [], 'revision': revision}, headers=headers)
                self.assertEqual(updated.status_code, 200)
                self.assertEqual(updated.json['data']['nodes'], [])
                self.assertIsNone(updated.json['data']['node'])
        with patch.dict(os.environ, WFS_CLUSTER_NODES=''):
            self.assertNotIn('placement_nodes', client.get('/api/taskinfo/state').json['data'])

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

    def test_cluster_dashboard_reports_verified_placement_and_live_lease(self):
        from app.bootstrap import admission, cluster_releases, operations, scheduler_lease

        client = create_app().test_client()
        client.post('/api/user/login', json={'username': 'admin', 'password': 'test-password'})
        with patch.dict(os.environ, WFS_CLUSTER_NODES='node-a,node-b,node-c',
                        WFS_CLUSTER_HEARTBEAT_TTL='90', WFS_ARTIFACT_NODE='node-a',
                        WFS_SCHEDULER_LEASE_OWNER='control', WFS_SCHEDULER_EPOCH='1'):
            scheduler_lease.renew('control')
            session = cluster_releases.node_record('node-a', {'register': True})
            cluster_releases.node_record('node-a', {'session': session, 'ready': [],
                'resources': {'cpu': 0, 'memory': 42.52, 'scope': 'host'}})
            cluster_releases.node_record('node-b', {'register': True})
            with admission.store() as db:
                clock = float(db.execute('SELECT EXTRACT(EPOCH FROM clock_timestamp())').fetchone()[0])
                sample = {'resources': {'cpu': 50, 'memory': 25, 'scope': 'cgroup'}}
                db.replace('settings', ('key', 'payload'), ('cluster-node:node-b', json.dumps({**sample, 'at': clock - 35})))
                db.replace('settings', ('key', 'payload'), ('cluster-node:node-c', json.dumps({**sample, 'at': clock - 100})))
            active = operations.create_run('report', '实时报表', execution_backend='kubernetes')
            operations.update_run(active, status='running', execution_node='node-b', cluster_pod_state='running',
                                  cluster_started_at='2030-01-01 10:03:04')
            pending = operations.create_run('pending', execution_backend='kubernetes')
            operations.update_run(pending, status='running', execution_node='node-b', cluster_pod_state='pending')
            operations.create_run('queued', execution_backend='kubernetes')
            finished = operations.create_run('finished', execution_backend='kubernetes')
            operations.update_run(finished, status='running', execution_node='node-a', cluster_pod_state='finished')
            native = operations.create_run('native')
            operations.update_run(native, status='running')

            response = client.get('/api/taskinfo/dashboard?compact=true')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json['data']['cluster'], {
                'leader': 'node-a', 'pending': 2, 'truncated': False,
                'nodes': [
                    {'name': 'node-a', 'online': True, 'resources': {'cpu': 0, 'memory': 42.5, 'scope': 'host'}, 'runs': []},
                    {'name': 'node-b', 'online': True, 'resources': None, 'runs': [{
                        'run_id': active, 'pid': 'report', 'task_name': '实时报表', 'start_time': '2030-01-01 10:03:04',
                    }]},
                    {'name': 'node-c', 'online': False, 'resources': None, 'runs': []},
                ],
            })

            cluster_releases.node_record('node-a', {'session': session, 'ready': [],
                'resources': {'cpu': True, 'memory': float('inf'), 'scope': 'host'}})
            invalid = client.get('/api/taskinfo/dashboard?compact=true').json['data']['cluster']['nodes'][0]
            self.assertTrue(invalid['online'])
            self.assertEqual(invalid['resources'], {'cpu': None, 'memory': None, 'scope': 'host'})
            cluster_releases.node_record('node-a', {'session': session, 'ready': []})
            legacy = client.get('/api/taskinfo/dashboard?compact=true').json['data']['cluster']['nodes'][0]
            self.assertTrue(legacy['online'])
            self.assertIsNone(legacy['resources'])

            with patch.dict(os.environ, WFS_SCHEDULER_EPOCH='0'):
                stale = client.get('/api/taskinfo/dashboard?compact=true').json['data']['cluster']
                self.assertIsNone(stale['leader'])
            for roster in ('node-a,node-b,node-c,node-d', 'node-a,node-b'):
                with patch.dict(os.environ, WFS_CLUSTER_NODES=roster):
                    overview = client.get('/api/taskinfo/dashboard?compact=true&resource_history=true').json['data']
                    self.assertEqual([node['name'] for node in overview['cluster']['nodes']], roster.split(','))

    def test_dashboard_resource_history_preserves_both_peaks_and_gaps(self):
        client = create_app().test_client()
        client.post('/api/user/login', json={'username': 'admin', 'password': 'test-password'})
        now = dt.datetime(2030, 1, 1, 10)
        start = now - dt.timedelta(hours=1)
        samples = [
            {'time': (start + dt.timedelta(seconds=offset)).isoformat(' '),
             'cpu': 99 if offset == 15 else 10, 'memory': 97 if offset == 20 else 50}
            for offset in range(0, 3601, 5) if not 440 <= offset <= 470
        ]
        snapshot = {'samples': samples, 'current': 10, 'current_memory': 50,
                    'warning': '', 'sample_interval_seconds': 5}
        with patch.object(resource_peaks, 'business_now', return_value=now), \
                patch.object(views, 'cpu_monitor_snapshot', return_value=snapshot) as sample, \
                patch.object(views, '_load_recent_run_stats') as history, \
                patch.object(views, '_load_task_start_markers') as markers:
            response = client.get('/api/taskinfo/dashboard?compact=true&resource_history=true')
            self.assertEqual(response.status_code, 200)
            timeline = response.json['data']['cpu_timeline']
            history.assert_not_called()
            markers.assert_not_called()
            sample.assert_called_once_with(hours=1)
        points = timeline['samples']
        self.assertLess(len(points), 200)
        self.assertEqual(points[0], samples[0])
        self.assertEqual(points[-1], samples[-1])
        self.assertIn(samples[3], points)
        self.assertIn(samples[4], points)
        self.assertEqual(sum(point.get('gap_before', False) for point in points), 1)
        self.assertEqual(timeline['sample_interval_seconds'], 5)

    def test_cluster_history_survives_sessions_and_is_scoped_to_each_node(self):
        from app.bootstrap import admission, cluster_releases
        from app.bootstrap.cluster_resource_history import append_sample

        client = create_app().test_client()
        client.post('/api/user/login', json={'username': 'admin', 'password': 'test-password'})
        with patch.dict(os.environ, WFS_CLUSTER_NODES='a,b,c'):
            # An agent that has never sent metrics has no series. An offline agent
            # keeps its observed history without being presented as a current reading.
            with admission.store() as db:
                db.execute('BEGIN')
                now = int(db.execute('SELECT EXTRACT(EPOCH FROM clock_timestamp())').fetchone()[0])
                end = (now // 10 - 2) * 10
                def point(node, stamp, cpu, memory):
                    append_sample(db, node, stamp, {'cpu': cpu, 'memory': memory})

                point('a', end - 3900, 98, 98)
                point('a', end - 80, 2, 60)
                point('a', end - 70, 42, 65)
                point('a', end - 30, 5, 62)
                point('b', end - 80, 0, 14)
                point('b', end - 30, 1, 14)
                point('b', end - 29, 3, 14)
            session = cluster_releases.node_record('a', {'register': True})
            with self.assertRaisesRegex(ValueError, '节点会话'):
                cluster_releases.node_record('a', {'session': 'stale', 'ready': [],
                    'resources': {'cpu': 99, 'memory': 99, 'scope': 'host'}})
            cluster_releases.node_record('a', {'session': session, 'ready': [],
                'resources': {'cpu': 7, 'memory': 68, 'scope': 'host'}})
            with patch.object(views, 'cpu_monitor_snapshot', side_effect=AssertionError('read local CPU')):
                data = client.get('/api/taskinfo/dashboard?compact=true&resource_history=true').json['data']
            self.assertNotIn('cpu_timeline', data)
            cluster = data['cluster']
            a, b, c = cluster['nodes']
            self.assertLessEqual(a['timeline']['samples'][-1]['time'], cluster['window_end'])
            self.assertEqual(a['timeline']['current'], 7)
            self.assertEqual([row['cpu'] for row in a['timeline']['samples']], [2, 42, 5, 7])
            self.assertEqual(a['timeline']['surges'][0]['after'], 42)
            self.assertEqual(a['timeline']['samples'][2].get('gap_before'), True)
            self.assertFalse(b['online'])
            self.assertIsNone(b['timeline']['current_memory'])
            self.assertEqual([row['cpu'] for row in b['timeline']['samples']], [0, 3])
            self.assertEqual(c['timeline']['samples'], [])

    def test_resource_surges_keep_distinct_rises_and_ignore_sampling_gaps(self):
        start = dt.datetime(2030, 1, 1, 10)
        readings = [
            (0, 20, 40), (5, 32, 40.5), (10, 59, 42), (15, 65, 46),
            (20, 23, 45), (25, 50, 42), (30, 60, 48), (35, 59, 48),
            (50, 90, 70), (55, None, 71), (60, 100, 72),
        ]
        times = {offset: (start + dt.timedelta(seconds=offset)).isoformat(' ') for offset, _, _ in readings}
        samples = [{'time': times[offset], 'cpu': cpu, 'memory': memory} for offset, cpu, memory in readings]
        snapshot = {'samples': samples, 'current': 100, 'current_memory': 72,
                    'warning': '', 'sample_interval_seconds': 5}
        with patch.object(resource_peaks, 'business_now', return_value=start + dt.timedelta(minutes=1)):
            timeline = resource_peaks.chart_timeline(snapshot)
        self.assertEqual(
            [(event['metric'], event['from'], event['time'], event['before'], event['after'])
             for event in timeline['surges']],
            [('cpu', times[20], times[30], 23, 60), ('memory', times[25], times[30], 42, 48),
             ('cpu', times[0], times[15], 20, 65), ('memory', times[0], times[15], 40, 46)],
        )
        chart_times = {sample['time'] for sample in timeline['samples']}
        self.assertTrue({times[offset] for offset in (0, 15, 20, 25, 30)} <= chart_times)

    def test_downsampling_preserves_partial_and_full_interruptions(self):
        start = dt.datetime(2030, 1, 1, 10)
        samples = [{'time': (start + dt.timedelta(seconds=at)).isoformat(' '), 'cpu': cpu, 'memory': memory}
                   for at, cpu, memory in ((0, 25, 80), (5, 10, 70), (10, None, 71),
                                           (15, 10, 72), (20, None, None), (25, 8, 75),
                                           (40, 11, 60), (45, 30, 85))]
        series = resource_peaks.chart_timeline({
            'samples': samples, 'sample_interval_seconds': 5, 'current': 30, 'current_memory': 85, 'warning': '',
        }, now=start + dt.timedelta(seconds=45))
        expected = [dict(row) for row in samples]
        expected[6]['gap_before'] = True
        self.assertEqual(series['samples'], expected)

    def test_resource_peak_finds_overlapping_runs_and_uses_archive_keys(self):
        client = create_app().test_client()
        client.post('/api/user/login', json={'username': 'admin', 'password': 'test-password'})
        at = business_now().replace(microsecond=0) - dt.timedelta(minutes=1)
        earlier = at - dt.timedelta(hours=3)
        recent = at - dt.timedelta(seconds=10)
        later = at + dt.timedelta(seconds=10, microseconds=123456)
        old_id, live_id, queued_id, ended_id, skipped_id, prelaunch_id = (letter * 32 for letter in 'abcdef')
        with GaussDB() as db:
            rows = [('wfs_run_history_archive', old_id, 0, earlier, later),
                    ('wfs_run_history', ended_id, 0, recent, at - dt.timedelta(seconds=2)),
                    ('wfs_run_history', skipped_id, -10001, recent, later),
                    ('wfs_run_history', prelaunch_id, 1, recent, later)]
            for table, run_id, state, start, end in rows:
                db.execute_sql(f'INSERT INTO {table}(id,pid,taskname,state,start_time,end_time) VALUES (?, ?, ?, ?, ?, ?)',
                               params=(run_id, 'example', '示例任务', state, start, end))
            for run_id, status, process_id in ((live_id, 'running', 111), (queued_id, 'queued', None),
                                               (prelaunch_id, 'failed', None)):
                payload = json.dumps({'pid': 'live', 'task_name': '进行中', 'status': status,
                                      'start_time': recent.isoformat(' '), 'process_id': process_id})
                db.execute_sql('INSERT INTO wfs_state_journal_journal(run_id,pid,status,created_at,payload) VALUES (?, ?, ?, ?, ?)',
                               params=(run_id, 'live', status, recent.isoformat(' '), payload))
        response = client.get('/api/taskinfo/resource-peak', query_string={'at': at.isoformat(' ')})
        self.assertEqual(response.status_code, 200)
        result = response.json['data']
        self.assertFalse(result['truncated'])
        self.assertEqual([item['run_id'] for item in result['items']], [live_id, old_id])
        self.assertEqual(result['items'][0]['end_time'], '')
        self.assertEqual(result['items'][1]['history']['datetime'], later.isoformat(' '))
        self.assertEqual(result['items'][1]['history']['logid'], old_id)

        response = client.get('/api/taskinfo/resource-peak', query_string={
            'at': at.isoformat(' '), 'from': recent.isoformat(' '),
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['run_id'] for item in response.json['data']['items']], [ended_id, live_id, old_id])

    def test_resource_peak_rejects_invalid_and_expired_sample_times(self):
        client = create_app().test_client()
        self.assertEqual(client.get('/api/taskinfo/resource-peak').status_code, 401)
        client.post('/api/user/login', json={'username': 'admin', 'password': 'test-password'})
        for at in ('', '2030-02-30 10:00:00', '2000-01-01 00:00:00'):
            with self.subTest(at=at):
                self.assertEqual(client.get('/api/taskinfo/resource-peak', query_string={'at': at}).status_code, 400)
        at = business_now().replace(microsecond=0) - dt.timedelta(minutes=1)
        for offset in (-16, 1):
            self.assertEqual(client.get('/api/taskinfo/resource-peak', query_string={
                'at': at.isoformat(' '), 'from': (at + dt.timedelta(seconds=offset)).isoformat(' '),
            }).status_code, 400)

    def test_cluster_peak_uses_node_and_container_lifetime(self):
        client = create_app().test_client()
        client.post('/api/user/login', json={'username': 'admin', 'password': 'test-password'})
        at = business_now().replace(microsecond=0) - dt.timedelta(minutes=2)
        def stamp(offset):
            return (at + dt.timedelta(seconds=offset)).isoformat(' ')
        fixtures = [
            ('a', 'node-a', 'running', 'running', -3, None),
            ('b', 'node-b', 'running', 'running', -18, None),
            ('c', 'node-b', 'success', 'finished', -8, -1),
            ('d', 'node-b', 'running', 'pending', None, None),
            ('e', 'node-b', 'running', 'running', 2, None),
        ]
        with GaussDB() as db:
            for identifier, node, status, phase, start, end in fixtures:
                record = {'task_name': identifier, 'execution_node': node, 'cluster_pod_state': phase,
                          'start_time': stamp(-30), 'cluster_started_at': stamp(start) if start is not None else '',
                          'cluster_finished_at': stamp(end) if end is not None else '',
                          'end_time': stamp(10) if status == 'success' else ''}
                db.execute_sql('INSERT INTO wfs_state_journal_journal(run_id,pid,status,created_at,payload)'
                               ' VALUES(?,?,?,?,?)', params=(identifier * 32, identifier, status, stamp(-30), json.dumps(record)))
        with patch.dict(os.environ, WFS_CLUSTER_NODES='node-a,node-b', WFS_ARTIFACT_NODE='node-a'):
            def get(node, **params):
                return client.get('/api/taskinfo/resource-peak', query_string={'at': stamp(0), 'node': node, **params})
            response = get('node-b')
            self.assertEqual(response.status_code, 200)
            self.assertEqual([r['pid'] for r in response.json['data']['items']], ['b'])
            window = get('node-b', **{'from': stamp(-5)}).json['data']['items']
            self.assertEqual([r['pid'] for r in window], ['c', 'b'])
            self.assertEqual(window[0]['end_time'], stamp(-1))
            self.assertEqual([r['pid'] for r in get('node-a').json['data']['items']], ['a'])
            self.assertEqual(get('unknown').status_code, 400)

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
