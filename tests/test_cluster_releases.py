"""Two HTTPS nodes activate once; a third node catches up after being offline."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from flask import Flask, request, send_file
from werkzeug.serving import make_server
from test_cluster_artifacts import certificates
import test_local_integration  # isolated PostgreSQL, auth and data root
from app import create_app
from app.api.cluster_releases import blueprint
from app.bootstrap import admission, cluster_bundle, cluster_releases, task_packages as packages
from app.extensions import scheduler
from scripts.cluster_node import Node
from test_task_packages import archive


class ClusterReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.registry = self.root / 'registry'
        self.registry.mkdir()
        api = Flask('cluster')
        api.register_blueprint(blueprint)

        @api.route('/packages/<checksum>/release.zip', methods=['PUT', 'GET'])
        def registry(checksum):
            if request.headers.get('DEPLOY-TOKEN') != 'registry-test':
                return '', 403
            path = self.registry / checksum
            if request.method == 'PUT':
                if path.exists():
                    return '', 409
                path.write_bytes(request.get_data())
                return '', 201
            return send_file(path) if path.exists() else ('', 404)

        ca, cert, key = certificates(self.root)
        server = make_server('127.0.0.1', 0, api, ssl_context=(cert, key), threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        url = f'https://127.0.0.1:{server.server_port}'
        self.tokens = {n: n * 32 for n in 'abc'}
        env = patch.dict(os.environ, {
            'WFS_CLUSTER_NODES': 'a,b,c', 'WFS_CLUSTER_CONTROL_URL': url,
            'WFS_CLUSTER_RELEASE_BASE_URL': url + '/packages', 'WFS_CLUSTER_CA': ca,
            'WFS_CLUSTER_REGISTRY_TOKEN': 'registry-test', 'WFS_CLUSTER_RUNTIME_ID': 'sha256:' + '3' * 64,
            'WFS_CLUSTER_NODE_TOKENS': json.dumps(self.tokens),
            'WFS_TASK_RELEASE_DIR': str(self.root / 'packages'), 'WFS_SCHEDULER_CONTROL_URL': ''})
        env.start()
        self.addCleanup(env.stop)
        self.agents = {}
        for name in 'abc':
            with patch.dict(os.environ, {'WFS_CLUSTER_NODE_NAME': name, 'WFS_CLUSTER_NODE_TOKEN': self.tokens[name],
                                        'WFS_CLUSTER_CACHE': str(self.root / name)}):
                agent = Node()
                self.agents[name] = agent
                self.addCleanup(agent.http.close)
        self.web = create_app().test_client()
        login = self.web.post('/api/user/login', json={'username': 'admin', 'password': 'test-password'})
        self.headers = {'X-CSRF-Token': login.json['data']['csrf_token']}

    def prepare(self, script, pid=None, files=None):
        fields = {'pid': pid} if pid else {'task_name': 'Demo', 'group_name': 'demo', 'folder_name': 'cluster'}
        data = packages.stage(archive({'main.py': script, **(files or {})}), fields, 'admin')
        packages.prepare(data['pid'], data['version'], 'main.py')
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            record = packages.release(data['pid'], data['version'])
            if record['status'] != 'preparing':
                self.assertEqual(record['status'], 'ready', record['message'])
                return record
            time.sleep(.05)
        self.fail('Preparation did not finish')

    def submit(self, data, action='publish', revision=None):
        pid = data['pid']
        result = self.web.post('/api/taskinfo/packages/action', headers=self.headers,
                               json={'action': action, 'pid': pid, 'version': data['version'],
                                     'revision': revision or packages.task(pid)['revision']})
        self.assertEqual(result.status_code, 200, result.json)
        return result.json['data']

    def test_quorum_recovery_and_rollback(self):
        first = self.prepare('print("release-one")')
        pid = first['pid']
        revision = packages.task(pid)['revision']
        intent = self.submit(first)
        duplicate = self.submit(first, revision=revision)
        self.assertEqual(duplicate['revision'], intent['revision'])
        self.assertFalse(intent['active_version'])
        self.assertEqual(self.web.get('/internal/cluster/releases/catalog').status_code, 403)
        self.assertTrue(self.agents['a'].sync())
        cluster_releases.reconcile()
        self.assertFalse(packages.task(pid)['active_version'])
        self.assertTrue(self.agents['b'].sync())
        # Simulate failover with DB + registry retained and no local release tree.
        local_root = packages.release_dir(pid, first['version'])
        local_root.rename(local_root.with_name(local_root.name + '-original'))
        with patch.dict(os.environ, {'WFS_CLUSTER_CACHE': str(self.root / 'b')}):
            cluster_releases.reconcile()
            cluster_releases.reconcile()
        self.assertEqual(packages.task(pid)['active_version'], first['version'])
        self.assertEqual(cluster_releases.ready_nodes(pid, first['version'])[1], ['a', 'b'])
        second = self.prepare('print("release-two")', pid)
        self.submit(second)
        self.assertTrue(self.agents['a'].sync())
        self.assertTrue(self.agents['b'].sync())
        cluster_releases.reconcile()
        self.assertEqual(packages.task(pid)['active_version'], second['version'])
        # An old queued run keeps the exact release addressable after deployment.
        from types import SimpleNamespace
        from app.bootstrap.execution_requests import enqueue_scheduled
        from app.bootstrap.timebase import business_now
        old_job = SimpleNamespace(args=[str(local_root/'code/main.py'), pid], kwargs={}, misfire_grace_time=900)
        ticket = enqueue_scheduled(old_job, business_now())
        self.assertIn(first['version'], {r['version'] for r in cluster_releases.catalog()})
        with admission.store() as db:
            db.execute('UPDATE work_requests SET status=? WHERE id=?', ('cancelled', ticket))
        # C comes online only now, after two releases.
        self.assertTrue(self.agents['c'].sync())
        self.assertFalse((self.root / 'c' / first['cluster_bundle']).exists())
        cache = self.root / 'c' / second['cluster_bundle']
        self.assertTrue(cluster_bundle.verify_cached(cache, second['cluster_bundle']))
        output = subprocess.check_output([cluster_bundle._interpreter(cache), cache / 'code' / 'main.py'], text=True)
        self.assertEqual(output.strip(), 'release-two')
        self.submit(first, 'rollback')
        cluster_releases.reconcile()
        self.assertEqual(packages.task(pid)['active_version'], second['version'])
        self.assertTrue(self.agents['b'].sync())
        self.assertTrue(self.agents['c'].sync())
        cluster_releases.reconcile()
        final = packages.task(pid)
        self.assertEqual(final['active_version'], first['version'])
        self.assertEqual(final['cluster_release']['generation'], 3)
        self.assertEqual(final['cluster_release']['state'], 'active')
        if scheduler.get_job(pid):
            scheduler.remove_job(pid)

    def test_migration_previews_then_registers_existing_release_without_republishing(self):
        with patch.dict(os.environ, {'WFS_CLUSTER_NODES': ''}):
            release = self.prepare('print("existing")')
            before = self.submit(release)
        pid, version = release['pid'], release['version']
        self.assertFalse(any(self.registry.iterdir()))
        self.assertEqual(cluster_releases.catalog(), [])
        preview, = cluster_releases.adopt(pid)
        self.assertEqual(preview['state'], 'verified')
        self.assertFalse(any(self.registry.iterdir()))
        self.assertNotIn('cluster_bundle', packages.release(pid, version))
        first = cluster_releases.adopt(pid, apply=True)
        self.assertEqual(first[0]['digest'], preview['digest'])
        self.assertEqual(cluster_releases.adopt(pid, apply=True), first)
        self.assertTrue(self.agents['c'].sync())
        self.assertEqual(cluster_releases.ready_nodes(pid, version), (preview['digest'], ['c']))
        after = packages.task(pid)
        self.assertEqual(after, before)
        self.assertNotIn('cluster_release', after)
        captured = self.root/'unavailable-original'
        packages.release_dir(pid, version).rename(captured)
        with patch.dict(os.environ, {'WFS_CLUSTER_CACHE': str(self.root/'c')}):
            packages.recover()
        self.assertTrue((packages.release_dir(pid, version)/'code/main.py').is_file())
        if scheduler.get_job(pid):
            scheduler.remove_job(pid)

    def test_stale_session_and_expired_heartbeat_do_not_count(self):
        url = '/internal/cluster/releases/heartbeat'
        headers = {'X-WFS-Node': 'a', 'Authorization': 'Bearer ' + self.tokens['a']}
        self.assertEqual(self.web.post(url, headers={**headers, 'X-WFS-Node': 'b'},
                                       json={'register': True}).status_code, 403)
        first = self.web.post(url, headers=headers, json={'register': True}).json['session']
        second = self.web.post(url, headers=headers, json={'register': True}).json['session']
        checksum = '1' * 64
        ready = [{'generation': 2, 'digest': checksum}]
        self.assertEqual(self.web.post(url, headers=headers, json={'session': first, 'ready': ready}).status_code, 409)
        self.assertEqual(self.web.post(url, headers=headers, json={'session': second, 'ready': ready}).status_code, 200)
        self.assertEqual(cluster_releases._ready(checksum, 1), [])
        self.assertEqual(cluster_releases._ready(checksum, 2), ['a'])
        with admission.store() as db:
            db.replace('settings', ('key', 'payload'), ('cluster-node:a', json.dumps({'session': second, 'ready': ready, 'at': 0})))
        self.assertEqual(cluster_releases._ready(checksum, 2), [])

    def test_corrupt_package_never_announces_ready_and_recovers(self):
        version = self.prepare('print("intact")')
        self.submit(version)
        checksum = version['cluster_bundle']
        archive = self.registry / checksum
        original = archive.read_bytes()
        archive.write_bytes(b'interrupted transfer')
        self.assertFalse(self.agents['a'].sync())
        self.assertEqual(cluster_releases._ready(checksum), [])
        archive.write_bytes(original)
        self.assertTrue(self.agents['a'].sync())
        root = self.root / 'a' / checksum
        (root / 'code' / 'main.py').write_text('unexpected change', encoding='utf-8')
        self.assertFalse(cluster_bundle.verify_cached(root, checksum))
        self.agents['a'].verified.clear()  # periodic full-disk scrub
        self.assertTrue(self.agents['a'].sync())
        self.assertTrue(cluster_bundle.verify_cached(root, checksum))
        self.assertTrue(self.agents['b'].sync())
        with patch.dict(os.environ, {'WFS_TASK_PUBLISHERS': 'different-maintainer'}):
            cluster_releases.reconcile()
        task = packages.task(version['pid'])
        self.assertFalse(task['active_version'])
        self.assertEqual(task['cluster_release']['state'], 'blocked')

    def test_unpublished_trial_installs_offline_wheel_and_keeps_release_inactive(self):
        from app.bootstrap.execution_requests import enqueue
        wheel = {
            'trial_example/__init__.py': 'result = 42',
            'trial_example-1.0.dist-info/METADATA': 'Metadata-Version: 2.1\nName: trial-example\nVersion: 1.0\n',
            'trial_example-1.0.dist-info/WHEEL': 'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n',
        }
        index = 'trial_example-1.0.dist-info/RECORD'
        wheel[index] = ''.join(path + ',,\n' for path in [*wheel, index])
        release = self.prepare('from trial_example import result\nprint(result)', files={
            'requirements.txt': 'trial-example==1.0\n',
            'wheels/trial_example-1.0-py3-none-any.whl': archive(wheel)})
        pid, version, checksum = release['pid'], release['version'], release['cluster_bundle']
        self.assertFalse(cluster_releases.catalog())
        enqueue(pid, 'trial', {'version': version}, 'admin')
        self.assertTrue(self.agents['a'].sync())
        self.assertEqual(cluster_releases.ready_nodes(pid, version), (checksum, ['a']))
        cluster_releases.reconcile()
        self.assertFalse(packages.task(pid).get('active_version'))
        cache = self.root / 'a' / checksum
        result = subprocess.check_output([cluster_bundle._interpreter(cache), '-B', cache / 'code/main.py'], text=True)
        self.assertEqual(result.strip(), '42')
        extra = cache / 'code/untracked.py'
        extra.touch()
        self.assertFalse(cluster_bundle.verify_cached(cache, checksum))
        extra.unlink()
        self.assertTrue(cluster_bundle.verify_cached(cache, checksum))
        (cache / 'environment/untracked.py').touch()
        self.assertFalse(cluster_bundle.verify_cached(cache, checksum))
