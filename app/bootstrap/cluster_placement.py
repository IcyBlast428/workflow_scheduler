"""Shared, revisioned task-to-node bindings for Kubernetes execution."""
import json
import os

from app.bootstrap.admission import store
from app.bootstrap.cluster_releases import node_names
from app.bootstrap.task_packages import PackageError


PREFIX = 'cluster-placement:'


def selected(pid):
    tasks = {value.strip() for value in os.getenv('WFS_JOB_TASKS', '').split(',')}
    return pid in tasks or '*' in tasks


def deployment_pins():
    return json.loads(os.getenv('WFS_JOB_PINNED_NODES', '{}'))


def _stored(db, pid):
    row = db.execute('SELECT payload FROM settings WHERE key=?', (PREFIX + pid,)).fetchone()
    return json.loads(row[0]) if row else {}


def _saved_nodes(saved):
    if 'nodes' in saved:
        return saved['nodes']
    return [saved['node']] if saved.get('node') else []


def required_nodes(pid):
    fixed = deployment_pins().get(pid)
    if fixed:
        return [fixed]
    with store() as db:
        return _saved_nodes(_stored(db, pid))


def ready_candidates(ready, allowed):
    return sorted(set(ready).intersection(allowed) if allowed else set(ready))


def node_label(nodes):
    names = '、'.join(nodes[:3])
    return f'{names} 等 {len(nodes)} 个节点' if len(nodes) > 3 else names


def _binding(pid, saved, fixed):
    nodes = [fixed] if fixed else _saved_nodes(saved)
    return {'eligible': selected(pid), 'nodes': nodes, 'node': nodes[0] if nodes else None, 'locked': bool(fixed),
            'revision': saved.get('revision', 0)}


def bindings(pids):
    keys = {PREFIX + pid: pid for pid in pids}
    if not keys:
        return {}
    pins = deployment_pins()
    placeholders = ','.join('?' for _ in keys)
    with store() as db:
        saved = {keys[key]: json.loads(value) for key, value in
                 db.execute(f'SELECT key,payload FROM settings WHERE key IN ({placeholders})', tuple(keys))}
    return {pid: _binding(pid, saved.get(pid, {}), pins.get(pid)) for pid in keys.values()}


def set_binding(pid, nodes, revision):
    members = set(node_names())
    if deployment_pins().get(pid):
        raise PackageError('部署配置已固定此任务的节点。', 409)
    if not isinstance(nodes, list) or any(not isinstance(name, str) or not name for name in nodes):
        raise PackageError('请提供有效的执行节点列表。')
    requested = set(nodes)
    if type(revision) is not int or revision < 0:
        raise PackageError('节点绑定版本无效。')
    with store() as db:
        db.execute('BEGIN')
        saved = _stored(db, pid)
        if revision != saved.get('revision', 0):
            raise PackageError('节点绑定已被修改，请刷新后重试。', 409)
        old = set(_saved_nodes(saved))
        additions = requested - old
        if (not members or not selected(pid)) and (not old or additions):
            raise PackageError('此任务尚未启用 Kubernetes 调度。', 409)
        if additions - members:
            raise PackageError('请选择已接入的执行节点。')
        if old != requested:
            ordered = sorted(requested)
            # During a rolling deployment, a single-node controller will use one
            # of the allowed nodes. A null fallback here would enable every node.
            saved = {'nodes': ordered, 'node': ordered[0] if ordered else None, 'revision': revision + 1}
            db.replace('settings', ('key', 'payload'), (PREFIX + pid, json.dumps(saved)))
    return _binding(pid, saved, None)
