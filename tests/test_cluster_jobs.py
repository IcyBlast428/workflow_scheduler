import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.bootstrap import cluster_jobs as jobs, scheduler_lease as leases
from app.bootstrap.admission import store
from app.bootstrap.global_vars import RunningState


class ClusterJobTests(unittest.TestCase):
    def setUp(self):
        self.digest = '2' * 64
        self.record = dict(pid='reports', run_id='a' * 32, source='manual',
                           code_version={'entry': 'scripts/report.py'})
        self.runtime = 'sha256:' + '3' * 64
        env = {'WFS_CLUSTER_RUNTIME_ID': self.runtime, 'WFS_JOB_IMAGE': 'example/report@' + self.runtime,
               'WFS_JOB_CACHE_HOST': '/data/wfs/jobs', 'WFS_CLUSTER_CACHE': '/data/wfs/jobs',
               'WFS_JOB_DATA_HOST': '/data/wfs/data', 'WFS_JOB_PINNED_NODES': '{}'}
        self.environment = patch.dict(os.environ, env)
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def job(self):
        return jobs.specification(self.record, self.digest, ['node-a', 'node-c'],
                                  {'cpu_percent': 50, 'memory_mb': 128},
                                  {'cpu_seconds': 8, 'memory_mb': 96, 'file_mb': 1}, 9)

    def test_job_nodes_permissions_and_isolated_directories(self):
        result = self.job()
        pod = result['spec']['template']['spec']
        self.assertFalse(pod['automountServiceAccountToken'])
        self.assertEqual(pod['serviceAccountName'], 'wfs-task')
        self.assertNotIn('initContainers', pod)
        task = pod['containers'][0]
        self.assertEqual(task['securityContext'], {
            'runAsUser': 0, 'runAsGroup': 0, 'privileged': False, 'allowPrivilegeEscalation': False,
            'readOnlyRootFilesystem': True, 'capabilities': {'drop': ['ALL']},
        })
        terms = pod['affinity']['nodeAffinity']['requiredDuringSchedulingIgnoredDuringExecution']['nodeSelectorTerms']
        self.assertEqual([term['matchFields'] for term in terms], [
            [{'key': 'metadata.name', 'operator': 'In', 'values': ['node-a']}],
            [{'key': 'metadata.name', 'operator': 'In', 'values': ['node-c']}],
        ])
        self.assertEqual(task['resources']['limits'], {'cpu': '500m', 'memory': '96Mi'})
        self.assertEqual(result['spec']['backoffLimit'], 0)
        self.assertEqual(result['spec']['activeDeadlineSeconds'], 9)
        mounts = {v['name']: v for v in pod['volumes']}
        self.assertEqual(mounts['output']['hostPath']['path'], '/data/wfs/data/task-data/reports/runs/' + self.record['run_id'])
        self.assertEqual(mounts['release']['hostPath']['path'], '/data/wfs/jobs/' + self.digest)
        self.assertEqual({mount['mountPath'] for mount in task['volumeMounts']
                          if mount['name'] == 'release' and mount['readOnly']},
                         {'/release', '/data/wfs/jobs/' + self.digest})
        self.assertEqual(mounts['state']['emptyDir'], {})
        self.assertNotIn('WFS_DB_PASSWORD', json.dumps(result))

    def test_offline_pinned_task_and_wrong_runtime_fail_closed(self):
        with patch.dict(os.environ, WFS_JOB_PINNED_NODES='{"reports":"node-b"}'):
            with self.assertRaisesRegex(ValueError, '无可用'):
                self.job()
        with patch.dict(os.environ, WFS_JOB_IMAGE='example/report:latest'):
            with self.assertRaisesRegex(ValueError, '摘要'):
                self.job()

    def test_saved_placement_affinity_revisions_and_deployment_constraints(self):
        from app.bootstrap import cluster_placement as placement
        with patch.dict(os.environ, WFS_CLUSTER_NODES='node-a,node-b,node-c', WFS_JOB_TASKS='reports'):
            initial = placement.bindings(['reports', 'local'])
            self.assertEqual(initial['reports'], {'node': None, 'nodes': [], 'revision': 0, 'locked': False, 'eligible': True})
            self.assertFalse(initial['local']['eligible'])
            with self.assertRaisesRegex(ValueError, '尚未启用'):
                placement.set_binding('local', ['node-a'], 0)
            with self.assertRaisesRegex(ValueError, '已接入'):
                placement.set_binding('reports', ['unknown'], 0)
            placement.set_binding('reports', ['node-c', 'node-b'], 0)
            self.assertEqual(placement.set_binding('reports', ['node-b', 'node-c'], 1)['revision'], 1)
            for source in ('manual', 'scheduled', 'trial'):
                self.record['source'] = source
                pod = self.job()['spec']['template']['spec']
                self.assertEqual(pod['affinity']['nodeAffinity']['requiredDuringSchedulingIgnoredDuringExecution']
                                 ['nodeSelectorTerms'], [{'matchFields': [
                                     {'key': 'metadata.name', 'operator': 'In', 'values': ['node-c']}]}])
                self.assertIn('emptyDir', next(v for v in pod['volumes'] if v['name'] == 'state'))
            with patch.dict(os.environ, WFS_JOB_PINNED_NODES='{"reports":"node-b"}'):
                self.assertTrue(placement.bindings(['reports'])['reports']['locked'])
                with self.assertRaisesRegex(ValueError, '部署配置'):
                    placement.set_binding('reports', [], 1)
                with self.assertRaisesRegex(ValueError, 'node-b'):
                    self.job()
            self.assertEqual(placement.set_binding('reports', [], 1)['revision'], 2)
            with self.assertRaisesRegex(ValueError, '已被修改'):
                placement.set_binding('reports', ['node-c'], 0)
            self.assertEqual(placement.bindings(['reports'])['reports']['node'], None)

    def test_pending_submissions_wait_for_fixed_node_and_original_version(self):
        from app.bootstrap import cluster_placement, core, execution_requests as queue, task_packages
        from app.bootstrap.timebase import business_now
        version = '2' * 32
        entry = task_packages.storage_root() / 'reports' / 'releases' / version / 'code' / 'main.py'
        job = SimpleNamespace(args=[str(entry), 'reports'], kwargs={}, misfire_grace_time=600)
        with patch.dict(os.environ, WFS_CLUSTER_NODES='node-a,node-b,node-c', WFS_JOB_TASKS='reports'):
            cluster_placement.set_binding('reports', ['node-b', 'node-c'], 0)
            queue.enqueue('reports', 'trial', {'version': version}, 'tester')
            queue.enqueue('reports', 'manual', {'version': version}, 'tester')
            queue.enqueue_scheduled(job, business_now())
            with patch('app.bootstrap.cluster_releases.ready_nodes', return_value=(self.digest, ['node-a'])) as ready, \
                    patch.object(core, 'call_task_once', return_value='a' * 32) as launch:
                queue.dispatch()
                self.assertFalse(launch.called)
                pending = queue.snapshot('reports')
                self.assertEqual({r['kind'] for r in pending}, {'manual', 'scheduled', 'trial'})
                self.assertTrue(all(r['status'] == 'pending' and 'node-b' in r['message'] for r in pending))
                self.assertEqual({c.args for c in ready.call_args_list}, {('reports', version)})
                # Only the second choice is ready. Dispatch all three original requests.
                ready.return_value = self.digest, ['node-a', 'node-c']
                with store() as db:
                    db.execute("UPDATE work_requests SET due_at='2000-01-01' WHERE pid='reports'")
                queue.dispatch()
                self.assertEqual(launch.call_count, 3)
                self.assertTrue(all(c.kwargs['context']['version'] == version for c in launch.call_args_list))

    def test_removed_pilot_cannot_fall_back_to_local_execution(self):
        from app.bootstrap import cluster_placement, execution
        from app.bootstrap.operations import create_run, read_run
        with patch.dict(os.environ, WFS_CLUSTER_NODES='node-a,node-b,node-c', WFS_JOB_TASKS='reports'):
            cluster_placement.set_binding('reports', ['node-b', 'node-c'], 0)
            with patch.dict(os.environ, WFS_JOB_TASKS='another'), tempfile.TemporaryDirectory() as directory:
                script = Path(directory) / 'task.py'
                marker = Path(directory) / 'unexpected-local-run'
                script.write_text(f'from pathlib import Path\nPath({str(marker)!r}).touch()')
                run_id = create_run('reports', source='manual', execution_backend='local')
                with self.assertLogs(execution.logger, 'ERROR'):
                    self.assertEqual(execution.execute_py(script, 'reports', run_id=run_id), 1)
                self.assertIn('已限定在节点 node-b、node-c', read_run(run_id)['reason'])
                self.assertFalse(marker.exists())
                with self.assertRaisesRegex(ValueError, '尚未启用'):
                    cluster_placement.set_binding('reports', ['node-a'], 1)
                self.assertEqual(cluster_placement.set_binding('reports', ['node-c'], 1)['nodes'], ['node-c'])
                self.assertIsNone(cluster_placement.set_binding('reports', [], 2)['node'])

    def test_legacy_record_and_explicit_all_survive_cluster_resize(self):
        from app.bootstrap import cluster_placement as placement
        key = placement.PREFIX + 'reports'
        with store() as db:
            db.replace('settings', ('key', 'payload'), (key, json.dumps({'node': 'node-b', 'revision': 7})))
        with patch.dict(os.environ, WFS_CLUSTER_NODES='node-a,node-b', WFS_JOB_TASKS='reports'):
            self.assertEqual(placement.required_nodes('reports'), ['node-b'])
            all_nodes = placement.set_binding('reports', ['node-b', 'node-a', 'node-a'], 7)
            self.assertEqual(all_nodes['nodes'], ['node-a', 'node-b'])
            self.assertEqual(all_nodes['revision'], 8)
            with store() as db:
                stored = json.loads(db.execute('SELECT payload FROM settings WHERE key=?', (key,)).fetchone()[0])
            self.assertIn(stored['node'], all_nodes['nodes'])
            with patch.dict(os.environ, WFS_CLUSTER_NODES='node-a,node-b,node-c'):
                candidates = ['node-c', 'node-b', 'node-a']
                def terms():
                    job = jobs.specification(self.record, self.digest, candidates, {'cpu_percent': 50, 'memory_mb': 128},
                                             {'memory_mb': 96, 'cpu_seconds': 8, 'file_mb': 1}, 9)
                    affinity = job['spec']['template']['spec']['affinity']['nodeAffinity']
                    return [term['matchFields'][0]['values'] for term in
                            affinity['requiredDuringSchedulingIgnoredDuringExecution']['nodeSelectorTerms']]
                self.assertEqual(terms(), [['node-a'], ['node-b']])
                placement.set_binding('reports', [], 8)
                self.assertEqual(terms(), [['node-a'], ['node-b'], ['node-c']])
                placement.set_binding('reports', ['node-b', 'node-c'], 9)
            # C left the enrolled pool. Retain it or delete it, but never add it back until enrolled.
            self.assertEqual(placement.set_binding('reports', ['node-a', 'node-c'], 10)['nodes'], ['node-a', 'node-c'])
            placement.set_binding('reports', ['node-a'], 11)
            with self.assertRaisesRegex(ValueError, '已接入'):
                placement.set_binding('reports', ['node-a', 'node-c'], 12)

    def test_existing_object_checked_before_adoption(self):
        job = self.job()
        client = Mock()
        conflict = jobs.KubernetesError(409, 'jobs')
        client.call.side_effect = [conflict, job]
        self.assertEqual(jobs._ensure(client, 'jobs', job, self.record['run_id']), job)
        client.call.side_effect = [conflict, {'metadata': {'labels': {}, 'uid': 'other'}}]
        with self.assertRaisesRegex(RuntimeError, '不一致'):
            jobs._ensure(client, 'jobs', job, self.record['run_id'])

    def test_real_database_lease_rejects_stale_epoch_after_takeover(self):
        self.assertEqual(leases.renew('node-a'), 1)
        self.assertIsNone(leases.renew('node-b'))
        self.assertEqual(leases.renew('node-a'), 1)
        with patch.dict(os.environ, WFS_SCHEDULER_HA='true',
                        WFS_SCHEDULER_LEASE_OWNER='node-a', WFS_SCHEDULER_EPOCH='1'):
            with leases.dispatch_fence():
                pass
            with store() as db:
                db.replace('settings', ('key', 'payload'),
                           (leases.KEY, json.dumps(dict(owner='node-a', epoch=1, until=0))))
            self.assertEqual(leases.renew('node-c'), 2)
            with self.assertRaises(leases.LeaseLost), leases.dispatch_fence():
                self.fail('old owner acquired new lease')

    def test_running_job_survives_shutdown_and_can_be_cancelled_explicitly(self):
        running = RunningState()
        slot = running.adopt('reports', 'reporting')
        self.assertEqual(running.count(), 1)
        self.assertEqual(running.cancel_all(), [])
        self.assertFalse(running.is_cancelled(slot))
        running.cancel('reports')
        self.assertTrue(running.is_cancelled(slot))
        running.remove(slot)
        self.assertEqual(running.count(), 0)

    def test_observed_node_is_running_only_after_task_container_starts(self):
        pod = {'metadata': {'ownerReferences': [{'uid': 'job-id'}]},
               'spec': {'nodeName': 'node-b'}, 'status': {'phase': 'Pending'}}
        client = Mock()
        client.call.return_value = {'items': [pod]}
        job = {'metadata': {'uid': 'job-id'}}
        with patch('app.bootstrap.cluster_artifacts.enabled', return_value=False), \
                patch.object(jobs, 'update_run', side_effect=lambda run_id, **changes: changes):
            jobs._inspect_pod(client, job, self.record)
            self.assertEqual(self.record['execution_node'], 'node-b')
            self.assertEqual(self.record['cluster_pod_state'], 'pending')
            self.assertNotIn('cluster_started_at', self.record)

            pod['status'] = {'phase': 'Running', 'containerStatuses': [
                {'name': 'task', 'state': {'running': {'startedAt': '2030-01-01T02:03:04Z'}}},
            ]}
            jobs._inspect_pod(client, job, self.record)
            self.assertEqual(self.record['cluster_pod_state'], 'running')
            self.assertEqual(self.record['cluster_started_at'], '2030-01-01 10:03:04')

            # A short Job can already be terminal on the first poll.
            self.record.pop('cluster_started_at')
            pod['status'] = {'phase': 'Succeeded', 'containerStatuses': [
                {'name': 'task', 'state': {'terminated': {'exitCode': 0,
                    'startedAt': '2030-01-01T02:03:04Z', 'finishedAt': '2030-01-01T02:03:15Z'}}},
            ]}
            self.assertEqual(jobs._inspect_pod(client, job, self.record), 0)
            self.assertEqual(self.record['cluster_pod_state'], 'finished')
            self.assertEqual(self.record['cluster_started_at'], '2030-01-01 10:03:04')
            self.assertEqual(self.record['cluster_finished_at'], '2030-01-01 10:03:15')

    def test_retired_job_cleanup_retries_by_uid_after_an_api_outage(self):
        from app.bootstrap.operations import create_run, update_run
        rid = create_run('reports', source='manual')
        record = update_run(rid, status='success', state=0, cluster_digest=self.digest, cluster_job_uid='j1')
        key = jobs.CLEANUP_PREFIX + rid
        with store() as db:
            db.replace('settings', ('key', 'payload'), (key, '{}'))
        job = {'metadata': {'uid': 'j1', 'labels': {jobs.RUN_LABEL: rid}, 'annotations': {jobs.DIGEST_LABEL: self.digest}}}
        client = Mock()
        client.call.side_effect = [job, jobs.KubernetesError(503, 'jobs')]
        with self.assertRaises(jobs.KubernetesError):
            jobs._cleanup(client, record)
        with store() as db:
            self.assertTrue(db.execute('SELECT key FROM settings WHERE key=?', (key,)).fetchone())
        foreign = {'metadata': {'uid': 'replacement', 'labels': {}, 'annotations': {}}}
        client.call.side_effect = [job, {}, foreign]
        with patch.object(jobs, 'Client', return_value=client):
            jobs.reconcile_cleanup()
        deletes = [c for c in client.call.call_args_list if c.args[0] == 'DELETE']
        self.assertTrue(all(c.args[1] == 'jobs' and c.kwargs['body']['preconditions'] == {'uid': 'j1'} for c in deletes))
        with store() as db:
            self.assertIsNone(db.execute('SELECT key FROM settings WHERE key=?', (key,)).fetchone())

    def test_repeated_submission_uses_original_version_after_release(self):
        from app.bootstrap import execution_requests
        with patch.dict(os.environ, WFS_JOB_TASKS='reports'), patch('app.bootstrap.task_packages.task') as task:
            task.return_value = {'active_version': 'v1'}
            key = execution_requests.enqueue('reports', 'manual', {}, 'admin', use_active_version=True)
            task.return_value = {'active_version': 'v2'}
            self.assertEqual(execution_requests.enqueue('reports', 'manual', {}, 'admin', key, use_active_version=True), key)
        queued = execution_requests.snapshot('reports')
        self.assertEqual(len(queued), 1)
        self.assertEqual(json.loads(queued[0]['context'])['version'], 'v1')

    def test_peak_only_includes_remote_execution_on_the_sampled_node(self):
        from app.bootstrap.resource_peaks import _on_sampled_node
        record = {'cluster_job': 'wfs-example', 'process_id': None}
        with patch.dict(os.environ, WFS_ARTIFACT_NODE='b'):
            self.assertFalse(_on_sampled_node(record))
            self.assertFalse(_on_sampled_node(dict(record, execution_node='a')))
            self.assertTrue(_on_sampled_node(dict(record, execution_node='b')))
