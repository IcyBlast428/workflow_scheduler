"""Retained execution logs keep their bounds and cleanup rules after control failover."""
from contextlib import ExitStack
import datetime as dt
import json
import os
from pathlib import Path
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch

from werkzeug.serving import make_server
import test_local_integration
from test_cluster_artifacts import certificates
from app import create_app
from app.bootstrap import ai_evidence, cluster_logs, journal, log_storage, operations
from app.bootstrap.cluster_artifacts import Replica
from app.bootstrap.timebase import business_now
from scripts.cluster_artifact_node import peer_app


class ClusterLogTests(unittest.TestCase):
    def test_mtls_log_pages_evidence_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            ca, cert, key = certificates(root)
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert, key)
            tls.verify_mode = ssl.CERT_REQUIRED
            tls.load_verify_locations(cafile=ca)
            peers = {'a': 'https://127.0.0.1', 'b': 'https://127.0.0.1'}
            peer = Replica(root/'blob-a', 'a', peers, ca, cert, key)
            server = make_server('127.0.0.1', 0, peer_app(peer), ssl_context=tls)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            stack.callback(server.server_close)
            stack.callback(thread.join, 4)
            stack.callback(server.shutdown)
            peers['a'] += f':{server.server_port}'
            stack.enter_context(patch.dict(os.environ, dict(
                WFS_ARTIFACT_NODE='b', WFS_ARTIFACT_ROOT=str(root/'blob-b'), WFS_ARTIFACT_CA=ca,
                WFS_ARTIFACT_CERT=cert, WFS_ARTIFACT_KEY=key, WFS_ARTIFACT_PEERS=json.dumps(peers),
                WFS_NODE_RUN_LOGS=str(root/'a/logs'))))
            stack.enter_context(patch.object(operations, '_directory', root/'b'))
            stack.enter_context(create_app().app_context())
            run = operations.create_run('log-test')
            old = (business_now() - dt.timedelta(days=95)).isoformat(' ')
            raw = ('HEAD\n' + '示例\n' * 15000 + 'RuntimeError: sample traceback').encode()
            record = operations.read_run(run)
            record.pop('log_path')
            record.update(status='failed', cluster_log_node='a', cluster_log_size=len(raw),
                          created_at=old, end_time=old, db_synced=True, history_saved=True)
            operations._write_file(record)
            operations._persist_record(record)
            origin = root/'a'/record['log_path']
            origin.parent.mkdir(parents=True)
            origin.write_bytes(raw)
            cluster_logs.mark_written(origin)
            operations.run_path(run, 'log').write_bytes(b'old controller copy')
            self.assertTrue(operations.read_log(run, 0)['content'].startswith('HEAD'))
            tail = operations.read_log(run, 'tail')
            self.assertTrue(tail['content'].endswith('RuntimeError: sample traceback'))
            self.assertNotIn('\ufffd', tail['content'])
            self.assertGreater(tail['start_offset'], 0)
            self.assertEqual(tail['next_offset'], len(raw))
            self.assertIn('sample traceback', json.dumps(ai_evidence._failure({'run_id': run})))
            plan = log_storage.preview(90)
            self.assertEqual(plan['bytes'], len(raw))
            self.assertEqual(log_storage.execute(plan)['count'], 1)
            self.assertTrue(operations.read_log(run, 'tail')['log_unavailable'])
            self.assertTrue(origin.exists())
            client = peer_app(peer).test_client()
            self.assertEqual(client.get(f'/run-logs/{old[:10]}/{run}').status_code, 404)
            list(cluster_logs.sweep_markers(root/'a/logs'))
            self.assertFalse(origin.exists())
            self.assertFalse(origin.with_suffix('.log.origin').exists())
            self.assertEqual(journal.expire(root/'b', business_now().isoformat(' '), 50), 1)
