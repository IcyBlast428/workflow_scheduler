"""Render a namespaced Kubernetes List from a site file, without accessing the cluster."""
import argparse
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit


def dns(value, *, subdomain=False):
    labels = value.split('.') if subdomain else [value]
    if len(value) > 253 or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in labels):
        raise ValueError(f'Invalid DNS name: {value!r}')
    return value


def mount(name, path, read_only=False):
    return {'name': name, 'mountPath': path, 'readOnly': read_only}


def secret_env(variable, secret, key=None):
    return {'name': variable, 'valueFrom': {'secretKeyRef': {'name': secret, 'key': key or variable}}}


def environment(values):
    return [{'name': key, 'value': value} for key, value in values.items()]


def render(site):
    namespace = dns(site['namespace'])
    host = dns(site['hostname'], subdomain=True)
    domain = dns(site.get('cluster_domain', 'cluster.local'), subdomain=True)
    nodes = site['nodes']
    if (not isinstance(nodes, dict) or len(nodes) < 2
            or not all(isinstance(node, str) for node in nodes.values())
            or len(set(nodes.values())) != len(nodes)):
        raise ValueError('Register at least two distinct execution nodes.')
    for alias, node in nodes.items():
        dns(alias)
        dns('wfs-control-' + alias)
        dns(node, subdomain=True)
        if len(node) > 63:
            raise ValueError('The node service supports node names up to 63 characters.')
    image = site['image']
    if not re.fullmatch(r'[^\s@]+@sha256:[a-f0-9]{64}', image):
        raise ValueError('Pin the application image to its immutable sha256 digest.')
    registry_url = site['release_registry']
    parsed = urlsplit(registry_url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Provide an HTTPS package registry URL without credentials.')
    tasks = site.get('pilot_tasks', [])
    pinned = site.get('pinned_tasks', {})
    if not isinstance(tasks, list) or not isinstance(pinned, dict):
        raise ValueError('pilot_tasks must be a list and pinned_tasks an object.')
    for pid in [*tasks, *pinned]:
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,199}', pid):
            raise ValueError('Use explicit task IDs for the pilot.')
    if any(pid not in tasks or node not in nodes.values() for pid, node in pinned.items()):
        raise ValueError('A pin needs an included pilot task and an enrolled node.')
    items = []

    def resource(kind, name, version='v1', **fields):
        item = {'apiVersion': version, 'kind': kind, 'metadata': {'name': name, 'namespace': namespace}, **fields}
        items.append(item)

    items.append({'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': namespace}})
    for role in ('control', 'agent', 'task'):
        image_auth = {'imagePullSecrets': [{'name': dns(site['image_pull_secret'])}]} if site.get('image_pull_secret') else {}
        resource('ServiceAccount', 'wfs-' + role, automountServiceAccountToken=role == 'control', **image_auth)
    rbac = 'rbac.authorization.k8s.io/v1'
    resource('Role', 'wfs-jobs', rbac, rules=[
        {'apiGroups': ['batch'], 'resources': ['jobs'], 'verbs': ['create', 'get', 'delete']},
        {'apiGroups': [''], 'resources': ['pods'], 'verbs': ['list']},
        {'apiGroups': [''], 'resources': ['pods/log'], 'verbs': ['get']},
        {'apiGroups': [''], 'resources': ['secrets'], 'verbs': ['create', 'get', 'delete']},
    ])
    resource('RoleBinding', 'wfs-jobs', rbac,
             subjects=[{'kind': 'ServiceAccount', 'name': 'wfs-control', 'namespace': namespace}],
             roleRef={'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': 'wfs-jobs'})
    resource('Service', 'wfs-control', spec={'selector': {'app': 'wfs-control'},
             'ports': [{'port': 8008, 'targetPort': 'web'}]})
    resource('Ingress', 'wfs-control', 'networking.k8s.io/v1', spec={
        'ingressClassName': dns(site['ingress_class']),
        'tls': [{'hosts': [host], 'secretName': 'wfs-ingress-tls'}],
        'rules': [{'host': host, 'http': {'paths': [{'path': '/', 'pathType': 'Prefix',
                    'backend': {'service': {'name': 'wfs-control', 'port': {'number': 8008}}}}]}}],
    })

    paths = {key: '/data/wfs/' + folder for key, folder in (
        ('data', 'data'), ('cache', 'jobs'), ('artifacts', 'artifacts'), ('logs', 'logs'),
    )}
    peers = {node: f'https://wfs-files-{alias}.{namespace}.svc.{domain}:9443' for alias, node in nodes.items()}
    shared = {'WFS_CLUSTER_RUNTIME_ID': image.split('@')[1], 'WFS_CLUSTER_RELEASE_BASE_URL': registry_url,
              'WFS_CLUSTER_CA': '/http-ca/ca.crt', 'WFS_CLUSTER_CACHE': paths['cache']}
    settings = {'WFS_ENV': 'production', 'WFS_STATE_BACKEND': 'gauss', 'WFS_DATA_DIR': paths['data'],
                'WFS_LOG_DIR': paths['logs'], 'PYTHONPATH': '/data/workflow_scheduler'}
    database = [{'secretRef': {'name': 'wfs-database'}}]
    for alias, node in nodes.items():
        tls_secret = f'wfs-peer-{alias}'
        cert_mount = mount('tls', '/tls', True)
        ca_mount = mount('http-ca', '/http-ca', True)
        artifact = {'WFS_ARTIFACT_NODE': node, 'WFS_ARTIFACT_PEERS': json.dumps(peers),
                    'WFS_ARTIFACT_ROOT': paths['artifacts'], 'WFS_ARTIFACT_CA': '/tls/ca.crt',
                    'WFS_ARTIFACT_CERT': '/tls/tls.crt', 'WFS_ARTIFACT_KEY': '/tls/tls.key'}
        def container(name, command, env, mounts, **extras):
            return {'name': name, 'image': image, 'command': command, 'env': env,
                    'volumeMounts': [*mounts, mount('tmp-' + name, '/tmp')],
                    'securityContext': {'allowPrivilegeEscalation': False, 'readOnlyRootFilesystem': True,
                                        'capabilities': {'drop': ['ALL']}}, **extras}

        def daemon(role, containers, disks):
            labels = {'app': 'wfs-' + role, 'wfs-node': alias}
            volumes = [{'name': key, 'hostPath': {'path': paths[key], 'type': 'Directory'}} for key in disks]
            if role == 'agent':
                volumes.append({'name': 'run-logs', 'hostPath': {
                    'path': paths['data'] + '/executions/logs', 'type': 'Directory'}})
            volumes.append({'name': 'tls', 'secret': {'secretName': tls_secret, 'defaultMode': 0o440}})
            volumes.append({'name': 'http-ca', 'configMap': {'name': 'wfs-http-ca'}})
            volumes.extend({'name': 'tmp-' + c['name'], 'emptyDir': {}} for c in containers)
            pod = {'serviceAccountName': 'wfs-' + role, 'automountServiceAccountToken': role == 'control',
                   'terminationGracePeriodSeconds': 120,
                   'affinity': {'nodeAffinity': {'requiredDuringSchedulingIgnoredDuringExecution': {
                       'nodeSelectorTerms': [{'matchFields': [{'key': 'metadata.name', 'operator': 'In', 'values': [node]}]}]}}},
                   'securityContext': {'runAsUser': 0, 'runAsGroup': 0,
                                       'seccompProfile': {'type': 'RuntimeDefault'}},
                   'containers': containers, 'volumes': volumes}
            resource('DaemonSet', f'wfs-{role}-{alias}', 'apps/v1',
                     spec={'selector': {'matchLabels': labels}, 'template': {'metadata': {'labels': labels}, 'spec': pod}})

        control_env = {**settings, **shared, **artifact, 'WFS_COOKIE_SECURE': 'true', 'WFS_SCHEDULER_HA': 'true',
                       'WFS_CLUSTER_NODES': ','.join(nodes.values()), 'WFS_JOB_IMAGE': image,
                       'WFS_JOB_NAMESPACE': namespace, 'WFS_JOB_TASKS': ','.join(tasks),
                       'WFS_JOB_PINNED_NODES': json.dumps(pinned),
                       'WFS_JOB_CACHE_HOST': paths['cache'], 'WFS_JOB_DATA_HOST': paths['data']}
        control = container('control', ['python', 'scripts/cluster_control.py'], environment(control_env),
            [cert_mount, ca_mount, *[mount(key, path) for key, path in paths.items()]], envFrom=[*database, {'secretRef': {'name': 'wfs-control'}}],
            ports=[{'name': 'web', 'containerPort': 8008}],
            readinessProbe={'httpGet': {'path': '/api/user/ready', 'port': 'web'}, 'periodSeconds': 5, 'timeoutSeconds': 8})
        daemon('control', [control], paths)

        node_env = {**shared, 'WFS_CLUSTER_NODE_NAME': node, 'WFS_CLUSTER_CONTROL_URL': 'https://' + host}
        # Only the node's own bearer token is available to its synchronization process.
        release = container('releases', ['python', 'scripts/cluster_node.py'],
            [*environment(node_env), secret_env('WFS_CLUSTER_NODE_TOKEN', f'wfs-node-{alias}'),
             secret_env('WFS_CLUSTER_REGISTRY_TOKEN', 'wfs-registry-reader')],
            [mount('cache', paths['cache']), ca_mount])
        script = ['python', '-m', 'scripts.cluster_artifact_node']
        serve = container('files', [*script, 'serve'],
            environment({**settings, **artifact, 'WFS_NODE_RUN_LOGS': '/node-run-logs'}),
            [cert_mount, mount('artifacts', paths['artifacts']), mount('run-logs', '/node-run-logs', True)],
            envFrom=database,
            ports=[{'name': 'peer', 'containerPort': 9443}],
            readinessProbe={'tcpSocket': {'port': 'peer'}, 'periodSeconds': 10})
        sync = container('copy', [*script, 'sync'], environment({**settings, **artifact}),
            [cert_mount, mount('data', paths['data']), mount('artifacts', paths['artifacts']), mount('logs', paths['logs'])],
            envFrom=database)
        daemon('agent', [release, serve, sync], paths)
        resource('Service', 'wfs-files-' + alias,
                 spec={'selector': {'app': 'wfs-agent', 'wfs-node': alias}, 'ports': [{'name': 'peer', 'port': 9443, 'targetPort': 'peer'}]})
    return {'apiVersion': 'v1', 'kind': 'List', 'items': items}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('site', type=Path)
    args = parser.parse_args()
    try:
        manifest = render(json.loads(args.site.read_text(encoding='utf-8')))
    except (OSError, KeyError, ValueError, TypeError) as exc:
        parser.error(str(exc))
    json.dump(manifest, sys.stdout, indent=2)
    print()


if __name__ == '__main__':
    main()
