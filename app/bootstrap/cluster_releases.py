"""Desired release state, cluster inventory and single-scheduler activation."""
import hmac
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path

from app.bootstrap import cluster_bundle as bundles
from app.bootstrap import task_packages as packages

log = logging.getLogger(__name__)
_restore_locks = [threading.Lock() for _ in range(32)]


def node_names():
    value = os.environ.get('WFS_CLUSTER_NODES', '').strip()
    if not value:
        return []
    names = [part.strip() for part in value.split(',')]
    if len(names) < 2 or len(set(names)) != len(names) or any(
        not re.fullmatch(r'[a-z0-9][a-z0-9.-]{0,62}', name) for name in names
    ):
        raise packages.PackageError('集群节点名配置无效。', 503)
    return names


def authenticated(node, token):
    names = node_names()
    if node not in names or not token:
        return False
    tokens = json.loads(os.environ.get('WFS_CLUSTER_NODE_TOKENS', '{}'))
    if not isinstance(tokens, dict) or any(not isinstance(tokens.get(n), str) or len(tokens[n]) < 32 for n in names):
        return False
    return len({tokens[n] for n in names}) == len(names) and hmac.compare_digest(tokens[node].encode(), token.encode())


def execution_references():
    from app.bootstrap.admission import store
    from app.bootstrap.database import GaussDB
    pinned = set()
    with store() as db:
        for pid, raw in db.execute("SELECT pid,payload FROM work_requests WHERE status IN ('pending','dispatching','unknown')"):
            pinned.add((pid, json.loads(raw).get('version')))
    with GaussDB() as db:
        for pid, raw in db.execute_query_sql("SELECT pid,payload FROM wfs_executions WHERE status IN ('running','queued')"):
            run = json.loads(raw)
            pinned.add((pid, (run.get('code_version') or {}).get('task_release') or run.get('requested_version')))
    return pinned


def catalog():
    pinned = execution_references()
    wanted = {}
    for task in packages.registry().values():
        state = task.get('cluster_release') or {}
        if task.get('active_version') and not task.get('deleted_at'):
            pinned.add((task['pid'], task['active_version']))
        for version, checksum in (state.get('versions') or {}).items():
            current = not task.get('deleted_at') and version in (task.get('active_version'), state['version'])
            if not current and (task['pid'], version) not in pinned:
                continue
            wanted[task['pid'], version] = {'pid': task['pid'], 'version': version, 'digest': checksum,
                                            'generation': state['generation'] if version == state['version'] else 0}
    # Include adopted releases and unpublished trial candidates; neither changes the active pointer.
    extra = [pair for pair in pinned if pair not in wanted and isinstance(pair[1], str) and packages.VERSION.fullmatch(pair[1])]
    for (pid, version), data in packages.release_records(extra).items():
        if data.get('cluster_bundle') and data['status'] in ('ready', 'applied'):
            wanted[pid, version] = {'pid': pid, 'version': version, 'digest': data['cluster_bundle'], 'generation': 0}
    return list(wanted.values())


def node_resources(value):
    if not isinstance(value, dict) or value.get('scope') not in ('host', 'cgroup'):
        return None
    resources = {'scope': value['scope']}
    for key in ('cpu', 'memory'):
        percent = value.get(key)
        resources[key] = round(percent, 1) if type(percent) in (int, float) and 0 <= percent <= 100 else None
    return resources


def node_record(node, body):
    from app.bootstrap.admission import store
    key = 'cluster-node:' + node
    with store() as db:
        db.execute('BEGIN')
        row = db.execute('SELECT payload FROM settings WHERE key=?', (key,)).fetchone()
        if body.get('register') is True:
            record = {'session': uuid.uuid4().hex, 'ready': []}
        else:
            record = json.loads(row[0]) if row else {}
            if not record or body.get('session') != record['session']:
                raise packages.PackageError('节点会话已被替换。', 409)
            values = body.get('ready')
            if not isinstance(values, list) or len(values) > 10000:
                raise packages.PackageError('节点就绪清单无效。')
            for item in values:
                if not isinstance(item, dict) or set(item) != {'digest', 'generation'} or not isinstance(item['digest'], str) or not re.fullmatch(r'[a-f0-9]{64}', item['digest']) or type(item['generation']) is not int:
                    raise packages.PackageError('节点就绪项无效。')
            record['ready'] = values
        resources = node_resources(body.get('resources'))
        if resources is None:
            record.pop('resources', None)
        else:
            record['resources'] = resources
        record['at'] = float(db.execute('SELECT EXTRACT(EPOCH FROM clock_timestamp())').fetchone()[0])
        if resources is not None:
            from app.bootstrap.cluster_resource_history import append_sample
            append_sample(db, node, record['at'], resources)
        db.replace('settings', ('key', 'payload'), (key, json.dumps(record)))
    return record['session']


def _ready(checksum, generation=None):
    from app.bootstrap.admission import store
    names = node_names()
    found = []
    with store() as db:
        now = float(db.execute('SELECT EXTRACT(EPOCH FROM clock_timestamp())').fetchone()[0])
        cutoff = now - int(os.environ.get('WFS_CLUSTER_HEARTBEAT_TTL', '90'))
        for node in names:
            row = db.execute('SELECT payload FROM settings WHERE key=?', ('cluster-node:' + node,)).fetchone()
            if row:
                record = json.loads(row[0])
                if record['at'] >= cutoff and any(i['digest'] == checksum and (
                    generation is None or i['generation'] == generation
                ) for i in record['ready']):
                    found.append(node)
    return found


def ready_nodes(pid, version):
    state = packages.task(pid).get('cluster_release') or {}
    checksum = state.get('versions', {}).get(version, '')
    if not checksum and version:
        data = packages.release(pid, version)
        if data['status'] in ('ready', 'applied'):
            checksum = data.get('cluster_bundle', '')
    return checksum, _ready(checksum) if checksum else []


def quorum(state):
    return len(_ready(state['digest'], state['generation'])) >= len(node_names()) // 2 + 1


def same_request(record, version, revision, actor, rollback, reason):
    state = record.get('cluster_release', {})
    return (state.get('request_revision'), state.get('version'), state.get('actor'),
            state.get('rollback'), state.get('reason')) == (revision, version, actor, rollback, reason.strip())


def _durable_bundle(data):
    checksum = data.get('cluster_bundle')
    if not checksum:
        # Releases prepared before opting in use the original validated source.
        checksum = bundles.upload(packages.release_dir(data['pid'], data['version']), data)
        from app.bootstrap.database import GaussDB
        with GaussDB() as db:
            db.begin_transaction()
            try:
                key = (data['pid'], data['version'])
                rows = db.execute_query_sql('SELECT payload FROM wfs_task_releases WHERE pid=? AND version=? FOR UPDATE', params=key)
                latest = json.loads(rows[0][0]) if rows else {}
                if latest.get('cluster_bundle') == checksum:
                    db.set_commit()
                    return checksum
                if latest != data:
                    raise packages.PackageError('版本在登记过程中发生变化，请重新预览。', 409)
                latest['cluster_bundle'] = checksum
                db.execute_sql('UPDATE wfs_task_releases SET payload=? WHERE pid=? AND version=?',
                               params=(json.dumps(latest, ensure_ascii=False), *key))
                db.set_commit()
            except Exception:
                db.set_rollback()
                raise
        data['cluster_bundle'] = checksum
    return checksum


def adopt(pid, apply=False):
    """Register existing code and in-flight versions without changing schedules or release history."""
    if not node_names():
        raise packages.PackageError('请先配置试点集群。', 409)
    record = packages.task(pid)
    if record.get('pending') or record.get('deleted_at') or not record.get('active_version'):
        raise packages.PackageError('仅支持具有稳定生效版本的任务。', 409)
    versions = {record['active_version']}
    versions.update(v for p, v in execution_references() if p == pid and v)
    results = []
    for version in sorted(versions):
        data = packages.release(pid, version)
        if data.get('cluster_bundle'):
            results.append({'version': version, 'digest': data['cluster_bundle'], 'state': 'registered'})
            continue
        root = packages.release_dir(pid, version)
        if data['status'] not in ('ready', 'applied') or not data.get('python') or not (root/data['python']).is_file():
            raise packages.PackageError('版本的本地环境不完整，请在原节点恢复或重新准备。', 409)
        if apply:
            checksum = _durable_bundle(data)
            from app.bootstrap.operations import audit
            audit('cluster-migration', 'adopt-release', pid, details=version + ' ' + checksum)
        else:
            with tempfile.TemporaryFile() as stream:
                checksum = bundles.build(root, data, stream)
        results.append({'version': version, 'digest': checksum, 'state': 'registered' if apply else 'verified'})
    return results


def request(record, data, actor, rollback, reason):
    state = record.get('cluster_release') or {}
    versions = dict(state.get('versions', {}))
    active = record.get('active_version')
    if active and active not in versions:
        versions[active] = _durable_bundle(packages.release(record['pid'], active))
    checksum = _durable_bundle(data)
    version = data['version']
    if versions.get(version, checksum) != checksum:
        raise packages.PackageError('相同任务版本不能覆盖之前发布的执行包。', 409)
    versions[version] = checksum
    record['cluster_release'] = {
        'generation': state.get('generation', 0) + 1, 'versions': versions, 'version': version,
        'digest': checksum, 'state': 'waiting', 'actor': actor, 'rollback': rollback,
        'reason': reason.strip(), 'request_revision': record['revision']
    }
    return packages._write_task(record, expected=record['revision'])


def ensure_scheduler_release(pid, version):
    """Recover original registry paths on a scheduler whose local disk was lost."""
    # Dispatch, recovery and a concurrent publish can request the same environment.
    with _restore_locks[hash((pid, version)) % len(_restore_locks)]:
        return _ensure_local(pid, version)


def _ensure_local(pid, version):
    root = packages.release_dir(pid, version)
    data = packages.release(pid, version)
    if (root / data['python']).is_file() and (root / 'code').is_dir() and not (root / '.cluster-restoring').exists():
        return root
    checksum = data.get('cluster_bundle')
    if not checksum:
        raise packages.PackageError('该历史版本尚无可恢复的执行包。', 409)
    cache = Path(os.environ['WFS_CLUSTER_CACHE']).resolve() / checksum
    if not bundles.verify_cached(cache, checksum):
        # A standby may start before any node can reach its HTTP control plane.
        # Use a private temporary cache instead of racing a node agent's writes.
        root.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root.parent) as work:
            private = Path(work) / checksum
            bundles.prepare_cache(private, checksum)
            return _restore(root, private, data)
    return _restore(root, cache, data)


def _restore(root, cache, data):
    python = packages._path(data['python'])
    env_name = Path(python).parts[0]
    if not re.fullmatch(r'environment-[a-f0-9]+', env_name):
        raise packages.PackageError('版本解释器目录无效。', 409)
    root.parent.mkdir(parents=True, exist_ok=True)
    if not root.exists():
        with tempfile.TemporaryDirectory(dir=root.parent) as staging:
            recovered = Path(staging) / 'release'
            recovered.mkdir()
            for part in ('code', 'shared-sdk'):
                if (cache / part).exists():
                    shutil.copytree(cache / part, recovered / part)
            shutil.copy2(cache / '.release.json', recovered / '.release.json')
            if (cache / 'dependency-bundle.json').exists():
                info = json.loads((cache / 'dependency-bundle.json').read_text(encoding='utf-8'))
                directory = packages._path(info['directory'])
                if '/' in directory or not directory.startswith('dependency-wheels-'):
                    raise packages.PackageError('依赖归档目录无效。')
                shutil.copytree(cache / 'wheelhouse', recovered / directory)
                for name in ('dependency-bundle.json', 'dependencies.reproducible.txt', 'dependencies.lock.txt', 'dependencies.requested.txt'):
                    shutil.copy2(cache / name, recovered / name)
            (recovered / '.cluster-restoring').touch()
            os.replace(recovered, root)
    if packages._checksum(packages._manifest(root / 'code')) != data['checksum']:
        raise packages.PackageError('协调节点上的任务代码与已发布版本不符。', 409)
    # Build at its final location; venv scripts use absolute interpreter paths.
    bundles._install(cache, root / env_name)
    if os.name != 'nt':
        for path in (root / 'code').rglob('*'):
            path.chmod(0o555 if path.is_dir() else 0o444)
        (root / 'code').chmod(0o555)
    (root / '.cluster-restoring').unlink(missing_ok=True)
    return root


def check_publisher(record):
    from app.bootstrap.permissions import user_record
    from app.bootstrap.release_controls import publisher_allowed
    from app.bootstrap.task_access import for_task
    actor = record['cluster_release']['actor']
    user = user_record(actor)
    if not user or not user.get('enabled') or not publisher_allowed(actor) or 'publish' not in for_task(user, record['pid'], record.get('group_name')):
        raise packages.PackageError('发布账户的授权已变化。', 403)


def reconcile():
    names = node_names()
    if not names:
        return
    for pid, record in packages.registry().items():
        state = record.get('cluster_release', {})
        if state.get('state') != 'waiting' or record.get('deleted_at') or record.get('pending'):
            continue
        if not quorum(state):
            continue
        try:
            check_publisher(record)
            ensure_scheduler_release(pid, state['version'])
            packages.publish(pid, state['version'], record['revision'], state['actor'],
                             state['rollback'], state['reason'], cluster_generation=state['generation'])
        except packages.PackageError as exc:
            if exc.status >= 500:
                log.warning('Cluster activation deferred for %s: %s', pid, exc)
                continue
            current = packages.task(pid)
            if current.get('cluster_release') == state and current['revision'] == record['revision']:
                current['cluster_release'] = {**state, 'state': 'blocked', 'message': str(exc)}
                packages._write_task(current, expected=current['revision'])
        except Exception:
            log.exception('Cluster activation will retry for %s', pid)


def start():
    if node_names():
        def monitor():
            while True:
                try:
                    reconcile()
                except Exception:
                    log.exception('Cluster release reconciliation deferred')
                time.sleep(5)
        threading.Thread(target=monitor, name='wfs-cluster-releases', daemon=True).start()
