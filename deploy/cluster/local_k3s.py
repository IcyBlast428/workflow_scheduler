"""Create an isolated K3s fixture, import a pinned runtime, or remove that fixture."""
import argparse
import json
import os
import re
import secrets
import subprocess
import tempfile
import time

OWNER = 'cluster-acceptance'
K3S = 'rancher/k3s:v1.32.13-k3s1'
DEMO_NODE_PORT = 30018


def docker(*args, check=True, stdin=None):
    return subprocess.run(['docker', *args], stdin=stdin, stdout=subprocess.PIPE,
                          check=check, timeout=300).stdout


def names(server):
    if not re.fullmatch(r'wfs-accept-[a-z0-9]{4,32}-a', server):
        raise ValueError('Expected the server name printed by create.')
    network = server[:-2]
    return network, [network + '-' + suffix for suffix in 'abc']


def check_owned(name, network, *, container=False, ours=False):
    args = ('container', 'inspect') if container else ('network', 'inspect')
    entry, = json.loads(docker(*args, name))
    labels = entry['Config']['Labels'] if container else entry['Labels']
    if labels.get('wfs.purpose') != OWNER or (ours and labels.get('wfs.fixture') != network):
        raise ValueError(f'Refusing to operate on unowned resource {name}.')
    if container and (entry['Name'] != '/' + name or set(entry['NetworkSettings']['Networks']) != {network}):
        raise ValueError(f'Unexpected container name or Docker network for {name}.')
    return entry


def create(web_port=None):
    if web_port is not None and not 1024 <= web_port <= 65535:
        raise ValueError('Choose a loopback port between 1024 and 65535.')
    network = 'wfs-accept-' + secrets.token_hex(6)
    server = network + '-a'
    _, nodes = names(server)
    labels = ['--label', 'wfs.purpose=' + OWNER, '--label', 'wfs.fixture=' + network]
    docker('network', 'create', *labels, network)
    made = []
    try:
        token = secrets.token_urlsafe(32)
        for node in nodes:
            role = (['server', '--disable=traefik', '--disable=servicelb', '--disable=metrics-server']
                    if node == server else ['agent'])
            args = ['run', '--detach', '--privileged', '--network', network, '--name', node,
                    '--hostname', node, *labels, '--tmpfs', '/run', '--tmpfs', '/var/run',
                    '-e', 'K3S_TOKEN']
            if node != server:
                args += ['-e', 'K3S_URL=https://' + server + ':6443']
            elif web_port is not None:
                args += ['--publish', f'127.0.0.1:{web_port}:{DEMO_NODE_PORT}']
            # Only these disposable nodes get privileged Docker access. No host
            # directories, Docker socket or publicly bound API ports are used.
            args += [K3S, *role]
            # Keep the randomly generated join secret out of exception text.
            result = subprocess.run(['docker', *args], env={**os.environ, 'K3S_TOKEN': token},
                                    capture_output=True, timeout=240)
            if result.returncode:
                raise RuntimeError(f'Could not start {node}: ' + result.stderr.decode(errors='replace').replace(token, '***'))
            made.append(node)
        until = time.monotonic() + 180
        while time.monotonic() < until:
            result = subprocess.run(['docker', 'exec', server, 'kubectl', 'get', 'nodes', '-o', 'json'],
                                    capture_output=True, timeout=20)
            if result.returncode == 0:
                items = json.loads(result.stdout)['items']
                ready = {item['metadata']['name'] for item in items if any(
                    row['type'] == 'Ready' and row['status'] == 'True' for row in item['status']['conditions'])}
                if ready == set(nodes):
                    kube = ('exec', server, 'kubectl', '-n', 'kube-system')
                    docker(*kube, 'wait', '--for=create', 'deployment/coredns', '--timeout=45s')
                    docker(*kube, 'rollout', 'status', 'deployment/coredns', '--timeout=120s')
                    print(server)
                    return
            time.sleep(2)
        raise RuntimeError('Three K3s nodes did not become Ready in 180 seconds.')
    except BaseException:
        for node in reversed(made):
            check_owned(node, network, container=True, ours=True)
            docker('container', 'rm', '-fv', node)
        check_owned(network, network, ours=True)
        docker('network', 'rm', network)
        raise


def remove(server):
    network, nodes = names(server)
    entry = check_owned(network, network, ours=True)
    members = {v['Name'] for v in (entry.get('Containers') or {}).values()}
    if members - set(nodes):
        raise ValueError('Another container is using this network. Finish the active acceptance test first.')
    for node in nodes:
        check_owned(node, network, container=True, ours=True)
    docker('container', 'rm', '-fv', *nodes)
    docker('network', 'rm', network)


def import_image(server, image):
    network, nodes = names(server)
    check_owned(network, network)
    for node in nodes:
        check_owned(node, network, container=True)
    if not re.fullmatch(r'[a-z0-9][a-z0-9._/:-]*:[A-Za-z0-9_][A-Za-z0-9._-]{0,127}', image):
        raise ValueError('Pass a local Docker image with an explicit tag.')
    repo = image.rsplit(':', 1)[0]
    host = repo.split('/', 1)[0]
    full = image if '/' in repo and ('.' in host or ':' in host or host == 'localhost') else (
        'docker.io/' + ('' if '/' in repo else 'library/') + image)
    source, = json.loads(docker('image', 'inspect', image))
    if source['Os'] != 'linux':
        raise ValueError('Linux containers are required.')
    expected = None
    with tempfile.TemporaryFile() as archive:
        subprocess.run(['docker', 'save', image], stdout=archive, check=True, timeout=240)
        for node in nodes:
            archive.seek(0)
            cmd = ['exec', node, 'ctr', '-n', 'k8s.io', 'images']
            docker('exec', '-i', node, 'ctr', '-n', 'k8s.io', 'images', 'import', '--digests', '-', stdin=archive)
            rows = docker(*cmd, 'ls', 'name==' + full).decode().splitlines()
            digests = [cols[2] for row in rows if len(cols := row.split()) >= 3 and cols[0] == full]
            if len(digests) != 1 or not re.fullmatch(r'sha256:[0-9a-f]{64}', digests[0]):
                raise RuntimeError(f'Cannot resolve the imported OCI manifest for {full} on {node}.')
            pinned = full.rsplit(':', 1)[0] + '@' + digests[0]
            if expected and pinned != expected:
                raise RuntimeError('Nodes imported different manifests.')
            expected = pinned
            # A digest-only entry created by --digests is not necessarily the
            # named repository@digest reference kubelet needs for an offline Job.
            docker(*cmd, 'tag', '--force', full, pinned)
            docker('exec', node, 'crictl', 'inspecti', pinned)
    print(expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest='command', required=True)
    create_command = cmds.add_parser('create')
    create_command.add_argument('--web-port', type=int, help='Expose the demo NodePort on local loopback.')
    cleanup = cmds.add_parser('cleanup')
    cleanup.add_argument('--server', required=True)
    image = cmds.add_parser('import')
    image.add_argument('--server', required=True)
    image.add_argument('--image', required=True)
    args = parser.parse_args()
    endpoint = os.environ.get('DOCKER_HOST') or docker('context', 'inspect', '--format',
                                                       '{{.Endpoints.docker.Host}}').decode().strip()
    if not endpoint.startswith(('unix://', 'npipe://')):
        parser.error('Choose a local Docker Engine socket or Docker Desktop named pipe.')
    if args.command == 'create':
        create(args.web_port)
    elif args.command == 'cleanup':
        remove(args.server)
    else:
        import_image(args.server, args.image)


if __name__ == '__main__':
    main()
