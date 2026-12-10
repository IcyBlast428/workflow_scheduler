"""Report physical release and output replicas in the isolated local demo."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import urlsplit
import uuid

import requests

from local_k3s import check_owned, names

CONFIG = '/api/admin/gitlab-updates/configuration'
PACKAGES = '/api/taskinfo/packages'
GITLAB = PACKAGES + '/gitlab'
ARTIFACTS = '/api/taskinfo/artifacts'
SOURCE_URL = 'https://demo-gitlab.wfs-demo.svc.cluster.local:9443'
TASK_ROOT = 'jobs/demo/'
DEFAULT_STATE = Path(__file__).resolve().parents[2] / 'data' / 'cluster-demo'
RELEASE_ON_DISK = """
import os, sys
from pathlib import Path
from app.bootstrap.cluster_bundle import verify_cached
checksum = sys.argv[1]
print('verified' if verify_cached(Path(os.environ['WFS_CLUSTER_CACHE']) / checksum, checksum) else 'missing')
"""
ARTIFACT_ON_DISK = """
import hashlib, json, os, sys
from pathlib import Path
from app.bootstrap.cluster_artifacts import _safe_file
origin = Path(os.environ['WFS_ARTIFACT_ROOT']) / 'blobs'
with _safe_file(origin, sys.argv[1]) as stream:
    print(hashlib.file_digest(stream, 'sha256').hexdigest())
"""
MANIFEST = """
import json, sys
from app.bootstrap.cluster_artifacts import record
print(json.dumps(record(sys.argv[1])))
"""


def wait_for(description, check, seconds=120, delay=2):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(delay)
    raise RuntimeError(description)


class Demo:
    def __init__(self, state):
        config = json.loads((state / 'cluster.json').read_text(encoding='utf-8-sig'))
        self.server = config['server']
        self.namespace = config['namespace']
        self.url = config['url'].rstrip('/')
        endpoint = urlsplit(self.url)
        if (self.namespace != 'wfs-demo' or endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1'
                or not endpoint.port or endpoint.username or endpoint.password or endpoint.path
                or endpoint.fragment or endpoint.query):
            raise ValueError('Use the isolated loopback demo state.')
        network, self.nodes = names(self.server)
        check_owned(network, network, ours=True)
        for node in self.nodes:
            check_owned(node, network, container=True, ours=True)
        self.auth = json.loads((state / 'login.json').read_text(encoding='utf-8-sig'))
        self.http = requests.Session()
        self.http.trust_env = False
        self.http.headers['Origin'] = self.url

    def api(self, route, *, method='GET', params=None, body=None):
        response = self.http.request(method, self.url + route, params=params, json=body,
                                     timeout=(5, 65), allow_redirects=False)
        try:
            payload = response.json()
        except ValueError:
            raise RuntimeError(f'{method} {route} returned HTTP {response.status_code}.') from None
        if not response.ok or payload.get('code') != 20000:
            raise RuntimeError(f"{method} {route}: {payload.get('message') or response.status_code}")
        return payload['data']

    def login(self):
        session = self.api('/api/user/login', method='POST', body=self.auth)
        self.http.headers['X-CSRF-Token'] = session['csrf_token']

    def ready(self):
        try:
            return self.api('/api/user/ready').get('ready')
        except (RuntimeError, requests.RequestException):
            return False

    def kube(self, *args, optional=False):
        result = subprocess.run(['docker', 'exec', self.server, 'kubectl', '-n', self.namespace, *args],
                                capture_output=True, timeout=45)
        if result.returncode and not optional:
            raise RuntimeError(f'Demo Kubernetes command {args[0]} failed.')
        return result.stdout.decode('utf-8').strip() if result.returncode == 0 else ''

    def pods(self, label):
        result = json.loads(self.kube('get', 'pods', '-l', 'app=' + label, '-o', 'json'))
        return {item['spec']['nodeName']: item['metadata']['name'] for item in result['items']
                if item['status'].get('phase') == 'Running' and not item['metadata'].get('deletionTimestamp')}

    def managed(self, folder):
        return next((item for item in self.api(PACKAGES)['tasks']
                     if item.get('group_name') == 'demo' and item.get('folder_name') == folder), None)

    def configure(self):
        settings = self.api(CONFIG)
        if settings['enabled'] and settings['url'] != SOURCE_URL:
            raise RuntimeError('The demo is configured for a different GitLab source.')
        if not settings['enabled']:
            secret = self.kube('get', 'secret', 'wfs-demo-source', '-o', 'jsonpath={.data.WFS_DEMO_SOURCE_TOKEN}')
            data = dict(revision=settings['revision'], enabled=True, url=SOURCE_URL,
                        project='workflow/demo-tasks', target='main', token=base64.b64decode(secret).decode(),
                        ca_bundle='/http-ca/ca.crt', task_roots=['jobs'], shared_paths=['app/common'], interval=60)
            self.api(CONFIG, method='POST', body=data)
        self.api('/api/admin/gitlab-updates/scan', method='POST', body={})

        def candidates():
            changes = self.api(GITLAB)
            return changes['items'] if changes['complete'] else None

        return wait_for('GitLab task inventory did not become ready.', candidates)

    def publish_smoke(self, changes):
        task = self.managed('smoke_report')
        if task and task.get('active_version'):
            return task['pid']
        smoke = next((item for item in changes if item['path'] == TASK_ROOT + 'smoke_report'), None)
        if not smoke or smoke.get('blocked'):
            raise RuntimeError('The isolated smoke task is unavailable for publication.')
        pid = smoke['pid']
        overview = self.api(PACKAGES, params={'pid': pid})
        release = next((item for item in overview['versions'] if item.get('git_source', {}).get('sha') == smoke['sha']), None)
        if not release:
            release = self.api(GITLAB, method='POST', body={'action': 'stage', 'id': smoke['id'],
                'configuration': {'task_name': '验收 · 三节点报表', 'main_file': smoke['main_file']}})
        version = release['version']
        if release['status'] in ('staged', 'failed'):
            self.api(PACKAGES + '/action', method='POST', body={'action': 'prepare', 'pid': pid,
                'version': version, 'main_file': smoke['main_file']})

        def prepared():
            value = self.api(PACKAGES + '/preview', params={'pid': pid, 'version': version})['release']
            if value['status'] == 'failed':
                raise RuntimeError(f"Demo dependency preparation failed: {value.get('prepare_error', '')}")
            return value['status'] in ('ready', 'applied')

        wait_for('Demo dependency preparation did not finish.', prepared)
        task = self.api(PACKAGES, params={'pid': pid})['task']
        if (task.get('cluster_release') or {}).get('state') != 'waiting':
            self.api(PACKAGES + '/action', method='POST', body={'action': 'publish', 'pid': pid,
                'version': version, 'revision': task['revision'], 'reason': '本机三节点验收'})
        wait_for('Published version did not become active.', lambda:
                 self.api(PACKAGES, params={'pid': pid})['task']['active_version'] == version)
        return pid

    def verify(self, pid, run_id=None):
        task = self.api(PACKAGES, params={'pid': pid})['task']
        release = task.get('cluster_release') or {}
        active = task.get('active_version')
        digest = (release.get('versions') or {}).get(active)
        if not digest or not re.fullmatch(r'[a-f0-9]{64}', digest):
            return {'task': task['task_name'], 'version': active, 'status': '尚无集群活动版本'}
        if not run_id:
            history = self.api('/api/taskinfo/runs', params={'pid': pid})
            run_id = next((value['run_id'] for value in history if value['status'] == 'success'), None)
        manifest = {}
        if run_id:
            if not re.fullmatch(r'[a-f0-9]{32}', run_id):
                raise ValueError('Invalid execution ID.')
            for pod in self.pods('wfs-control').values():
                response = self.kube('exec', pod, '-c', 'control', '--', 'python', '-c', MANIFEST, run_id, optional=True)
                if response:
                    manifest = json.loads(response.splitlines()[-1]) or {}
                    break
            if manifest and manifest['pid'] != pid:
                raise ValueError('Execution ID belongs to a different demo task.')
        files = manifest.get('files') or {}
        agents = self.pods('wfs-agent')
        rows = []
        for node in self.nodes:
            pod = agents.get(node)
            verified = bool(pod and self.kube('exec', pod, '-c', 'releases', '--', 'python', '-c',
                            RELEASE_ON_DISK, digest, optional=True).splitlines()[-1:] == ['verified'])
            copies = {}
            for path, metadata in files.items():
                checksum = metadata['sha256']
                if not re.fullmatch(r'[a-f0-9]{64}', checksum):
                    raise ValueError('Invalid artifact digest in manifest.')
                output = self.kube('exec', pod, '-c', 'copy', '--', 'python', '-c', ARTIFACT_ON_DISK, checksum,
                                   optional=True) if pod else ''
                copies[path] = checksum if output.splitlines()[-1:] == [checksum] else None
            rows.append(dict(node=node, version_verified=verified, artifacts=copies))
        return dict(task=task['task_name'], version=active, version_digest=digest, run_id=run_id,
                    execution_node=manifest.get('origin'), nodes=rows)

    def smoke(self):
        candidates = self.configure()
        pid = self.publish_smoke(candidates)
        task = self.api(PACKAGES, params={'pid': pid})['task']
        wait_for('Three nodes did not verify the smoke release.', lambda:
                 self.api(PACKAGES, params={'pid': pid})['task']['cluster_release']['ready_count'] == 3)
        run = self.api('/api/taskinfo/call_task', method='POST', params={'pid': pid},
                       body={'request_id': uuid.uuid4().hex})
        run_id = run['run_id']
        print(f'Smoke task {pid}, execution {run_id}.', file=sys.stderr, flush=True)

        def completed():
            result = self.api('/api/taskinfo/run', params={'run_id': run_id})['record']
            if result['status'] in ('running', 'queued'):
                return False
            if result['status'] != 'success':
                raise RuntimeError(f"Smoke run {result['status']}: {result.get('reason', '')}")
            if result.get('execution_backend') != 'kubernetes' or result.get('code_version', {}).get('task_release') != task['active_version']:
                raise RuntimeError('Smoke run did not execute the active Kubernetes version.')
            return True

        wait_for('The smoke task did not complete.', completed)
        artifacts = wait_for('Three artifact replicas did not become ready.', lambda: self.complete_artifacts(run_id))
        files = {entry['path'] for entry in artifacts['entries'] if entry['type'] == 'file'}
        expected = {'report.csv', 'summary.json'}
        if files != expected:
            raise RuntimeError('Unexpected smoke output files.')
        report = self.verify(pid, run_id)
        for name in expected:
            response = self.http.get(self.url + '/api/taskinfo/artifact-download',
                                     params={'run_id': run_id, 'file': name}, timeout=20, allow_redirects=False)
            response.raise_for_status()
            checksum = hashlib.sha256(response.content).hexdigest()
            for node in report['nodes']:
                if not node['version_verified'] or node['artifacts'].get(name) != checksum:
                    raise RuntimeError('Downloaded output differs from a node copy.')
        pending = self.api(GITLAB)['items']
        if not any(task['path'] == TASK_ROOT + 'daily_report' and task['kind'] == 'new' for task in pending):
            raise RuntimeError('The primary demo task is no longer waiting for its first publication.')
        return report

    def complete_artifacts(self, run_id):
        info = self.api(ARTIFACTS, params={'run_id': run_id})
        return info if info.get('replicas') == info.get('replica_target') == 3 else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', type=Path, default=DEFAULT_STATE)
    parser.add_argument('--task', choices=('daily_report', 'smoke_report'), default='daily_report')
    parser.add_argument('--run-id')
    parser.add_argument('--prepare', action='store_true', help='Configure the isolated demo source and scan.')
    parser.add_argument('--smoke', action='store_true', help='Publish and execute only the isolated smoke task.')
    args = parser.parse_args()
    try:
        demo = Demo(args.state_dir)
        wait_for('Demo HTTP endpoint did not become ready.', demo.ready)
        demo.login()
        if args.smoke:
            output = demo.smoke()
        elif args.prepare:
            output = {'pending': [item['path'] for item in demo.configure()]}
        else:
            task = demo.managed(args.task)
            output = demo.verify(task['pid'], args.run_id) if task else {'task': args.task, 'status': '等待首次投产'}
        print(json.dumps(output, ensure_ascii=False, indent=2))
    except (KeyError, OSError, RuntimeError, ValueError, requests.RequestException) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
