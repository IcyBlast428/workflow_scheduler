"""Three independent node disks, real mutual TLS, and the normal output API."""
from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
import json
import os
from pathlib import Path
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch

import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from werkzeug.serving import make_server

import test_local_integration
from app.bootstrap import artifact_workspace, cluster_artifacts, task_artifacts
from app.bootstrap.operations import create_run, update_run
from app.bootstrap.task_source import SourceError
from scripts.cluster_artifact_node import peer_app


def certificates(root):
    now = datetime.now(timezone.utc)
    def name(value):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, value)])

    def certificate(subject, issuer, key):
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1)))

    authority = ec.generate_private_key(ec.SECP256R1())
    ski = x509.SubjectKeyIdentifier.from_public_key(authority.public_key())
    aki = x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ski)
    ca = (certificate(name('CA'), name('CA'), authority)
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(ski, critical=False)
          .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True)
          .sign(authority, hashes.SHA256()))
    peer = ec.generate_private_key(ec.SECP256R1())
    cert = (certificate(name('peer'), name('CA'), peer)
            .add_extension(aki, critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address('127.0.0.1'))]), critical=False)
            .sign(authority, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (root / 'ca.pem').write_bytes(ca.public_bytes(pem))
    (root / 'peer.pem').write_bytes(cert.public_bytes(pem))
    (root / 'key.pem').write_bytes(peer.private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return tuple(str(root / f) for f in ('ca.pem', 'peer.pem', 'key.pem'))


class ClusterArtifactTests(unittest.TestCase):
    def test_published_task_writes_reports_without_editing_its_release(self):
        import test_task_packages as package_tests
        from test_task_artifacts import task_loader_stage
        from app.bootstrap import core, task_loader
        from app.bootstrap.operations import list_runs
        fixture = package_tests.PackageTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            'WFS_ARTIFACT_NODE': 'a', 'WFS_ARTIFACT_ROOT': tmp,
            'WFS_ARTIFACT_PEERS': '{"a":"https://127.0.0.1","b":"https://b.internal"}',
        }):
            main = """import os
from pathlib import Path
assert 'WFS_ARTIFACT_ROOT' not in os.environ
Path('output/daily.csv').write_text(os.environ['WFS_RUN_ID'])
Path(__file__).with_name('report.xlsx').write_bytes(b'report')
Path('temporary.tmp').write_bytes(b'private')
"""
            data = fixture.ready(task_loader_stage({'main.py': main, 'wfs-outputs.json': '["report.xlsx"]'}))
            fixture.activate(data)
            spec = task_loader.discover_task_specs()[0]
            self.assertEqual(core.execute_py(spec['main_file_path'], spec['pid'],
                                             python_executable=spec['python_executable']), 0)
            run_id = list_runs(spec['pid'])[0]['run_id']
            node = cluster_artifacts.Replica(tmp, 'a', {'a':'https://127.0.0.1'}, None, None, None)
            node.reconcile_page(strict=True)
            manifest = cluster_artifacts.record(run_id)
            self.assertEqual(set(manifest['files']), {'daily.csv','report.xlsx'})
            self.assertFalse((spec['task_dir']/'report.xlsx').exists())
            with node.fetch(manifest, manifest['files']['daily.csv']) as file:
                self.assertEqual(file.read().decode(), run_id)

    def test_three_nodes_restore_from_second_copy_and_read_via_existing_api(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            ca, cert, key = certificates(root)
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert, key)
            tls.verify_mode = ssl.CERT_REQUIRED
            tls.load_verify_locations(cafile=ca)
            peers = {name: 'https://127.0.0.1' for name in 'abc'}
            nodes = {n: cluster_artifacts.Replica(root/n, n, peers, ca, cert, key) for n in peers}
            servers = {}
            for node in 'ab':
                server = make_server('127.0.0.1', 0, peer_app(nodes[node]), ssl_context=tls)
                peers[node] = f'https://127.0.0.1:{server.server_port}'
                servers[node] = server
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                stack.callback(server.server_close)
                stack.callback(thread.join, 4)
                stack.callback(server.shutdown)
            env = dict(WFS_ARTIFACT_NODE='c', WFS_ARTIFACT_ROOT=str(root/'c'), WFS_ARTIFACT_CA=ca,
                       WFS_ARTIFACT_CERT=cert, WFS_ARTIFACT_KEY=key, WFS_ARTIFACT_PEERS=json.dumps(peers))
            stack.enter_context(patch.dict(os.environ, env))
            stack.enter_context(patch.object(task_artifacts, 'DATA_DIR', str(root/'source')))
            run = create_run('daily')
            update_run(run, status='running', output_layout='per-run-v1')
            cluster_artifacts.declare(run, 'daily', False, 'a')
            output = task_artifacts.output_directory('daily', run, create=True)[2]
            (output/'report.csv').write_bytes(b'item,count\na,12\n')
            (output/'nested').mkdir()
            (output/'nested'/'stats.json').write_bytes(b'{}')
            nodes['a'].reconcile_page()
            self.assertIsNone(cluster_artifacts.record(run)['files'])
            update_run(run, status='failed')  # Partial reports from failed tasks are still useful.
            nodes['a'].reconcile_page()
            source = cluster_artifacts.record(run)
            self.assertEqual(source['replicas'], ['a'])
            digest = source['files']['report.csv']['sha256']
            blob_url = peers['a'] + '/blobs/' + digest
            # TLS stacks report a missing client certificate as either an SSL
            # error or a closed connection. The same server must serve a peer.
            with self.assertRaises(requests.exceptions.ConnectionError):
                requests.get(blob_url, verify=ca, timeout=3)
            with requests.get(blob_url, verify=ca, cert=(cert, key), timeout=3) as response:
                response.raise_for_status()
                self.assertEqual(response.content, b'item,count\na,12\n')
            nodes['b'].reconcile_page()
            self.assertEqual(cluster_artifacts.record(run)['replicas'], ['a','b'])
            # The source becomes unavailable before C starts.
            servers['a'].shutdown()
            servers['a'].server_close()
            stack.enter_context(patch.object(task_artifacts, 'DATA_DIR', str(root/'c-output')))
            self.assertEqual(task_artifacts.list_outputs(run)['replicas'], 2)
            self.assertEqual(task_artifacts.preview_output(run, 'report.csv')['rows'][1], ['a','12'])
            nodes['c'].reconcile_page()
            self.assertEqual(cluster_artifacts.record(run)['replicas'], ['a','b','c'])
            # A damaged local blob is discarded and repaired from the good peer.
            (nodes['c'].blobs/digest).write_bytes(b'bad')
            nodes['c'].reconcile_page()
            with closing(task_artifacts.open_output(run, 'report.csv')[1]) as stream:
                self.assertEqual(stream.read(), b'item,count\na,12\n')
            with self.assertRaises(SourceError):
                task_artifacts.open_output(run, '../report.csv')
            with self.assertRaises(SourceError):
                task_artifacts.open_output(run, 'private')

    def test_two_parallel_runs_keep_declared_files_and_input_templates_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base/'release'
            (source/'output').mkdir(parents=True)
            (source/'main.py').write_text('print(1)')
            (source/'output'/'template.csv').write_text('template')
            (source/'wfs-outputs.json').write_text('["report.xlsx"]')
            for i in range(2):
                run = f'{i:032x}'
                output = base/f'outputs-{i}'
                output.mkdir()
                code, entry = artifact_workspace.prepare(base/'agent', run, source, source/'main.py', output)
                self.assertEqual(entry.parent, code)
                (code/'output'/'daily.csv').write_text(str(i))
                (code/'report.xlsx').write_bytes(bytes([i]))
                (code/'undeclared.txt').write_text('private')
                artifact_workspace.finish_pending(base/'agent', run, output)
                self.assertEqual(sorted(p.name for p in output.iterdir()), ['daily.csv', 'report.xlsx'])
                self.assertEqual((output/'daily.csv').read_text(), str(i))
            self.assertFalse((source/'report.xlsx').exists())
            self.assertEqual((base/'outputs-0'/'report.xlsx').read_bytes(), b'\x00')
