"""Current placement from durable cluster heartbeats and observed Kubernetes Pods."""
import json
import os

from app.bootstrap.admission import store
from app.bootstrap.cluster_releases import node_names, node_resources
from app.bootstrap.database import GaussDB
from app.bootstrap.scheduler_lease import KEY as LEASE_KEY


ACTIVE_LIMIT = 200
RESOURCE_SAMPLE_TTL_SECONDS = 30


def _topology(*, history=False):
    names = node_names()
    if not names:
        return None

    node_keys = {name: 'cluster-node:' + name for name in names}
    keys = (LEASE_KEY, *node_keys.values())
    placeholders = ','.join('?' for _ in keys)
    with store() as db:
        observed_at = float(db.execute('SELECT EXTRACT(EPOCH FROM clock_timestamp())').fetchone()[0])
        rows = db.execute(f'SELECT key,payload FROM settings WHERE key IN ({placeholders})', keys)
        telemetry = {key: json.loads(payload) for key, payload in rows}
        if history:
            from app.bootstrap import cluster_resource_history
            samples = cluster_resource_history.read_samples(db, names, observed_at)
            end = cluster_resource_history.wall_time(observed_at)

    cutoff = observed_at - int(os.getenv('WFS_CLUSTER_HEARTBEAT_TTL', '90'))
    resource_cutoff = max(cutoff, observed_at - RESOURCE_SAMPLE_TTL_SECONDS)
    nodes = {}
    for name, key in node_keys.items():
        heartbeat = telemetry.get(key, {})
        at = heartbeat.get('at', 0)
        nodes[name] = {'name': name, 'online': at >= cutoff, 'runs': [],
                       'resources': node_resources(heartbeat.get('resources')) if at >= resource_cutoff else None}
        if history:
            nodes[name]['timeline'] = cluster_resource_history.timeline(samples[name], nodes[name]['resources'], end)
    # Web workers only identify themselves as leader while both their owner and epoch
    # match the current database lease. The placement of a task is independent of it.
    lease = telemetry.get(LEASE_KEY, {})
    local_node = os.getenv('WFS_ARTIFACT_NODE')
    owner = os.getenv('WFS_SCHEDULER_LEASE_OWNER')
    leader = None
    if (local_node in nodes and owner and lease.get('owner') == owner
            and str(lease.get('epoch')) == os.getenv('WFS_SCHEDULER_EPOCH')
            and lease.get('until', 0) > observed_at):
        leader = local_node

    result = {'nodes': list(nodes.values()), 'leader': leader}
    if history:
        result['window_end'] = end.isoformat(' ', timespec='seconds')
    return result


def placement_nodes():
    topology = _topology()
    return [{'name': node['name'], 'online': node['online']}
            for node in topology['nodes']] if topology else []


def snapshot(*, history=False):
    result = _topology(history=history)
    if result is None:
        return None
    nodes = {node['name']: node for node in result['nodes']}
    with GaussDB() as db:
        executions = db.execute_query_sql("""
            SELECT run_id,pid,status,payload FROM wfs_state_journal_journal
            WHERE status IN ('queued','running')
            ORDER BY created_at DESC,run_id DESC LIMIT ?
        """, params=(ACTIVE_LIMIT + 1,))
    pending = 0
    for run_id, pid, status, payload in executions[:ACTIVE_LIMIT]:
        record = json.loads(payload)
        if record.get('execution_backend') != 'kubernetes' and not record.get('cluster_job'):
            continue
        node = nodes.get(record.get('execution_node'))
        phase = record.get('cluster_pod_state')
        if status == 'running' and node is not None and phase == 'running':
            node['runs'].append({'run_id': run_id, 'pid': pid, 'task_name': record.get('task_name') or pid,
                                 'start_time': record.get('cluster_started_at') or record.get('start_time') or ''})
        elif phase != 'finished':
            pending += 1

    result.update(pending=pending, truncated=len(executions) > ACTIVE_LIMIT)
    return result
