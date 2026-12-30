"""Real registry commits, with failures on both sides of the scheduler acknowledgement."""
import json
import os
import tempfile
import unittest
from unittest.mock import Mock, call, patch

import test_local_integration  # configure the disposable PostgreSQL schema first
from app.bootstrap import release_coordinator as coordinator, release_files, task_packages
from app.bootstrap import task_loader, version_registry as registry
from app.bootstrap.database import GaussDB
from app.shared.errors import PackageError


class ReleaseCoordinationTests(unittest.TestCase):
    pid = 'transaction_fixture'
    old = 'a' * 32
    new = 'b' * 32

    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, WFS_TASK_RELEASE_DIR=root))
        self.addCleanup(task_loader.invalidate_task_cache)
        self.previous = registry.write_task(dict(pid=self.pid, task_name='demo', group_name='test',
                                                 folder_name='demo', active_version=self.old), expected=0)
        # Use real code manifests. No task subprocess should be needed to publish.
        for version in (self.old, self.new):
            directory = release_files.release_dir(self.pid, version)
            (directory / 'code').mkdir(parents=True)
            (directory / 'code' / 'main.py').write_text('pass\n', encoding='utf-8')
            (directory / 'python').touch()
            manifest = release_files.manifest(directory / 'code')
            data = dict(pid=self.pid, version=version, python='python', created_at='2026-01-01 00:00:00',
                        main_file='main.py', checksum=release_files.checksum(manifest), manifest=manifest,
                        base_version=self.old, status='ready')
            if version == self.old:
                data.update(status='applied', published_by='owner', published_at='2026-01-02 00:00:00')
            registry.write_release(data, insert=True)
        self.refresh = Mock()
        self.validate = Mock()

    def publish(self, *, version=None, revision=1, rollback=False):
        return coordinator.publish(self.pid, version or self.new, revision, 'maintainer', rollback=rollback,
                                   reason='  release note  ', expected_entry='main.py',
                                   validate_source=self.validate, refresh=self.refresh)

    def test_scheduler_sees_durable_intent_then_history_and_pointer_are_confirmed(self):
        def check_intent(task_pid, action):
            record = registry.task(task_pid)
            self.assertEqual(action, 'refresh')
            self.assertEqual(record['pending']['previous'], self.previous)
            self.assertEqual(record['active_version'], self.new)
            self.assertEqual(registry.release(task_pid, self.new)['status'], 'ready')
            self.assertEqual(task_loader.get_task_spec(task_pid)['task_release'], self.new)

        self.assertEqual(task_loader.get_task_spec(self.pid)['task_release'], self.old)
        self.refresh.side_effect = check_intent
        current = self.publish()
        self.assertEqual(current['revision'], 3)
        self.assertNotIn('pending', current)
        self.assertEqual(current, task_packages.task(self.pid))
        receipt = task_packages.release(self.pid, self.new)
        self.assertEqual((receipt['status'], receipt['publish_reason']), ('applied', 'release note'))
        self.assertEqual(receipt['published_at'], current['last_published_at'])
        self.assertEqual(receipt['published_by'], current['last_published_by'])
        self.refresh.assert_called_once_with(task_pid=self.pid, action='refresh')

    def test_failed_pointer_write_rolls_back_release_metadata_before_compensating(self):
        execute = GaussDB.execute_sql
        failure = []

        def interrupt(db, sql, *args, **kwargs):
            if sql.startswith('UPDATE wfs_package_tasks SET revision='):
                data = json.loads(kwargs['params'][1])
                if data['active_version'] == self.new and not data.get('pending'):
                    stored, = db.execute_query_sql('SELECT payload FROM wfs_task_releases WHERE pid=? AND version=?',
                                                   params=(self.pid, self.new))
                    failure.append(json.loads(stored[0])['status'])
                    raise RuntimeError('simulated pointer failure')
            return execute(db, sql, *args, **kwargs)

        with patch.object(GaussDB, 'execute_sql', interrupt), self.assertRaisesRegex(PackageError, 'pointer failure'):
            self.publish()
        self.assertEqual(failure, ['applied'])
        self.assertEqual(registry.task(self.pid)['active_version'], self.old)
        self.assertEqual(task_loader.get_task_spec(self.pid)['task_release'], self.old)
        self.assertEqual(self.refresh.call_args_list, [call(task_pid=self.pid, action='refresh')] * 2)
        candidate = registry.release(self.pid, self.new)
        self.assertEqual(candidate['status'], 'ready')
        self.assertFalse({'published_at', 'published_by', 'schedule_snapshot', 'publish_reason'} & candidate.keys())
        with self.assertRaisesRegex(PackageError, '只能回滚'):
            self.publish(revision=3, rollback=True)
        self.assertEqual(self.publish(revision=3)['active_version'], self.new)

    def test_lost_commit_acknowledgement_does_not_undo_a_confirmed_release(self):
        finish = registry.finish_activation

        def lose_reply(*args, **kwargs):
            finish(*args, **kwargs)
            raise OSError('connection closed after commit')

        with patch.object(registry, 'finish_activation', side_effect=lose_reply) as writes:
            current = self.publish()
        self.assertEqual(current['active_version'], self.new)
        self.assertNotIn('pending', current)
        self.assertEqual(registry.release(self.pid, self.new)['status'], 'applied')
        self.assertEqual(writes.call_count, 1)
        self.refresh.assert_called_once()

    def test_lost_compensation_ack_still_restores_the_old_schedule(self):
        finish = registry.finish_activation

        def lose_reply(*args, **kwargs):
            finish(*args, **kwargs)
            raise OSError('connection closed after compensation')

        self.refresh.side_effect = [RuntimeError('rejected by scheduler'), None]
        with (patch.object(registry, 'finish_activation', side_effect=lose_reply),
              self.assertRaisesRegex(PackageError, 'rejected by scheduler')):
            self.publish()
        self.assertEqual(self.refresh.call_count, 2)
        self.assertEqual(registry.task(self.pid)['active_version'], self.old)
        self.assertEqual(registry.release(self.pid, self.new)['status'], 'ready')

    def test_rejected_rollback_keeps_the_last_successful_receipt(self):
        self.publish()
        before = registry.release(self.pid, self.old)
        self.refresh.side_effect = [RuntimeError('reject'), None]
        with self.assertRaisesRegex(PackageError, 'reject'):
            self.publish(version=self.old, revision=3, rollback=True)
        self.assertEqual(before, registry.release(self.pid, self.old))
        self.assertEqual(registry.task(self.pid)['active_version'], self.new)
        self.assertEqual(self.validate.call_count, 1)

    def test_stale_or_unrelated_result_cannot_clear_the_pending_intent(self):
        intent = dict(previous=self.previous, version=self.new)
        pending = registry.write_task(dict(self.previous, active_version=self.new, pending=intent), expected=1)
        for revision, version in ((1, self.new), (2, self.old)):
            with self.subTest(revision=revision, version=version):
                outcome = dict(registry.release(self.pid, version), status='failed')
                with self.assertRaises(PackageError):
                    registry.finish_activation(self.previous, outcome, expected=revision)
                self.assertEqual(registry.task(self.pid), pending)
                self.assertNotEqual(registry.release(self.pid, version)['status'], 'failed')

    def test_startup_removes_legacy_intent_once_and_preserves_live_preparation(self):
        intent = dict(previous=self.previous, version=self.new)
        registry.write_task(dict(self.previous, active_version=self.new, pending=intent), expected=1)
        live, abandoned = 'c' * 32, 'd' * 32
        for version in (live, abandoned):
            registry.write_release(dict(registry.release(self.pid, self.new), version=version,
                                        status='preparing'), insert=True)
        for _ in range(2):
            coordinator.recover(is_preparing=lambda pid, version: version == live)
        record = registry.task(self.pid)
        self.assertEqual(record, dict(self.previous, revision=3))
        self.assertEqual(registry.release(self.pid, self.new)['status'], 'ready')
        self.assertEqual(registry.release(self.pid, live)['status'], 'preparing')
        self.assertEqual(registry.release(self.pid, abandoned)['status'], 'failed')
