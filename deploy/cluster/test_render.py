"""Offline deployment topology checks; no cluster or production secrets required."""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from render import render


class ClusterManifests(unittest.TestCase):
    def setUp(self):
        self.site = json.loads(Path(__file__).with_name('site.example.json').read_text(encoding='utf-8'))
        self.manifest = render(self.site)
        self.resources = {(r['kind'], r['metadata']['name']): r for r in self.manifest['items']}

    def test_service_targets_only_ready_control_candidates(self):
        service = self.resources['Service', 'wfs-control']['spec']
        self.assertFalse(service.get('publishNotReadyAddresses'))
        for alias, node in self.site['nodes'].items():
            control = self.resources['DaemonSet', 'wfs-control-' + alias]['spec']['template']
            self.assertEqual(control['metadata']['labels']['app'], service['selector']['app'])
            pin = control['spec']['affinity']['nodeAffinity']['requiredDuringSchedulingIgnoredDuringExecution']
            self.assertEqual(pin['nodeSelectorTerms'][0]['matchFields'][0]['values'], [node])
            container = control['spec']['containers'][0]
            self.assertEqual(container['readinessProbe']['httpGet']['path'], '/api/user/ready')
            env = {e['name']:e['value'] for e in container['env']}
            self.assertEqual(env['WFS_JOB_IMAGE'], self.site['image'])
            self.assertEqual('sha256:' + self.site['image'].split('sha256:')[1], env['WFS_CLUSTER_RUNTIME_ID'])
            self.assertEqual(env['WFS_JOB_DATA_HOST'], env['WFS_DATA_DIR'])
            self.assertEqual(env['WFS_JOB_CACHE_HOST'], env['WFS_CLUSTER_CACHE'])

    def test_all_nodes_use_root_with_matching_local_paths(self):
        paths = {'data': '/data/wfs/data', 'cache': '/data/wfs/jobs',
                 'artifacts': '/data/wfs/artifacts', 'logs': '/data/wfs/logs'}
        for alias in self.site['nodes']:
            for role in ('control', 'agent'):
                spec = self.resources['DaemonSet', f'wfs-{role}-{alias}']['spec']['template']['spec']
                self.assertEqual(spec['securityContext']['runAsUser'], 0)
                self.assertEqual(spec['securityContext']['runAsGroup'], 0)
                disks = {v['name']: v['hostPath']['path'] for v in spec['volumes'] if 'hostPath' in v}
                self.assertEqual({name: disks[name] for name in paths}, paths)
                for container in spec['containers']:
                    self.assertFalse(container['securityContext']['allowPrivilegeEscalation'])
            controller = self.resources['DaemonSet', f'wfs-control-{alias}']['spec']['template']['spec']['containers'][0]
            env = {v['name']: v['value'] for v in controller['env']}
            self.assertEqual(env['WFS_CLUSTER_CACHE'], paths['cache'])
            self.assertEqual(env['WFS_JOB_CACHE_HOST'], paths['cache'])

    def test_node_credentials_and_peer_discovery(self):
        self.assertFalse(self.resources['ServiceAccount', 'wfs-task']['automountServiceAccountToken'])
        for alias in self.site['nodes']:
            spec = self.resources['DaemonSet', 'wfs-agent-' + alias]['spec']['template']['spec']
            containers = {c['name']: c for c in spec['containers']}
            self.assertFalse(spec['automountServiceAccountToken'])
            refs = {e['name']:e['valueFrom']['secretKeyRef']['name'] for e in containers['releases']['env'] if 'valueFrom' in e}
            self.assertEqual(refs, {'WFS_CLUSTER_NODE_TOKEN': 'wfs-node-' + alias, 'WFS_CLUSTER_REGISTRY_TOKEN': 'wfs-registry-reader'})
            volume_names = {v['name'] for v in spec['volumes']}
            for container in containers.values():
                self.assertTrue(all(m['name'] in volume_names for m in container['volumeMounts']))
            self.assertFalse(any(m['name'] == 'tls' for m in containers['releases']['volumeMounts']))
            values = {v['name']:v['value'] for v in containers['files']['env']}
            logs = next(m for m in containers['files']['volumeMounts'] if m['name'] == 'run-logs')
            self.assertEqual(logs['mountPath'], values['WFS_NODE_RUN_LOGS'])
            self.assertTrue(logs['readOnly'])
            self.assertEqual(containers['files']['envFrom'], [{'secretRef': {'name': 'wfs-database'}}])
            peers = json.loads(values['WFS_ARTIFACT_PEERS'])
            for other, node in self.site['nodes'].items():
                self.assertIn('https://wfs-files-' + other + '.', peers[node])
                self.assertEqual(self.resources['Service', 'wfs-files-' + other]['spec']['selector']['wfs-node'], other)

    def test_enrolled_nodes_drive_controllers_agents_and_peers(self):
        for names in (['batch', 'gpu'], ['a', 'b', 'c', 'gpu']):
            nodes = {alias: 'worker-' + alias for alias in names}
            items = render({**self.site, 'nodes': nodes})['items']
            controllers = [item for item in items if item['kind'] == 'DaemonSet'
                           and item['metadata']['name'].startswith('wfs-control-')]
            self.assertEqual({item['metadata']['name'] for item in controllers}, {'wfs-control-' + a for a in names})
            for item in controllers:
                container = item['spec']['template']['spec']['containers'][0]
                env = {entry['name']: entry['value'] for entry in container['env']}
                self.assertEqual(env['WFS_CLUSTER_NODES'].split(','), list(nodes.values()))
                self.assertEqual(set(json.loads(env['WFS_ARTIFACT_PEERS'])), set(nodes.values()))
            self.assertEqual({item['metadata']['name'] for item in items if item['kind'] == 'DaemonSet'},
                             {f'wfs-{role}-{alias}' for role in ('control', 'agent') for alias in names})

    def test_invalid_topology_pins_and_image_rejected(self):
        for override in ({'image': 'app:latest'}, {'pinned_tasks': {'demo':'missing'}},
                         {'nodes': {'a':'same','b':'same','c':'other'}}, {'nodes': {'a': 'solo'}},
                         {'nodes': {'a': 'first', 'bad/name': 'second'}}, {'release_registry':'http://example.org'}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                render({**copy.deepcopy(self.site), **override})

    @unittest.skipUnless(shutil.which('kubectl'), 'kubectl not installed')
    def test_kubectl_can_parse_entire_manifest_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'resources.json').write_text(json.dumps(self.manifest), encoding='utf-8')
            (root/'kustomization.yaml').write_text('resources:\n- resources.json\n', encoding='utf-8')
            result = subprocess.run(['kubectl', 'kustomize', str(root)], capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
            self.assertEqual(result.stdout.decode().count('kind: DaemonSet'), 6)


if __name__ == '__main__':
    unittest.main()
