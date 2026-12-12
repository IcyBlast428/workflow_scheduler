"""Audit outage recovery in a temporary spool and disposable PostgreSQL schema."""
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

import test_local_integration as shared
from app.bootstrap import operations, recovery_files
from app.bootstrap.database import GaussDB


class AuditRecoveryTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.spool = root / 'audit-spool'
        self.enterContext(patch.object(operations, 'DATA_DIR', root))
        self.enterContext(patch.object(operations, '_audit_order', recovery_files.ReplayOrder()))

    def offline_audit(self):
        with patch.object(operations, 'GaussDB', side_effect=OSError('offline')), \
                self.assertLogs(operations.logger, level='ERROR'):
            operations.audit('operator', 'release', 'task-1', 'failed', '恢复详情')

    def records(self):
        with GaussDB() as db:
            return db.execute_query_sql(
                'SELECT id,actor,action,target,outcome,details,created_at FROM wfs_audit')

    def test_offline_audit_publishes_complete_json_only_after_sync(self):
        replace = recovery_files.replace_recovery
        sync = recovery_files.os.fsync

        def publish(source, target):
            synced.assert_called_once()
            self.assertFalse(target.exists())
            self.assertEqual(list(recovery_files.recovery_ids(self.spool, 1)), [])
            entry = json.loads(source.read_text(encoding='utf-8'))
            self.assertEqual((entry['id'], entry['details']), (target.stem, '恢复详情'))
            replace(source, target)

        with patch.object(recovery_files.os, 'fsync', wraps=sync) as synced, \
                patch.object(recovery_files, 'replace_recovery', side_effect=publish) as published:
            self.offline_audit()
        published.assert_called_once()
        path, = self.spool.iterdir()
        self.assertEqual(path.suffix, '.json')
        self.assertEqual(self.records(), [])
        operations._recover_audits(1)
        self.assertFalse(path.exists())
        self.assertEqual(self.records()[0][:-1], (path.stem, 'operator', 'release', 'task-1', 'failed', '恢复详情'))

    def test_interrupted_write_never_exposes_partial_audit_or_leaves_temporary_file(self):
        def interrupt(entry, stream, **kwargs):
            stream.write('{"id":')
            stream.flush()
            self.assertEqual(list(recovery_files.recovery_ids(self.spool, 1)), [])
            self.assertFalse(list(self.spool.glob('*.json')))
            raise OSError('disk full')

        with patch.object(recovery_files.json, 'dump', side_effect=interrupt), \
                self.assertRaisesRegex(OSError, 'disk full'):
            self.offline_audit()
        self.assertEqual(list(self.spool.iterdir()), [])
        self.assertEqual(self.records(), [])

    def test_legacy_key_order_and_busy_file_after_commit_replay_exactly_once(self):
        identifier = uuid.uuid4().hex
        when = '2026-01-02 03:04:05.123456'
        entry = dict(details='旧记录', outcome='denied', target='task-2', created_at=when,
                     actor='reader', action='delete', id=identifier)
        self.spool.mkdir()
        path = self.spool / (identifier + '.json')
        path.write_text(json.dumps(entry), encoding='utf-8')
        with patch.object(Path, 'unlink', side_effect=PermissionError('busy')), \
                self.assertLogs(operations.logger, level='ERROR'):
            operations._recover_audits(1)
        expected = [(identifier, 'reader', 'delete', 'task-2', 'denied', '旧记录', dt.datetime.fromisoformat(when))]
        self.assertEqual(self.records(), expected)
        self.assertEqual(json.loads(path.read_text(encoding='utf-8')), entry)
        with patch.object(operations, '_insert_audit') as insert:
            operations._recover_audits(1)
            insert.assert_not_called()
        self.assertFalse(path.exists())
        self.assertEqual(self.records(), expected)

    def test_bad_json_and_mismatched_id_are_retained_without_starving_batch_of_one(self):
        self.spool.mkdir()
        damaged = self.spool / ('0' * 32 + '.json')
        mismatch = self.spool / ('1' * 32 + '.json')
        damaged.write_bytes(b'{"id":')
        mismatch.write_text(json.dumps(dict(id='2' * 32, actor='user', action='edit', target='task',
                                            outcome='success', details='', created_at=operations.now())), encoding='utf-8')
        original = {path: path.read_bytes() for path in (damaged, mismatch)}
        with self.assertLogs(operations.logger, level='ERROR'):
            operations._recover_audits(2)
        self.assertEqual(self.records(), [])
        self.offline_audit()
        good, = set(self.spool.iterdir()) - original.keys()
        operations._recover_audits(1)
        self.assertEqual([row[0] for row in self.records()], [good.stem])
        self.assertFalse(good.exists())
        self.assertEqual({path: path.read_bytes() for path in self.spool.iterdir()}, original)
