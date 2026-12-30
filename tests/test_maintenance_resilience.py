"""Single-scheduler startup and bounded cleanup in disposable PostgreSQL schemas."""
import datetime as dt
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import test_local_integration as shared
from app.bootstrap import journal, operations
from app.bootstrap.database import GaussDB
from app.bootstrap.timebase import business_now


class MaintenanceResilienceTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.directory = root / 'executions'
        self.directory.mkdir()
        self.enterContext(patch.object(operations, 'DATA_DIR', root))
        self.enterContext(patch.object(operations, '_directory', self.directory))
        self.enterContext(patch.object(operations, '_service_state', {'ready': False}))
        self.enterContext(patch.object(operations, '_started', False))
        self.enterContext(patch.dict(os.environ, WFS_LOG_RETENTION_DAYS='90', WFS_HISTORY_RETENTION_DAYS='90',
                                     WFS_MAINTENANCE_BATCH='500'))
        self.cutoff = (business_now() - dt.timedelta(days=90)).isoformat(' ')

    def test_exclusive_lease_precedes_release_and_run_recovery(self):
        with (operations._scheduler_lease(), patch('app.bootstrap.task_packages.recover') as releases,
              patch.object(operations, 'maintenance') as maintenance, self.assertRaises(OSError)):
            operations.start_operations()
        releases.assert_not_called()
        maintenance.assert_not_called()
        self.assertFalse(operations._started)
        with (patch('app.bootstrap.task_packages.recover', side_effect=RuntimeError('release failure')),
              self.assertRaisesRegex(RuntimeError, 'release failure')):
            operations.start_operations()
        with operations._scheduler_lease():
            self.assertFalse(operations._started)

    def old_run(self, index, **overrides):
        created = business_now() - dt.timedelta(days=120) + dt.timedelta(seconds=index)
        record = dict(run_id=f'{index:032x}', pid='old-job', status='success',
                      created_at=created.isoformat(' '), db_synced=True, history_saved=True)
        record.update(overrides)
        synced = record['db_synced']
        operations._persist_record(record)
        if not synced:
            record['db_synced'] = False
            journal.write(self.directory, record, operations.TERMINAL)
        path = self.directory / record['log_path']
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('log')
        return record, path

    def test_startup_skips_housekeeping_and_background_waits_for_readiness(self):
        _, path = self.old_run(1)
        with patch('app.bootstrap.execution_requests.start'), patch('app.bootstrap.notifications.start_notifications'), \
                patch.object(operations.threading, 'Thread') as worker, \
                patch.object(operations, '_lease', None, create=True), \
                patch.object(journal, 'expire') as expire, patch('app.bootstrap.run_summary.backfill') as backfill:
            reconcile = Mock()
            operations.start_operations(reconcile=reconcile)
            try:
                expire.assert_not_called()
                backfill.assert_not_called()
                self.assertTrue(path.exists())
                loop = worker.call_args.kwargs['target']
                args = worker.call_args.kwargs['args']
                with patch.object(operations, 'maintenance') as maintain, patch.object(operations, 'time') as clock:
                    clock.sleep.side_effect = StopIteration()
                    with self.assertRaises(StopIteration):
                        loop(*args)
                    maintain.assert_not_called()
                    reconcile.assert_not_called()
                    operations.mark_ready()
                    with self.assertRaises(StopIteration):
                        loop(*args)
                    maintain.assert_called_once_with()
                    reconcile.assert_called_once_with()
            finally:
                if operations._lease:
                    operations._lease.close()

    def test_startup_stops_on_unavailable_active_index_or_unreadable_recovery(self):
        with patch.object(journal, 'connection', side_effect=RuntimeError('index offline')), \
                self.assertRaisesRegex(RuntimeError, 'index offline'):
            operations.start_operations()
        self.assertFalse(operations._started)
        (self.directory / ('a' * 32 + '.json')).write_text('{')
        with self.assertRaisesRegex(RuntimeError, 'recovery record'):
            operations.start_operations()
        self.assertFalse(operations._started)

    def test_locked_file_is_deferred_without_blocking_other_logs_and_retries(self):
        locked, locked_path = self.old_run(1)
        normal, normal_path = self.old_run(2)
        original = Path.unlink

        def unlink(path, *args, **kwargs):
            if path == locked_path:
                raise PermissionError('file busy')
            return original(path, *args, **kwargs)

        with patch.object(Path, 'unlink', unlink), self.assertLogs(journal.logger, 'WARNING'):
            self.assertEqual(journal.expire(self.directory, self.cutoff, 2), 1)
        self.assertTrue(locked_path.exists())
        self.assertIsNotNone(journal.read(self.directory, locked['run_id']))
        self.assertFalse(normal_path.exists())
        self.assertIsNone(journal.read(self.directory, normal['run_id']))
        _, later_path = self.old_run(3)
        self.assertEqual(journal.expire(self.directory, self.cutoff, 1), 1)
        self.assertFalse(later_path.exists())
        with patch.object(journal, 'time') as clock:
            clock.time.return_value = time.time() + 301
            self.assertEqual(journal.expire(self.directory, self.cutoff, 1), 1)
        self.assertFalse(locked_path.exists())

    def test_expiration_is_bounded_and_protects_newer_spool(self):
        stale, path = self.old_run(1)
        journal._spool(self.directory, dict(stale, status='running', db_synced=False))
        _, next_path = self.old_run(2)
        _, final_path = self.old_run(3)
        with patch.object(journal, 'time') as clock:
            clock.time.return_value = time.time()
            clock.monotonic.side_effect = [0, 0, 0, 2]
            self.assertEqual(journal.expire(self.directory, self.cutoff, 3, deadline=1), 1)
        self.assertTrue(path.exists())
        self.assertFalse(next_path.exists())
        self.assertTrue(final_path.exists())
        self.assertEqual(journal.expire(self.directory, self.cutoff, 3), 1)
        self.assertTrue(path.exists())

    def test_bad_log_reference_cannot_delete_another_runs_log(self):
        invalid, invalid_path = self.old_run(1)
        active, active_path = self.old_run(2, status='running')
        with journal.connection(self.directory) as db:
            db.execute('UPDATE journal SET log_path=? WHERE run_id=?', (active['log_path'], invalid['run_id']))
        with self.assertLogs(journal.logger, 'WARNING'):
            self.assertEqual(journal.expire(self.directory, self.cutoff, 2), 0)
        self.assertTrue(active_path.exists())
        self.assertTrue(invalid_path.exists())

    def test_failed_index_delete_retries_missing_files_after_local_cleanup(self):
        record, path = self.old_run(1)
        connection = journal.connection
        with patch.object(journal, 'connection', side_effect=[connection(self.directory), RuntimeError('offline')]), \
                self.assertRaisesRegex(RuntimeError, 'offline'):
            journal.expire(self.directory, self.cutoff, 1)
        self.assertFalse(path.exists())
        self.assertIsNotNone(journal.read(self.directory, record['run_id']))
        self.assertEqual(journal.expire(self.directory, self.cutoff, 1), 1)
        self.assertIsNone(journal.read(self.directory, record['run_id']))

    def test_maintenance_keeps_active_and_unsynchronized_execution_indexes(self):
        protected = [self.old_run(1, status='running'), self.old_run(2, status='queued'),
                     self.old_run(3, db_synced=False), self.old_run(4, history_saved=False)]
        _, expired_path = self.old_run(5)
        with patch.object(journal, 'pending', return_value=[]), patch('app.bootstrap.storage_capacity.schedule'):
            operations.maintenance()
        self.assertFalse(expired_path.exists())
        self.assertTrue(all(path.exists() for _, path in protected))
        with GaussDB() as db:
            remaining = db.execute_query_sql('SELECT run_id FROM wfs_executions WHERE pid=?', params=('old-job',))
        self.assertEqual({row[0] for row in remaining}, {record['run_id'] for record, _ in protected})

    def test_config_cleanup_bounds_keys_and_skips_all_unnecessary_deletes(self):
        with GaussDB() as db:
            for pid, version in [('old', 23), ('new', 20)]:
                db.execute_sql('INSERT INTO wfs_task_config(pid,version,updated_at) VALUES(?,?,?)',
                               params=(pid, version, business_now()))
                for number in (1, 2, 3, 4, version):
                    db.execute_sql('INSERT INTO wfs_config_versions(pid,version,changed_at,changed_by,payload) '
                                   'VALUES(?,?,?,?,?)', params=(pid, number, business_now(), 'test', '{}'))
            with patch.object(db, 'execute_sql', wraps=db.execute_sql) as writes:
                operations._prune_config_versions(db, 20, 2)
                writes.assert_called_once()
                self.assertEqual(db.execute_query_sql("SELECT version FROM wfs_config_versions WHERE pid='old' "
                                                      "ORDER BY version"), [(3,), (4,), (23,)])
                operations._prune_config_versions(db, 20, 2)
                writes.reset_mock()
                operations._prune_config_versions(db, 20, 2)
                writes.assert_not_called()
            self.assertEqual(db.execute_query_sql("SELECT count(*) FROM wfs_config_versions WHERE pid='new'"), [(5,)])
