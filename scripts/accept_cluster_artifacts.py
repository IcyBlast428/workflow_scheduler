"""Exercise real Jobs and mTLS output replicas in an owned three-node K3s fixture."""
import argparse
import atexit
import io
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OWNER = 'cluster-acceptance'


def docker(*args, data=None, quiet=False):
    result = subprocess.run(['docker', *args], input=data, capture_output=True, timeout=200)
    if result.returncode and not quiet:
        raise RuntimeError(result.stderr.decode(errors='replace')[-1500:])
    return result.stdout


def inspect(container):
    info = json.loads(docker('inspect', container))[0]
    if info['Config']['Labels'].get('wfs.purpose') != OWNER:
        raise ValueError('Refusing to use a container outside the acceptance fixture')
    return info


def tls_files(names):
    from datetime import datetime, timedelta, timezone
    from ipaddress import ip_address
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    now = datetime.now(timezone.utc)
    ca_key, key = (ec.generate_private_key(ec.SECP256R1()) for _ in range(2))
    def make(subject, issuer, pub):
        name = lambda s: x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, s)])
        return (x509.CertificateBuilder().subject_name(name(subject)).issuer_name(name(issuer))
                .public_key(pub).serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
                .not_valid_after(now+timedelta(hours=2)))
    ski = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    ca = (make('fixture', 'fixture', ca_key.public_key())
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(ski, critical=False)
          .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True)
          .sign(ca_key, hashes.SHA256()))
    leaf = (make('node', 'fixture', key.public_key())
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ski), critical=False)
            .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address(ip)) for ip in names]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    return {'ca.pem': ca.public_bytes(pem), 'peer.pem': leaf.public_bytes(pem),
            'key.pem': key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())}


def tar_bytes(files):
    tmp = io.BytesIO()
    with tarfile.open(fileobj=tmp, mode='w') as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.mode, info.size = 0o600, len(data)
            tar.addfile(info, io.BytesIO(data))
    return tmp.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server', required=True, help='Docker container of the owned K3s server')
    parser.add_argument('--image', required=True, help='Already imported image name@sha256:...')
    parser.add_argument('--wheels', type=Path, help='Optional psycopg and psycopg_binary Linux cp312 test wheels')
    args = parser.parse_args()
    if not re.fullmatch(r'wfs-accept-[a-z0-9]+-a', args.server):
        raise ValueError('Expected a dedicated three-node acceptance fixture')
    nodes = [args.server[:-1] + n for n in 'abc']
    network = next(iter(inspect(nodes[0])['NetworkSettings']['Networks']))
    for node in nodes[1:]:
        inspect(node)
    if not re.fullmatch(r'[^\s]+@sha256:[a-f0-9]{64}', args.image):
        raise ValueError('A pinned fixture image is required')
    runtime = args.image.rsplit('@', 1)[1]
    name = 'wfs-art-' + uuid.uuid4().hex[:12]
    jobs = '/data/wfs/jobs'
    data = '/data/wfs/data/' + name
    render = runpy.run_path(str(ROOT/'deploy/cluster/render.py'))['render']
    site = json.loads((ROOT/'deploy/cluster/site.example.json').read_text(encoding='utf-8'))
    site.update(namespace=name, image=args.image, nodes=dict(zip('abc', nodes)), image_pull_secret='')
    manifest = render(site)
    def kubectl(*options, data=None):
        return docker('exec','-i',args.server, 'kubectl','-n',name, *options, data=data)
    def create(doc):
        kubectl('create','-f','-',data=json.dumps(doc).encode())
    def run(node, *command, data=None):
        return kubectl('exec','-i', 'agent-' + node[-1],'--', *command, data=data)

    # Keep the test DB entirely separate from the user's database and network credentials.
    password = secrets.token_urlsafe(32)
    dbname = name + '-pg'
    docker('run','--detach','--name',dbname,'--network',network,'--label','wfs.purpose='+OWNER,
           '--publish','127.0.0.1::5432','-e','POSTGRES_USER=wfstest','-e','POSTGRES_DB=wfstest',
           '-e','POSTGRES_PASSWORD='+password,'postgres:18.1')
    def remove_db():
        info = inspect(dbname)
        if info['Name'] == '/' + dbname:
            docker('rm','-f',dbname)
    atexit.register(remove_db)
    pg = inspect(dbname)
    port = pg['NetworkSettings']['Ports']['5432/tcp'][0]['HostPort']
    pgip = pg['NetworkSettings']['Networks'][network]['IPAddress']
    for _ in range(30):
        check = docker('exec',dbname,'pg_isready','-U','wfstest',quiet=True)
        if b'accepting connections' in check:
            break
        time.sleep(1)
    temp = tempfile.TemporaryDirectory()
    atexit.register(temp.cleanup)
    os.environ.update(WFS_CI_POSTGRES='true',PGHOST='127.0.0.1',PGPORT=port,PGDATABASE='wfstest',
                      PGPASSWORD=password,WFS_CLUSTER_RUNTIME_ID=runtime,WFS_JOB_IMAGE=args.image,
                      WFS_JOB_CACHE_HOST=jobs,WFS_JOB_DATA_HOST=data)
    from scripts.test_database import configure
    configure(temp.name)
    from app.bootstrap import cluster_artifacts, cluster_jobs, operations

    create({'apiVersion':'v1','kind':'Namespace','metadata':{'name':name,'labels':{'wfs-owner': OWNER}}})
    def remove_namespace():
        item = json.loads(kubectl('get','namespace',name,'-o','json'))
        if item['metadata']['labels'].get('wfs-owner') == OWNER:
            kubectl('delete','namespace',name,'--wait=false')
    atexit.register(remove_namespace)
    create({'apiVersion':'v1','kind':'ServiceAccount','metadata':{'name':'wfs-task'},
            'automountServiceAccountToken':False})
    create({'apiVersion':'v1','kind':'ServiceAccount','metadata':{'name':'fixture-scheduler'}})
    create({'apiVersion':'rbac.authorization.k8s.io/v1','kind':'Role','metadata':{'name':'fixture-scheduler'},
            'rules':[{'apiGroups':['batch'],'resources':['jobs'],'verbs':['create','get','delete']},
                     {'apiGroups':[''],'resources':['pods','pods/log'],'verbs':['list','get']},
                     {'apiGroups':[''],'resources':['secrets'],'verbs':['create','get','delete']}]})
    create({'apiVersion':'rbac.authorization.k8s.io/v1','kind':'RoleBinding','metadata':{'name':'fixture-scheduler'},
            'roleRef':{'apiGroup':'rbac.authorization.k8s.io','kind':'Role','name':'fixture-scheduler'},
            'subjects':[{'kind':'ServiceAccount','namespace':name,'name':'fixture-scheduler'}]})
    for node in nodes:
        agent_name = 'agent-' + node[-1]
        deployed = next(item['spec']['template']['spec'] for item in manifest['items']
                        if item['kind'] == 'DaemonSet' and item['metadata']['name'] == 'wfs-' + agent_name)
        assert next(v for v in deployed['volumes'] if v['name'] == 'cache')['hostPath']['path'] == jobs
        create({'apiVersion':'v1','kind':'Pod','metadata':{'name':'agent-'+node[-1]},'spec':{
            'nodeName':node,'automountServiceAccountToken':node in nodes[:2],
            'serviceAccountName':'fixture-scheduler' if node in nodes[:2] else 'wfs-task','restartPolicy':'Never',
            'securityContext':deployed['securityContext'],
            'volumes':[{'name':'disk','hostPath':{'path':'/var/lib/'+name,'type':'DirectoryOrCreate'}},
                       {'name':'jobs','hostPath':{'path':jobs,'type':'DirectoryOrCreate'}},
                       {'name':'data','hostPath':{'path':data,'type':'DirectoryOrCreate'}},
                       {'name':'tmp','emptyDir':{}}],
            'containers':[{'name':'node','image':args.image,'imagePullPolicy':'Never','command':['sleep','1800'],
                           'securityContext':deployed['containers'][0]['securityContext'],
                           'volumeMounts':[{'name':'disk','mountPath':'/fixtures'},
                                           {'name':'jobs','mountPath':jobs},
                                           {'name':'data','mountPath':'/fixtures/data'},
                                           {'name':'tmp','mountPath':'/tmp'}]}]}})
    kubectl('wait','--for=condition=Ready','pod','--all','--timeout=120s')
    for node in nodes:
        assert run(node,'id','-u').strip() == b'0', f'{node} node service must run as root'
    print('All three node-service fixtures ran with UID 0 and the jobs hostPath', flush=True)
    ips = {n:json.loads(kubectl('get','pod','agent-'+n[-1],'-o','json'))['status']['podIP'] for n in nodes}
    files = tls_files(ips.values())
    if args.wheels:
        for pattern in ('psycopg-3.3.3-*.whl','psycopg_binary-3.3.3-cp312-*.whl'):
            wheel, = args.wheels.glob(pattern)
            files[wheel.name] = wheel.read_bytes()
    config = os.environ['WFS_DB_ID']
    from scripts.cluster_accept_fixture import DB_LOOPBACK
    files['database.ini'] = f'[gauss_{config}]\nuser=wfstest\nhost=127.0.0.1\nport=15432\npassword=\n'.encode()
    files['loopback.py'] = DB_LOOPBACK.encode()
    helper = '/fixtures/cluster_job_acceptance.py'
    files['cluster_job_acceptance.py'] = (ROOT/'scripts/cluster_job_acceptance.py').read_bytes()
    pems = {'WFS_ARTIFACT_CA':'/fixtures/ca.pem','WFS_ARTIFACT_CERT':'/fixtures/peer.pem',
            'WFS_ARTIFACT_KEY':'/fixtures/key.pem'}
    launch = "import json,os,sys; os.environ.update(json.load(open('/fixtures/env.json'))); os.execvp(sys.argv[1],sys.argv[1:])"
    def configured(node, *cmd, data=None):
        return run(node,'python','-c',launch,*cmd,data=data)
    for node in nodes:
        env = {key:os.environ[key] for key in ('WFS_ENV','WFS_ENABLE_SCHEDULER','WFS_STATE_BACKEND','WFS_SECRET_KEY',
                                               'WFS_POSTGRES_TEST','WFS_DB_DRIVER','WFS_DB_ID','WFS_DB_PASSWORD')}
        env.update(pems, WFS_DB_CONFIG_FILE='/fixtures/database.ini',WFS_DATA_DIR='/fixtures/data',
                   WFS_LOG_DIR='/fixtures/logs',WFS_ARTIFACT_ROOT='/fixtures/objects',WFS_ARTIFACT_NODE=node,
                   WFS_ARTIFACT_PEERS=json.dumps({n:'https://'+ip+':9443' for n,ip in ips.items()}),
                   WFS_CLUSTER_RUNTIME_ID=runtime,WFS_JOB_IMAGE=args.image,WFS_CLUSTER_NODES=','.join(nodes),
                   WFS_JOB_CACHE_HOST=os.environ['WFS_JOB_CACHE_HOST'],WFS_JOB_DATA_HOST=os.environ['WFS_JOB_DATA_HOST'],
                   WFS_CLUSTER_CACHE=jobs,
                   PYTHONPATH='/fixtures/testlibs:/data/workflow_scheduler')
        files['env.json'] = json.dumps(env).encode()
        run(node,'tar','-x','-C','/fixtures',data=tar_bytes(files))
        run(node,'python','-c',"import subprocess,sys; subprocess.Popen([sys.executable,'/fixtures/loopback.py',sys.argv[1]],"
            "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)",pgip)
        if args.wheels:
            run(node,'sh','-ec','python -m pip install -q --no-deps --no-index --target /fixtures/testlibs /fixtures/*.whl')
        configured(node,'python','-c',
                   "import subprocess,sys; s=subprocess.Popen([sys.executable,'-m','scripts.cluster_artifact_node','serve'],stdout=open('/tmp/peer-log','w'),stderr=subprocess.STDOUT,start_new_session=True); open('/tmp/server-pid','w').write(str(s.pid))")
    version = uuid.uuid4().hex
    task = ('import json,os,time\nfrom pathlib import Path\n'
            "assert Path('/release/code/main.py').is_file()\n"
            "assert os.geteuid() == 0 and os.getegid() == 0\n"
            "assert not Path('/var/run/secrets/kubernetes.io/serviceaccount/token').exists()\n"
            "Path('output/report.csv').write_text(os.environ['WFS_RUN_ID'])\n"
            "Path(__file__).with_name('extra.json').write_text(json.dumps({'run':os.environ['WFS_RUN_ID']}))\n"
            "if json.loads(os.environ['WFS_PARAMETERS_JSON']).get('slow'):\n"
            "    print('SLOW TASK RUNNING', flush=True)\n    time.sleep(130)\n")
    build = """import hashlib, json, pathlib, sys
from app.bootstrap import cluster_bundle, task_packages
r=pathlib.Path('/tmp/release'); (r/'code').mkdir(parents=True); (r/'shared-sdk').mkdir()
files=json.loads(input())
for path, text in files.items(): (r/'code'/path).write_text(text)
(r/'shared-sdk'/'manifest.json').write_text('[]')
manifest = task_packages._manifest(r/'code')
checksum = task_packages._checksum(manifest)
(r/'.release.json').write_text(json.dumps(dict(pid='daily',task_release=sys.argv[1],package_sha256=checksum)))
data=dict(pid='daily',version=sys.argv[1],manifest=manifest,checksum=checksum,shared_sdk_sha256=hashlib.sha256(b'[]').hexdigest())
print(cluster_bundle.build(r,data,pathlib.Path('/tmp/bundle.zip')))
"""
    result = configured(nodes[0], 'python','-c',build,version,data=json.dumps({'main.py':task,
                       'wfs-outputs.json':'["extra.json"]'}).encode())
    digest = result.decode().strip().splitlines()[-1]
    if not re.fullmatch(r'[a-f0-9]{64}', digest):
        raise ValueError('Unexpected fixture bundle digest')
    bundle = run(nodes[0], 'cat','/tmp/bundle.zip')
    for node in nodes[:2]:
        run(node,'tar','-x','-C','/tmp',data=tar_bytes({'release.zip':bundle}))
        configured(node,'python','-c',
                   "from pathlib import Path;import shutil,sys; from app.bootstrap import cluster_bundle as b;"
                   "b.download=lambda checksum,path:shutil.copyfile('/tmp/release.zip',path);"
                   "import os; b.prepare_cache(Path(os.environ['WFS_CLUSTER_CACHE'])/sys.argv[1],sys.argv[1])",digest)
    from app.bootstrap import cluster_releases, task_packages
    task_packages._write_task({'pid':'daily','cluster_release':{'versions':{version: digest}}})
    runs = []
    def make_run():
        run_id = operations.create_run('daily', source='manual')
        operations.update_run(run_id,code_version={'entry':'main.py','task_release':version})
        return run_id
    def heartbeat(node):
        session = cluster_releases.node_record(node, {'register':True})
        cluster_releases.node_record(node, {'session':session, 'ready':[{'generation':1,'digest':digest}]})
    for node in nodes[:2]:
        heartbeat(node)
        run_id = make_run()
        job = cluster_jobs.job_name(run_id)
        try:
            configured(nodes[0],'python',helper,'dispatch',run_id,node)
        except RuntimeError:
            pod = json.loads(kubectl('get','pod','-l','job-name='+job,'-o','json'))['items']
            if pod:
                print(kubectl('logs',pod[0]['metadata']['name'],'-c','task').decode(errors='replace')[-1200:])
            raise
        assert cluster_artifacts.record(run_id)['origin'] == node
        runs.append(run_id)
        print(f'PASS Kubernetes dispatch, recorded Job UID and history on {node}: {run_id}',flush=True)
    for node in nodes[:2]:
        configured(node,'python','-m','scripts.cluster_artifact_node','once')
    configured(nodes[0],'python','-m','scripts.cluster_artifact_node','once')
    for run_id in runs:
        item = cluster_artifacts.record(run_id)
        assert set(item['files']) == {'report.csv','extra.json'} and set(item['replicas']) == set(nodes[:2]), item
    run(nodes[0],'python','-c',"import os,signal; os.kill(int(open('/tmp/server-pid').read()), signal.SIGTERM)")
    time.sleep(1)
    configured(nodes[2],'python','-m','scripts.cluster_artifact_node','once')
    for run_id in runs:
        item = cluster_artifacts.record(run_id)
        assert set(item['replicas']) == set(nodes), item
        blob = item['files']['report.csv']['sha256']
        assert run(nodes[2],'cat','/fixtures/objects/blobs/'+blob).decode() == run_id
    print('PASS three durable output replicas, source HTTPS service down, both report paths verified',flush=True)
    # The original observer dies abruptly while the remote worker still executes.
    heartbeat(nodes[1])
    slow = make_run()
    observer = configured(nodes[0],'python','-c',
        "import subprocess,sys; log=open('/tmp/observer-log','w'); "
        "print(subprocess.Popen([sys.executable,*sys.argv[1:]],stdin=subprocess.DEVNULL,stdout=log,"
        "stderr=subprocess.STDOUT,start_new_session=True).pid)",helper,'dispatch',slow,nodes[1],'slow')
    job = cluster_jobs.job_name(slow)
    uid = None
    for _ in range(30):
        items = json.loads(kubectl('get','pods','-l','job-name='+job,'-o','json'))['items']
        if items and items[0]['status'].get('phase') == 'Running':
            logs = kubectl('logs',items[0]['metadata']['name'],'-c','task')
            if b'SLOW TASK RUNNING' in logs:
                volume = next(v for v in items[0]['spec']['volumes'] if v['name'] == 'release')
                assert volume['hostPath']['path'] == jobs + '/' + digest
                uid = json.loads(kubectl('get','job',job,'-o','json'))['metadata']['uid']
                break
        time.sleep(1)
    assert uid, run(nodes[0],'cat','/tmp/observer-log').decode(errors='replace')
    run(nodes[0],'python','-c',
        "import os,signal,sys; from pathlib import Path; pid=int(sys.argv[1]); "
        "assert sys.argv[2].encode() in Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\\0'); "
        "os.kill(pid,signal.SIGKILL)",str(int(observer)),slow)
    configured(nodes[1],'python',helper,'recover',slow,uid)
    print(f'PASS active Job {uid} survived loss of observer A; B resumed and cancelled once, cleared Job/Pod/Secret',flush=True)
    heartbeat(nodes[0])
    scheduled = configured(nodes[0],'python',helper,'schedule',digest,version,nodes[0])
    print('PASS scheduled firing → durable queue → Kubernetes Job → success history: '+scheduled.decode().strip().splitlines()[-1],flush=True)


if __name__ == '__main__':
    main()
