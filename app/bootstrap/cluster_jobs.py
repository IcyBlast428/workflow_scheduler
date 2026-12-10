"""Namespace-scoped Kubernetes Jobs for explicitly selected, versioned tasks."""
import base64
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import threading
import time

import requests

from app.bootstrap import cluster_placement, scheduler_lease
from app.bootstrap.global_vars import runnings
from app.bootstrap.operations import now, run_path, save_history, touch_run, update_run

SERVICE_ACCOUNT = Path('/var/run/secrets/kubernetes.io/serviceaccount')
RUN_LABEL = 'workflow-scheduler/run'
DIGEST_LABEL = 'workflow-scheduler/bundle'
logger = logging.getLogger(__name__)
CLEANUP_PREFIX = 'cluster-job-cleanup:'
_cleanup_cursor = ''


class KubernetesError(RuntimeError):
    def __init__(self, status, resource):
        super().__init__(f'Kubernetes {resource} 返回 {status}。')
        self.status = status


class Client:
    def __init__(self):
        self.namespace = os.environ.get('WFS_JOB_NAMESPACE') or (SERVICE_ACCOUNT/'namespace').read_text().strip()
        if not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', self.namespace):
            raise ValueError('Kubernetes 命名空间无效。')
        self.http = requests.Session()
        self.http.trust_env = False

    def call(self, method, kind, name='', *, body=None, query=None, optional=False, raw=False):
        prefix = '/apis/batch/v1' if kind == 'jobs' else '/api/v1'
        path = f'{prefix}/namespaces/{self.namespace}/{kind}'
        if name:
            path += '/' + name
        token = (SERVICE_ACCOUNT/'token').read_text().strip()
        with self.http.request(method, 'https://kubernetes.default.svc' + path, params=query, json=body,
                               headers={'Authorization': 'Bearer ' + token}, verify=str(SERVICE_ACCOUNT/'ca.crt'),
                               timeout=(3, 8), allow_redirects=False) as response:
            if optional and response.status_code == 404:
                return None
            if not 200 <= response.status_code < 300:
                raise KubernetesError(response.status_code, kind)
            return response.content if raw else response.json()

    def close(self):
        self.http.close()


def job_name(run_id):
    if not re.fullmatch(r'[a-f0-9]{32}', run_id):
        raise ValueError('执行编号无效。')
    return 'wfs-' + run_id


def _host_root(key, default):
    path = PurePosixPath(os.environ.get(key, default))
    if not path.is_absolute() or '..' in path.parts or len(path.parts) < 3:
        raise ValueError('请使用专用的节点持久目录。')
    return path


def specification(record, digest, nodes, resources, limits, timeout):
    pid, run_id = record['pid'], record['run_id']
    name = job_name(run_id)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,199}', pid) or not re.fullmatch(r'[a-f0-9]{64}', digest):
        raise ValueError('任务版本标识无效。')
    runtime = os.environ['WFS_CLUSTER_RUNTIME_ID']
    image = os.environ['WFS_JOB_IMAGE']
    if not re.fullmatch('sha256:[a-f0-9]{64}', runtime) or not image.endswith('@' + runtime):
        raise ValueError('执行镜像必须固定到准备版本时的镜像摘要。')
    binding = cluster_placement.bindings([pid])[pid]
    allowed = binding['nodes']
    nodes = cluster_placement.ready_candidates(nodes, allowed)
    if not nodes:
        if allowed:
            raise ValueError(f'指定节点 {cluster_placement.node_label(allowed)} 尚无可用的指定任务版本。')
        raise ValueError('任务指定版本尚无可用执行节点。')
    code = record['code_version']
    entry = PurePosixPath(code['entry'])
    if entry.is_absolute() or '..' in entry.parts or not entry.parts:
        raise ValueError('任务入口无效。')
    tree = 'trial-data' if record['source'] == 'trial' else 'task-data'
    cache = _host_root('WFS_JOB_CACHE_HOST', '/data/wfs/jobs')
    cache_mount = _host_root('WFS_CLUSTER_CACHE', str(cache))
    data = _host_root('WFS_JOB_DATA_HOST', '/data/wfs/data') / tree / pid
    volumes = [
        {'name': 'release', 'hostPath': {'path': str(cache/digest), 'type': 'Directory'}},
        {'name': 'output', 'hostPath': {'path': str(data/'runs'/run_id), 'type': 'DirectoryOrCreate'}},
        {'name': 'scratch', 'emptyDir': {}},
        {'name': 'state', **({'hostPath': {'path': str(data/'checkpoints'), 'type': 'DirectoryOrCreate'}}
                             if binding['locked'] else {'emptyDir': {}})},
    ]
    mounts = [{'name': 'output', 'mountPath': '/outputs'}, {'name': 'state', 'mountPath': '/task-data'},
              {'name': 'scratch', 'mountPath': '/tmp'}]
    args = [digest, str(entry), str(limits['memory_mb']), str(limits['cpu_seconds']), str(limits['file_mb'])]
    values = {'WFS_TASK_ID': pid, 'WFS_RUN_ID': run_id, 'WFS_BUSINESS_DATE': record.get('business_date', ''),
              'WFS_EXECUTION_SOURCE': record.get('original_source') or record['source'],
              'WFS_CLUSTER_RUNTIME_ID': runtime, 'WFS_OUTPUT_DIR': '/outputs', 'WFS_TASK_DATA_DIR': '/task-data'}
    security = {'runAsUser': 0, 'runAsGroup': 0, 'privileged': False, 'allowPrivilegeEscalation': False,
                'readOnlyRootFilesystem': True, 'capabilities': {'drop': ['ALL']}}
    cpu = str(max(1, int(resources['cpu_percent'])) * 10) + 'm'
    memory = str(int(resources['memory_mb'])) + 'Mi'
    if limits['memory_mb']:
        memory = str(min(int(resources['memory_mb']), limits['memory_mb'])) + 'Mi'
    # Kubernetes requires exactly one value in a node field selector. Terms are ORed.
    node_terms = [
        {'matchFields': [{'key': 'metadata.name', 'operator': 'In', 'values': [node]}]}
        for node in nodes
    ]
    job = {'apiVersion': 'batch/v1', 'kind': 'Job', 'metadata': {'name': name, 'labels': {RUN_LABEL: run_id},
             'annotations': {DIGEST_LABEL: digest}},
           'spec': {'backoffLimit': 0, 'template': {'metadata': {'labels': {RUN_LABEL: run_id}}, 'spec': {
               'restartPolicy': 'Never', 'serviceAccountName': 'wfs-task',
               'automountServiceAccountToken': False, 'enableServiceLinks': False,
               'securityContext': {'seccompProfile': {'type': 'RuntimeDefault'}},
               'affinity': {'nodeAffinity': {'requiredDuringSchedulingIgnoredDuringExecution': {
                   'nodeSelectorTerms': node_terms}}},
               'volumes': volumes,
               'containers': [{'name': 'task', 'image': image,
                   'command': ['python', '-m', 'app.bootstrap.cluster_job_worker'], 'args': args,
                   'env': [{'name': k, 'value': v} for k, v in values.items()],
                   'envFrom': [{'secretRef': {'name': name}}],
                   'volumeMounts': mounts + [{'name': 'release', 'mountPath': '/release', 'readOnly': True},
                       {'name': 'release', 'mountPath': str(cache_mount/digest), 'readOnly': True}],
                   'securityContext': security,
                   'resources': {'requests': {'cpu': cpu, 'memory': memory}, 'limits': {'cpu': cpu, 'memory': memory}}}]
           }}}}
    if timeout:
        job['spec']['activeDeadlineSeconds'] = int(timeout)
    return job


def _ensure(client, kind, body, identity):
    name = body['metadata']['name']
    try:
        return client.call('POST', kind, body=body)
    except KubernetesError as error:
        if error.status != 409:
            raise
    resource = client.call('GET', kind, name)
    if (resource['metadata'].get('labels', {}).get(RUN_LABEL) != identity
            or resource['metadata'].get('annotations', {}).get(DIGEST_LABEL) != body['metadata']['annotations'][DIGEST_LABEL]
            or kind == 'secrets' and resource.get('data') != body['data']):
        raise RuntimeError('已有 Kubernetes 对象与当前执行不一致。')
    return resource


def _remove(client, kind, name, uid):
    client.call('DELETE', kind, name, body={'apiVersion': 'v1', 'kind': 'DeleteOptions',
                'propagationPolicy': 'Foreground', 'preconditions': {'uid': uid}}, optional=True)


def _cleanup(client, record):
    """Only retire objects for a durable terminal run and its original bundle."""
    from app.bootstrap.admission import store
    from app.bootstrap.operations import TERMINAL
    if record['status'] not in TERMINAL or not record.get('db_synced'):
        return
    run_id = record['run_id']
    name = job_name(run_id)
    for kind, field in [('jobs', 'cluster_job_uid'), ('secrets', 'cluster_secret_uid')]:
        obj = client.call('GET', kind, name, optional=True)
        if obj is None:
            continue
        meta = obj['metadata']
        if (meta.get('labels', {}).get(RUN_LABEL) != run_id
                or meta.get('annotations', {}).get(DIGEST_LABEL) != record['cluster_digest']
                or record.get(field) not in (None, '', meta['uid'])):
            logger.warning('Kubernetes %s %s is owned by a different execution', kind, name)
            continue
        _remove(client, kind, name, meta['uid'])
    with store() as db:
        db.execute('DELETE FROM settings WHERE key=?', (CLEANUP_PREFIX + run_id,))


def reconcile_cleanup():
    from app.bootstrap.admission import store
    from app.bootstrap.operations import read_run
    global _cleanup_cursor
    with store() as db:
        rows = db.execute('SELECT key FROM settings WHERE key LIKE ? AND key>? ORDER BY key LIMIT 20',
                          (CLEANUP_PREFIX + '%', _cleanup_cursor)).fetchall()
    _cleanup_cursor = rows[-1][0] if len(rows) == 20 else ''
    if rows:
        client = Client()
        try:
            for (key,) in rows:
                _cleanup(client, read_run(key[len(CLEANUP_PREFIX):]))
        finally:
            client.close()


def _finish(record, state, reason):
    from app.bootstrap.execution_requests import retry_result
    status = {0: 'success', -9: 'timed_out', -15: 'cancelled', -1: 'interrupted'}.get(state, 'failed')
    with scheduler_lease.dispatch_fence():
        result = update_run(record['run_id'], status=status, state=state, reason=reason, end_time=now())
    record.update(result)
    save_history(result)
    retry_result(result)


def _inspect_pod(client, job, record):
    """Only consume pods owned by this Job UID; never match another attempt's output."""
    from app.bootstrap import cluster_artifacts
    from app.bootstrap.timebase import business_time
    run_id = record['run_id']
    result = client.call('GET', 'pods', query={'labelSelector': RUN_LABEL + '=' + run_id})
    for pod in result['items']:
        if not any(o.get('uid') == job['metadata']['uid'] for o in pod['metadata'].get('ownerReferences', [])):
            continue
        node = pod['spec'].get('nodeName')
        status = pod.get('status', {})
        phase = status.get('phase')
        task = next((c for c in status.get('containerStatuses', []) if c['name'] == 'task'), {})
        state = task.get('state', {})
        running = state.get('running') if phase == 'Running' else None
        pod_state = 'pending'
        if phase in ('Failed', 'Succeeded') or 'terminated' in state:
            pod_state = 'finished'
        if running is not None:
            pod_state = 'running'
        changes = {}
        if node and record.get('execution_node') != node:
            if cluster_artifacts.enabled():
                cluster_artifacts.declare(run_id, record['pid'], record.get('source') == 'trial', node)
            changes.update(execution_node=node, artifact_node=node)
        if record.get('cluster_pod_state') != pod_state:
            changes['cluster_pod_state'] = pod_state
        # Short tasks may finish between observations. Kubernetes retains both
        # container timestamps on termination, including after a control handover.
        timing = running or state.get('terminated') or {}
        for field, key in (('startedAt', 'cluster_started_at'), ('finishedAt', 'cluster_finished_at')):
            if timing.get(field):
                try:
                    observed = business_time(timing[field]).isoformat(' ', timespec='seconds')
                except (TypeError, ValueError, OverflowError):
                    continue
                if record.get(key) != observed:
                    changes[key] = observed
        if changes:
            record.update(update_run(run_id, **changes))
        if phase not in ('Running', 'Failed', 'Succeeded'):
            continue
        if 'waiting' not in state and task.get('containerID'):
            limit = max(1, int(os.getenv('WFS_RUN_LOG_MAX_BYTES', str(5 * 1024 * 1024))))
            log = client.call('GET', 'pods', pod['metadata']['name'] + '/log',
                              query={'container': 'task', 'limitBytes': limit}, raw=True, optional=True)
            if log is not None:
                target = run_path(run_id, 'log')
                if not target.exists() or target.stat().st_size != len(log) or len(log) >= limit:
                    tmp = target.with_suffix('.kube.tmp')
                    tmp.write_bytes(log)
                    tmp.replace(target)
                origin = os.getenv('WFS_ARTIFACT_NODE')
                if origin and (record.get('cluster_log_node') != origin or record.get('cluster_log_size') != len(log)):
                    from app.bootstrap.cluster_logs import mark_written
                    mark_written(target)
                    record.update(update_run(run_id, cluster_log_node=origin, cluster_log_size=len(log)))
        return state.get('terminated', {}).get('exitCode')
    if record.get('cluster_pod_state') == 'running':
        record.update(update_run(run_id, cluster_pod_state='pending'))


def _observe(client, record, reservation):
    run_id = record['run_id']
    name = job_name(run_id)
    confirmation_deadline = time.monotonic() + 30
    last_error = None
    while True:
        try:
            with scheduler_lease.dispatch_fence():
                if runnings.is_cancelled(reservation) and not record.get('cluster_cancel_requested'):
                    record.update(update_run(run_id, cluster_cancel_requested=True))
            job = client.call('GET', 'jobs', name, optional=True)
            if job is None:
                if not record.get('cluster_job_uid') and time.monotonic() < confirmation_deadline:
                    time.sleep(2)
                    continue
                cancelled = record.get('cluster_cancel_requested')
                _finish(record, -15 if cancelled else -1,
                        '执行已取消。' if cancelled else '未找到原 Job，请核对业务结果。')
                break
            meta = job['metadata']
            if (meta.get('labels', {}).get(RUN_LABEL) != run_id
                    or meta.get('annotations', {}).get(DIGEST_LABEL) != record['cluster_digest']
                    or record.get('cluster_job_uid') not in (None, '', meta['uid'])):
                _finish(record, -1, '执行标识已变化，请核对业务结果。')
                return
            if not record.get('cluster_job_uid'):
                record.update(update_run(run_id, cluster_job_uid=meta['uid'], status='running'))
            exit_code = _inspect_pod(client, job, record)
            terminal = next((c for c in job.get('status', {}).get('conditions', [])
                             if c.get('status') == 'True' and c.get('type') in ('Complete', 'Failed')), None)
            if terminal:
                state = 0
                if terminal['type'] == 'Failed':
                    state = exit_code or 1
                    if record.get('cluster_cancel_requested'):
                        state = -15
                    elif terminal.get('reason') == 'DeadlineExceeded':
                        state = -9
                _finish(record, state, '' if not state else f'Job 结束：{terminal.get("reason") or state}')
                break
            if record.get('cluster_cancel_requested') and not meta.get('deletionTimestamp'):
                with scheduler_lease.dispatch_fence():
                    _remove(client, 'jobs', name, meta['uid'])
            touch_run(run_id)
            last_error = None
        except scheduler_lease.LeaseLost:
            return
        except Exception as exc:
            # Keep observing the same UID through control DB, log disk and API outages.
            # Returning a business failure here could trigger a retry while the Job is live.
            error = (type(exc).__name__, getattr(exc, 'status', None))
            if error != last_error:
                logger.warning('Kubernetes observation delayed for %s (%s, %s)', name, *error)
                last_error = error
        time.sleep(2)
    try:
        _cleanup(client, record)
    except Exception:
        logger.exception('Kubernetes cleanup deferred for %s', name)


def observe(record, reservation):
    client = Client()
    try:
        _observe(client, record, reservation)
    finally:
        client.close()
        runnings.remove(reservation)


def resume(record):
    reservation = runnings.adopt(record['pid'], record.get('group_name', ''))
    threading.Thread(target=observe, args=(record, reservation), name='kube-' + record['run_id'], daemon=True).start()


def run(record, reservation, child_env, policy, limits, timeout):
    from app.bootstrap.cluster_releases import ready_nodes
    from app.bootstrap.dispatch_control import wait_for_launch
    run_id = record['run_id']
    if 'WFS_TASK_CONNECTIONS_JSON' not in child_env:
        raise ValueError('跨节点任务需配置限定的业务连接授权。')
    if any(p.get('ssl_ca') for p in json.loads(child_env['WFS_TASK_CONNECTIONS_JSON']).values()):
        raise ValueError('含节点本地 CA 路径的业务连接尚需迁移到统一证书挂载。')
    client = Client()
    def submit():
        # Re-read placement and release readiness after any capacity wait. Once
        # submitted, the immutable Job keeps its node affinity through failover.
        digest, nodes = ready_nodes(record['pid'], record['code_version']['task_release'])
        job = specification(record, digest, nodes, policy['resources'], limits, timeout)
        secret = {'apiVersion': 'v1', 'kind': 'Secret', 'metadata': job['metadata'], 'immutable': True,
                  'data': {k: base64.b64encode(child_env[k].encode()).decode()
                           for k in ('WFS_TASK_CONNECTIONS_JSON', 'WFS_PARAMETERS_JSON')}}
        # Persist intent before transmission. Recovery observes this ID and never replays an uncertain write.
        record.update(update_run(run_id, cluster_job=job_name(run_id), cluster_digest=digest,
                                 output_layout='per-run-v1', start_time=now()))
        # Fail closed before Kubernetes can start a task whose intent only exists on this host.
        if not record.get('db_synced'):
            raise RuntimeError('执行意图未写入平台数据库，暂缓派发。')
        from app.bootstrap.admission import store
        with store() as db:
            db.replace('settings', ('key', 'payload'), (CLEANUP_PREFIX + run_id, '{}'))
        runnings.remote(reservation)
        with scheduler_lease.dispatch_fence():
            obj = _ensure(client, 'secrets', secret, run_id)
            secret_uid = obj['metadata']['uid']
        record.update(update_run(run_id, cluster_secret_uid=secret_uid))
        with scheduler_lease.dispatch_fence():
            obj = _ensure(client, 'jobs', job, run_id)
        record.update(update_run(run_id, cluster_job_uid=obj['metadata']['uid'], status='running'))
    try:
        try:
            wait_for_launch(reservation, record.get('queue_expires_at', ''), submit)
        except (requests.RequestException, KubernetesError) as exc:
            if not record.get('cluster_job') or isinstance(exc, KubernetesError) and exc.status < 500:
                if record.get('cluster_secret_uid') and not record.get('cluster_job_uid'):
                    _remove(client, 'secrets', job_name(run_id), record['cluster_secret_uid'])
                raise
        _observe(client, record, reservation)
    finally:
        client.close()
