"""Start an isolated, persistent three-node browser demo on the owned Docker/K3s fixture."""

import argparse
import base64
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from accept_control import TEST_SERVE
from local_k3s import DEMO_NODE_PORT, check_owned, docker, names
from render import environment, mount, render
from scripts.cluster_accept_fixture import DB_LOOPBACK
from app.bootstrap.gitlab_tasks import generated_task_id

NAMESPACE = 'wfs-demo'
POSTGRES = 'docker.io/library/postgres:18.1'
FIXTURE = 'demo-gitlab'
DB = 'demo-db'
STATE_DIR = ROOT / 'data' / 'cluster-demo'
DEMO_PROJECT = 'workflow/demo-tasks'


def dns(service):
    return f'{service}.{NAMESPACE}.svc.cluster.local'


def source_url():
    return f'https://{dns(FIXTURE)}:9443'


def tls_bundle(hosts):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = datetime.now(timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'WFS local demo CA')])
    ca_ski = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())

    def builder(name, key):
        return (x509.CertificateBuilder().subject_name(name).issuer_name(ca_name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=365)))

    ca = (builder(ca_name, ca_key).add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(ca_ski, critical=False)
          .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True)
          .sign(ca_key, hashes.SHA256()))
    result = {}
    pem = serialization.Encoding.PEM
    for host in hosts:
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
        usages = [ExtendedKeyUsageOID.SERVER_AUTH]
        if host != dns(FIXTURE):
            usages.append(ExtendedKeyUsageOID.CLIENT_AUTH)
        leaf = (builder(name, key).add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_ski), critical=False)
                .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
                .add_extension(x509.ExtendedKeyUsage(usages), critical=False)
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
                .sign(ca_key, hashes.SHA256()))
        result[host] = {'tls.crt': leaf.public_bytes(pem).decode(), 'ca.crt': ca.public_bytes(pem).decode(),
                        'tls.key': key.private_bytes(pem, serialization.PrivateFormat.PKCS8,
                                                     serialization.NoEncryption()).decode()}
    return result


def ensure_postgres(server):
    present = subprocess.run(['docker', 'exec', server, 'crictl', 'inspecti', POSTGRES], capture_output=True)
    if present.returncode == 0:
        return
    with tempfile.TemporaryFile() as archive:
        subprocess.run(['docker', 'save', POSTGRES], stdout=archive, check=True, timeout=180)
        archive.seek(0)
        docker('exec', '-i', server, 'ctr', '-n', 'k8s.io', 'images', 'import', '--digests', '-', stdin=archive)
    docker('exec', server, 'crictl', 'inspecti', POSTGRES)


def save_json(path, value):
    temp = path.with_suffix('.tmp')
    with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    os.replace(temp, path)


class Demo:
    def __init__(self, server, image, site_dir, web_port):
        self.server, self.image, self.site_dir, self.web_port = server, image, site_dir, web_port
        self.network, self.nodes = names(server)
        self.site_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.registry = f'{source_url()}/api/v4/projects/{DEMO_PROJECT}/packages/generic/wfs-release'
        self.labels = {'wfs.purpose': 'cluster-demo', 'wfs.fixture': self.network}
        check_owned(self.network, self.network, ours=True)
        for node in self.nodes:
            check_owned(node, self.network, container=True, ours=True)

    def k(self, *args, body=None, timeout=150):
        payload = json.dumps(body).encode() if body is not None else None
        result = subprocess.run(['docker', 'exec', '-i', self.server, 'kubectl', '-n', NAMESPACE, *args],
                                input=payload, capture_output=True, timeout=timeout)
        if result.returncode:
            raise RuntimeError('kubectl ' + ' '.join(args[:2]) + ': ' + result.stderr.decode(errors='replace')[-1600:])
        return result.stdout

    def resource(self, kind, name, *, api='v1', **fields):
        return {'apiVersion': api, 'kind': kind,
                'metadata': {'name': name, 'namespace': NAMESPACE, 'labels': self.labels}, **fields}

    def apply(self, *items):
        self.k('apply', '--server-side', '--field-manager=wfs-local-demo', '-f', '-',
               body={'apiVersion': 'v1', 'kind': 'List', 'items': list(items)})

    def secret(self, name, values):
        data = {key: base64.b64encode(value.encode()).decode() for key, value in values.items()}
        return self.resource('Secret', name, data=data)

    def existing(self, kind, name):
        data = self.k('get', kind, name, '-o', 'json', '--ignore-not-found')
        return json.loads(data) if data else None

    def private_values(self, name, values):
        old = self.existing('secret', name)
        if old:
            return {key: base64.b64decode(value).decode() for key, value in old['data'].items()}
        self.apply(self.secret(name, values))
        return values

    def namespace(self):
        old = self.existing('namespace', NAMESPACE)
        if old:
            if any(old['metadata'].get('labels', {}).get(key) != val for key, val in self.labels.items()):
                raise RuntimeError('Refusing to use a namespace outside this demo.')
            return
        self.apply({'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': NAMESPACE, 'labels': self.labels}})

    def db_sidecar(self):
        return {'name': 'test-database', 'image': self.image, 'imagePullPolicy': 'IfNotPresent',
                'command': ['python', '/fixture/loopback.py', dns(DB)],
                'volumeMounts': [mount('demo-fixture', '/fixture', True)]}

    def db(self):
        environment_db = {'WFS_ENV': 'development', 'WFS_STATE_BACKEND': 'gauss',
                          'WFS_POSTGRES_TEST': 'true', 'WFS_DB_DRIVER': 'psycopg',
                          'WFS_DB_ID': 'wfstest_wfs', 'WFS_DB_CONFIG_FILE': '/fixture/db.ini',
                          'WFS_DB_PASSWORD': secrets.token_urlsafe(32)}
        self.private_values('wfs-database', environment_db)
        selector = {'app': DB}
        config = self.resource('ConfigMap', 'demo-fixture', data={
            'serve.py': TEST_SERVE, 'loopback.py': DB_LOOPBACK,
            'db.ini': '[gauss_wfstest_wfs]\nuser=wfstest\nhost=127.0.0.1\nport=15432\npassword=\n',
        })
        volume = {'name': 'db-data', 'hostPath': {'path': '/data/wfs/demo-db', 'type': 'DirectoryOrCreate'}}
        database = self.resource('StatefulSet', DB, api='apps/v1', spec={
            'serviceName': DB, 'replicas': 1, 'selector': {'matchLabels': selector},
            'template': {'metadata': {'labels': selector}, 'spec': {
                'nodeName': self.server, 'automountServiceAccountToken': False, 'volumes': [volume],
                'containers': [{'name': 'postgres', 'image': POSTGRES, 'imagePullPolicy': 'IfNotPresent',
                                'env': [*environment({'POSTGRES_DB': 'wfstest', 'POSTGRES_USER': 'wfstest'}),
                                        {'name': 'POSTGRES_PASSWORD', 'valueFrom': {'secretKeyRef': {
                                            'name': 'wfs-database', 'key': 'WFS_DB_PASSWORD'}}}],
                                'ports': [{'containerPort': 5432, 'name': 'pg'}],
                                'readinessProbe': {'exec': {'command': ['pg_isready', '-h', '127.0.0.1', '-U', 'wfstest']}},
                                'volumeMounts': [mount('db-data', '/var/lib/postgresql')]}],
            }},
        })
        service = self.resource('Service', DB, spec={'selector': selector, 'ports': [{'port': 5432, 'targetPort': 'pg'}]})
        self.apply(config, database, service)
        self.k('rollout', 'status', f'statefulset/{DB}', '--timeout=90s')

    def certificates(self):
        own = [f'wfs-peer-{alias}' for alias in 'abc']
        hosts = [dns(f'wfs-files-{a}') for a in 'abc'] + [dns(FIXTURE)]
        names_tls = own + ['wfs-demo-gitlab-tls']
        old = [self.existing('secret', name) for name in names_tls]
        if all(old):
            ca = base64.b64decode(old[-1]['data']['ca.crt']).decode()
        else:
            issued = tls_bundle(hosts)
            self.apply(*(self.secret(secret, issued[host]) for secret, host in zip(names_tls, hosts)))
            ca = issued[hosts[-1]]['ca.crt']
        self.apply(self.resource('ConfigMap', 'wfs-http-ca', data={'ca.crt': ca}))

    def source(self):
        values = self.private_values('wfs-demo-source', {
            'WFS_DEMO_SOURCE_TOKEN': secrets.token_urlsafe(32),
            'WFS_DEMO_REGISTRY_TOKEN': secrets.token_urlsafe(32),
            'WFS_DEMO_REGISTRY_READER_TOKEN': secrets.token_urlsafe(32),
        })
        self.apply(self.secret('wfs-registry-reader', {
            'WFS_CLUSTER_REGISTRY_TOKEN': values['WFS_DEMO_REGISTRY_READER_TOKEN'],
        }))
        selector = {'app': FIXTURE}
        service = self.resource('Service', FIXTURE, spec={'selector': selector,
                                                        'ports': [{'port': 9443, 'targetPort': 'https'}]})
        script = (Path(__file__).with_name('demo_gitlab.py')).read_text(encoding='utf-8')
        program = self.resource('ConfigMap', FIXTURE, data={'demo_gitlab.py': script})
        deployment = self.resource('StatefulSet', FIXTURE, api='apps/v1', spec={
            'serviceName': FIXTURE, 'replicas': 1, 'selector': {'matchLabels': selector},
            'template': {'metadata': {'labels': selector, 'annotations': {
                'wfs.local/demo-source': sha256(script.encode()).hexdigest()}}, 'spec': {
                'nodeName': self.server, 'automountServiceAccountToken': False,
                'securityContext': {'runAsUser': 0, 'runAsGroup': 0, 'seccompProfile': {'type': 'RuntimeDefault'}},
                'volumes': [{'name': 'program', 'configMap': {'name': FIXTURE}},
                            {'name': 'tls', 'secret': {'secretName': 'wfs-demo-gitlab-tls'}},
                            {'name': 'packages', 'hostPath': {'path': '/data/wfs/demo-packages', 'type': 'DirectoryOrCreate'}}],
                'containers': [{'name': 'https', 'image': self.image, 'imagePullPolicy': 'IfNotPresent',
                                'command': ['python', '/fixture/demo_gitlab.py', '--cert', '/tls/tls.crt',
                                            '--key', '/tls/tls.key', '--packages', '/packages',
                                            '--control', f'http://{dns("wfs-control")}:8008'],
                                'securityContext': {'readOnlyRootFilesystem': True, 'allowPrivilegeEscalation': False,
                                                    'capabilities': {'drop': ['ALL']}},
                                'envFrom': [{'secretRef': {'name': 'wfs-demo-source'}}],
                                'ports': [{'name': 'https', 'containerPort': 9443}],
                                'volumeMounts': [mount('program', '/fixture', True), mount('tls', '/tls', True),
                                                 mount('packages', '/packages')],
                                'readinessProbe': {'httpGet': {'scheme': 'HTTPS', 'path': '/health', 'port': 'https'}}}],
            }},
        })
        self.apply(service, program, deployment)
        return values['WFS_DEMO_REGISTRY_TOKEN']

    def control_secrets(self, registry_token):
        from werkzeug.security import check_password_hash, generate_password_hash
        login_file = self.site_dir / 'login.json'
        old = self.existing('secret', 'wfs-control')
        if login_file.is_file():
            login = json.loads(login_file.read_text(encoding='utf-8'))
        elif old:
            raise RuntimeError('Restore the existing demo login file before using the same cluster.')
        else:
            login = {'username': 'demo', 'password': secrets.token_urlsafe(18)}
            save_json(login_file, login)
        values = self.private_values('wfs-control', {
            'WFS_ADMIN_USERNAME': login['username'],
            'WFS_ADMIN_PASSWORD_HASH': generate_password_hash(login['password']),
            'WFS_SECRET_KEY': secrets.token_urlsafe(32),
            'WFS_CONNECTIONS_KEY': secrets.token_urlsafe(32),
            'WFS_CLUSTER_NODE_TOKENS': json.dumps({n: secrets.token_urlsafe(32) for n in self.nodes}),
            'WFS_CLUSTER_REGISTRY_TOKEN': registry_token,
            'WFS_SESSION_COOKIE_NAME': 'wfs_three_node_demo',
            'WFS_ADMIN_TOKEN': '',
        })
        if not check_password_hash(values['WFS_ADMIN_PASSWORD_HASH'], login['password']):
            raise RuntimeError('The login file belongs to a different cluster.')
        tokens = json.loads(values['WFS_CLUSTER_NODE_TOKENS'])
        self.apply(*(self.secret('wfs-node-' + a, {'WFS_CLUSTER_NODE_TOKEN': tokens[n]})
                     for a, n in zip('abc', self.nodes)))

    def platform(self):
        source = {'url': source_url(), 'project': DEMO_PROJECT}
        tasks = [generated_task_id(source, 'jobs/demo/' + name) for name in ('daily_report', 'smoke_report')]
        site = dict(namespace=NAMESPACE, hostname=dns(FIXTURE), ingress_class='traefik', image=self.image,
                    nodes=dict(zip('abc', self.nodes)), release_registry=self.registry, pilot_tasks=tasks)
        manifest = [item for item in render(site)['items'] if item['kind'] not in ('Namespace', 'Ingress')]
        init = None
        for item in manifest:
            name = item['metadata']['name']
            if item['kind'] == 'Service' and name == 'wfs-control':
                item['spec']['type'] = 'NodePort'
                item['spec']['ports'][0]['nodePort'] = DEMO_NODE_PORT
            if item['kind'] != 'DaemonSet':
                continue
            control = name.startswith('wfs-control-')
            pod = item['spec']['template']['spec']
            pod['volumes'].append({'name': 'demo-fixture', 'configMap': {'name': 'demo-fixture'}})
            if not control:
                # Each Docker node exposes its own cgroup v2 root. /proc totals
                # alone would report the same Docker VM load on all three cards.
                pod['volumes'].append({'name': 'node-cgroup', 'hostPath': {
                    'path': '/sys/fs/cgroup', 'type': 'Directory'}})
            for container in pod['containers']:
                container['imagePullPolicy'] = 'IfNotPresent'
                if container['name'] == 'releases':
                    container['env'].append({'name': 'WFS_CLUSTER_STATS_CGROUP', 'value': '/node-cgroup'})
                    container['volumeMounts'].append(mount('node-cgroup', '/node-cgroup', True))
                for pair in container['env']:
                    if pair['name'] == 'WFS_ENV':
                        pair['value'] = 'development'
                    elif pair['name'] == 'WFS_COOKIE_SECURE':
                        pair['value'] = 'false'
                    elif pair['name'] == 'WFS_CLUSTER_CONTROL_URL':
                        pair['value'] = source_url()
                if control or container['name'] in ('files', 'copy'):
                    container['volumeMounts'].append(mount('demo-fixture', '/fixture', True))
            pod['containers'].append(self.db_sidecar())
            if control:
                container = pod['containers'][0]
                pod['volumes'].append({'name': 'demo-supervisor', 'configMap': {
                    'name': 'demo-fixture', 'items': [{'key': 'serve.py', 'path': 'scripts/serve.py'}]}})
                container['volumeMounts'].append(mount('demo-supervisor', '/demo-supervisor', True))
                container['command'] = ['python', '-c',
                    "from pathlib import Path; from scripts import cluster_control as c; "
                    "c.ROOT=Path('/demo-supervisor'); c.main()"]
                if init is None:
                    init = self.resource('Pod', 'db-schema-setup', spec={
                        'nodeName': self.server, 'restartPolicy': 'Never', 'automountServiceAccountToken': False,
                        'volumes': [{'name': 'demo-fixture', 'configMap': {'name': 'demo-fixture'}}],
                        'containers': [{**self.db_sidecar(), 'envFrom': [{'secretRef': {'name': 'wfs-database'}}],
                                        'readinessProbe': {'exec': {'command': ['python', '-c',
                                            "import socket; socket.create_connection(('127.0.0.1',15432), 2).close()"]}}}],
                    })
        if not self.existing('pod', 'db-schema-setup'):
            self.apply(init)
        self.k('wait', '--for=condition=Ready', 'pod/db-schema-setup', '--timeout=75s')
        self.k('exec', 'db-schema-setup', '-c', 'test-database', '--',
               'python', 'scripts/init_database.py')
        self.k('delete', 'pod', 'db-schema-setup', '--wait=false')
        self.apply(*manifest)

    def run(self):
        self.namespace()
        save_json(self.site_dir / 'cluster.json', {'server': self.server, 'image': self.image,
                  'namespace': NAMESPACE, 'url': f'http://127.0.0.1:{self.web_port}'})
        for node in self.nodes:
            docker('exec', node, 'install', '-d', '-m', '0750', '/data/wfs/jobs', '/data/wfs/data/executions/logs',
                   '/data/wfs/artifacts', '/data/wfs/logs')
        print('Preparing the isolated PostgreSQL database', flush=True)
        ensure_postgres(self.server)
        self.db()
        print('Installing demo task source, package storage and node certificates', flush=True)
        self.certificates()
        registry_token = self.source()
        self.control_secrets(registry_token)
        print('Starting three control candidates and three node services', flush=True)
        self.platform()
        until = time.monotonic() + 120
        while time.monotonic() < until:
            rows = json.loads(self.k('get', 'endpointslices', '-o', 'json',
                                     '-l', 'kubernetes.io/service-name=wfs-control'))
            ready = [row for item in rows['items'] for row in item.get('endpoints') or []
                     if row['conditions'].get('ready')]
            if len(ready) == 1:
                print('Control endpoint ready. Credentials: ' + str(self.site_dir / 'login.json'), flush=True)
                break
            time.sleep(2)
        else:
            raise RuntimeError('No unique ready control endpoint. Inspect wfs-demo pods and logs.')
        self.k('wait', '--for=condition=Ready', 'pod', '-l', 'app=wfs-agent', '--timeout=90s')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server', required=True)
    parser.add_argument('--image', required=True)
    parser.add_argument('--state-dir', type=Path, default=STATE_DIR)
    parser.add_argument('--web-port', type=int, default=18018)
    args = parser.parse_args()
    if not re.fullmatch(r'[^\s@]+@sha256:[a-f0-9]{64}', args.image):
        parser.error('Import the application image by digest before starting the demo.')
    Demo(args.server, args.image, args.state_dir, args.web_port).run()


if __name__ == '__main__':
    main()
