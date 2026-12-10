"""Exercise real Web/Scheduler takeover in an owned three-node K3s acceptance fixture."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import time
import uuid
from contextlib import ExitStack

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.accept_cluster_artifacts import OWNER, docker, inspect
from scripts.cluster_accept_fixture import DB_LOOPBACK
from scripts.test_database import configure
from render import render

# Production's database guard deliberately rejects PostgreSQL test credentials.
# Exercise the same lease loop, supervisor, two Gunicorn roles and endpoints
# against the isolated DB by changing just the child WFS_ENV option in the fixture.
TEST_SERVE = """
from scripts import serve
production = serve.commands
def commands(*args):
    roles = production(*args)
    for _, command, _ in roles:
        command[command.index('WFS_ENV=production')] = 'WFS_ENV=development'
    return roles
serve.commands = commands
serve.main()
"""

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server', required=True)
    parser.add_argument('--image', required=True)
    args = parser.parse_args()
    if not re.fullmatch(r'wfs-accept-[a-z0-9]+-a', args.server) or not re.fullmatch(r'[^\s]+@sha256:[a-f0-9]{64}', args.image):
        parser.error('Specify the owned fixture server and an imported image digest.')
    nodes = [args.server[:-1] + n for n in 'abc']
    network = next(iter(inspect(nodes[0])['NetworkSettings']['Networks']))
    for node in nodes[1:]:
        inspect(node)
    name = 'wfs-ha-' + uuid.uuid4().hex[:12]
    dbname = name + '-pg'

    def k(*args, body=None):
        return docker('exec', '-i', nodes[0], 'kubectl', '-n', name, *args,
                      data=json.dumps(body).encode() if body is not None else None)

    def create(kind, resource_name, **fields):
        return k('create', '-f', '-', body={'apiVersion':'v1', 'kind':kind,
                 'metadata':{'name':resource_name, 'labels':{'wfs-owner':OWNER, 'app':'wfs-control'}}, **fields})

    def remove_namespace():
        info = json.loads(k('get', 'namespace', name, '-o', 'json'))
        if info['metadata']['labels'].get('wfs-owner') == OWNER:
            k('delete', 'namespace', name, '--wait=false')

    def remove_db():
        if inspect(dbname)['Name'] == '/' + dbname:
            docker('rm', '-f', dbname)

    def elected(excluded=None):
        until = time.monotonic() + 125
        while time.monotonic() < until:
            slices = json.loads(k('get', 'endpointslices', '-l', 'kubernetes.io/service-name=control', '-o', 'json'))
            ready = [e for chunk in slices['items'] for e in chunk['endpoints'] if e['conditions'].get('ready') is True]
            if len(ready) > 1:
                raise AssertionError('Multiple ready control endpoints')
            if ready and ready[0]['targetRef']['name'] != excluded:
                return ready[0]['targetRef']['name']
            time.sleep(1)
        reasons = json.loads(k('get', 'pods', '-o', 'json'))
        raise RuntimeError('No ready successor: ' + str([(p['metadata']['name'], p['status'].get('phase'),
                            p['status'].get('containerStatuses', [{}])[0].get('state')) for p in reasons['items']]))

    with ExitStack() as resources:
        password = secrets.token_urlsafe(32)
        docker('run','--detach','--name',dbname,'--network',network,'--label','wfs.purpose='+OWNER,
               '--publish','127.0.0.1::5432','-e','POSTGRES_USER=wfstest','-e','POSTGRES_DB=wfstest',
               '-e','POSTGRES_PASSWORD='+password,'postgres:18.1')
        resources.callback(remove_db)
        pg = inspect(dbname)['NetworkSettings']
        for _ in range(30):
            if b'accepting connections' in docker('exec', dbname, 'pg_isready', '-U','wfstest', quiet=True):
                break
            time.sleep(1)
        os.environ.update(WFS_CI_POSTGRES='true', PGHOST='127.0.0.1', PGPORT=pg['Ports']['5432/tcp'][0]['HostPort'],
                          PGDATABASE='wfstest', PGPASSWORD=password)
        tmp = resources.enter_context(tempfile.TemporaryDirectory())
        configure(tmp, register_cleanup=resources.callback)
        from app.bootstrap.admission import policy
        from app.bootstrap.scheduler_lease import KEY
        config = os.environ['WFS_DB_ID']
        create('Namespace', name)
        resources.callback(remove_namespace)
        site = json.loads(Path(__file__).with_name('site.example.json').read_text(encoding='utf-8'))
        site.update(namespace=name, image=args.image, nodes=dict(zip('abc', nodes)), image_pull_secret='')
        manifest = render(site)
        k('apply', '--dry-run=server', '-f', '-', body=manifest)
        for item in manifest['items']:
            if item['kind'] in ('Role', 'RoleBinding', 'ServiceAccount'):
                k('create', '-f', '-', body=item)
        def can(role, verb, resource, expected, *flags):
            result = docker('exec', nodes[0], 'kubectl', '-n', name, 'auth', 'can-i', verb, resource,
                            '--as=system:serviceaccount:' + name + ':wfs-' + role, *flags, quiet=True)
            if result.strip() != (b'yes' if expected else b'no'):
                raise AssertionError(f'Unexpected RBAC for {role}: {verb} {resource}')
        for resource, verbs in [('jobs.batch', ('create', 'get', 'delete')),
                                ('secrets', ('create', 'get', 'delete')), ('pods', ('list',))]:
            for verb in verbs:
                can('control', verb, resource, True)
        can('control', 'get', 'pods', True, '--subresource=log')
        can('control', 'list', 'secrets', False)
        for role in ('task', 'agent'):
            can(role, 'get', 'secret/wfs-control', False)
            can(role, 'create', 'jobs.batch', False)
        print('Controller Job RBAC verified; task and agent accounts denied Secret/Job access', flush=True)
        env = {k:os.environ[k] for k in ('WFS_ENV','WFS_POSTGRES_TEST','WFS_STATE_BACKEND','WFS_DB_DRIVER',
                                           'WFS_DB_ID','WFS_SECRET_KEY')}
        env.update(WFS_DB_PASSWORD=password, WFS_DB_CONFIG_FILE='/fixture/db.ini', WFS_DATA_DIR='/tmp/state',
                   WFS_LOG_DIR='/tmp/logs', WFS_CLUSTER_NODES=','.join(nodes), WFS_SCHEDULER_HA='true',
                   WFS_JOB_TASKS='', PYTHONPATH='/data/workflow_scheduler', WFS_ADMIN_PASSWORD_HASH='!')
        create('Secret', 'runtime', stringData=env)
        create('ConfigMap', 'test-supervisor', data={'serve.py':TEST_SERVE, 'loopback.py':DB_LOOPBACK,
               'db.ini':f"[gauss_{config}]\nuser=wfstest\nhost=127.0.0.1\nport=15432\npassword=\n"})
        create('Service', 'control', spec={'selector':{'app':'wfs-control'}, 'ports':[{'port':8008}]})
        pods = []
        for n in nodes:
            pod = 'control-' + n[-1]
            pods.append(pod)
            deployed = next(item['spec']['template']['spec'] for item in manifest['items']
                            if item['kind'] == 'DaemonSet' and item['metadata']['name'] == 'wfs-' + pod)
            create('Pod', pod, spec={'nodeName':n, 'automountServiceAccountToken':False,
                'terminationGracePeriodSeconds':3, 'restartPolicy':'Never',
                'securityContext':deployed['securityContext'],
                'volumes':[{'name':'tmp','emptyDir':{}}, {'name':'test','configMap':{'name':'test-supervisor','items':[
                    {'key':'serve.py','path':'scripts/serve.py'},{'key':'db.ini','path':'db.ini'},
                    {'key':'loopback.py','path':'loopback.py'}]}}],
                'containers':[{'name':'control','image':args.image,'imagePullPolicy':'Never',
                    'securityContext':deployed['containers'][0]['securityContext'],
                    'command':['python','-c',"from pathlib import Path; from scripts import cluster_control as c; c.ROOT=Path('/fixture'); c.main()"],
                    'envFrom':[{'secretRef':{'name':'runtime'}}], 'ports':[{'containerPort':8008}],
                    'readinessProbe':{'httpGet':{'path':'/api/user/ready','port':8008},'periodSeconds':2,'timeoutSeconds':5},
                    'volumeMounts':[{'name':'test','mountPath':'/fixture','readOnly':True},
                                    {'name':'tmp','mountPath':'/tmp'}]},
                    {'name':'test-database','image':args.image,'imagePullPolicy':'Never',
                     'command':['python','/fixture/loopback.py',pg['Networks'][network]['IPAddress']],
                     'volumeMounts':[{'name':'test','mountPath':'/fixture','readOnly':True}]}]})
        k('wait','--for=jsonpath={.status.phase}=Running','pod','--all','--timeout=90s')
        first = elected()
        for pod in pods:
            uid = k('exec',pod,'-c','control','--','id','-u').strip()
            if uid != b'0':
                raise AssertionError(f'{pod} controller must run as root')
        print('All three controller candidates ran with UID 0', flush=True)
        def lease():
            return policy(KEY, {})
        old = lease()
        if not old.get('owner') or old['epoch'] < 1:
            raise AssertionError('Missing active scheduler lease')
        def verify_http(pod):
            source = ("import json,urllib.request as r; url='http://control:8008'; "
                      "assert json.load(r.urlopen(url+'/api/user/ready',timeout=8))['data']['scheduler']; "
                      "assert r.urlopen(url+'/admin/',timeout=8).status==200")
            k('exec',pod,'-c','control','--','python','-c',source)
        survivor = next(p for p in pods if p != first)
        verify_http(survivor)
        print(f'First ready endpoint {first}, epoch {old["epoch"]}, three Running candidates', flush=True)
        started = time.monotonic()
        k('delete','pod',first,'--wait=true','--timeout=30s')
        second = elected(excluded=first)
        verify_http(second)
        current = lease()
        if current['epoch'] <= old['epoch'] or current['owner'] == old['owner']:
            raise AssertionError('Takeover failed to fence the old owner')
        print(f'Successor {second}, epoch {current["epoch"]}, API/Scheduler ready after {time.monotonic()-started:.1f}s', flush=True)


if __name__ == '__main__':
    main()
