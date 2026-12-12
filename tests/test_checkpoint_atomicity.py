"""Checkpoint durability and fault injection on real disposable PostgreSQL transactions."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_local_integration
from app.bootstrap import journal, operations, platform_pool
from app.bootstrap.database import GaussDB


class CheckpointAtomicityTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(operations, '_directory', self.directory))
        self.enterContext(patch('app.bootstrap.storage_capacity.schedule'))

    def check_tables(self, run_id, expected, pending):
        with GaussDB() as db:
            runs = db.execute_query_sql('SELECT status,payload FROM wfs_executions WHERE run_id=?', params=(run_id,))
            index = db.execute_query_sql('SELECT status,payload,pending FROM wfs_state_journal_journal WHERE run_id=?',
                                         params=(run_id,))
        self.assertEqual(len(runs), 1)
        self.assertEqual(index, [(*runs[0], pending)])
        self.assertEqual(runs[0][0], expected)
        record = json.loads(runs[0][1])
        self.assertTrue(record['db_synced'])
        return record

    def test_each_checkpoint_stages_once_then_uses_one_transaction_and_one_connection(self):
        acquire = platform_pool.acquire
        stage = journal._spool
        staged = []

        def spool(directory, record):
            staged.append((record['status'], record['db_synced']))
            stage(directory, record)

        with (patch.object(journal, '_spool', new=spool),
              patch.object(platform_pool, 'acquire', wraps=acquire) as checkout,
              patch.object(journal, 'connection', wraps=journal.connection) as transaction):
            record = operations.create_run('probe', return_record=True)
            run_id = record['run_id']
            for status in ('queued', 'running', 'success'):
                record = operations.update_run(run_id, active_record=record, status=status)
            self.assertEqual(staged, [(status, False) for status in ('queued', 'queued', 'running', 'success')])
            self.assertEqual((checkout.call_count, transaction.call_count), (4, 4))
        self.assertFalse(operations.run_path(run_id).exists())
        self.assertFalse(self.check_tables(run_id, 'success', 1)['history_saved'])
        operations.update_run(run_id, history_saved=True)
        self.assertTrue(self.check_tables(run_id, 'success', 0)['history_saved'])

    def test_second_table_failure_rolls_back_both_and_replays_without_another_spool(self):
        record = operations.create_run('probe', return_record=True)
        run_id = record['run_id']
        with (patch.object(journal, '_write_execution', side_effect=RuntimeError('second table unavailable')),
              self.assertLogs(journal.logger, level='WARNING')):
            changed = operations.update_run(run_id, active_record=record, status='running', process_id=123)
        self.assertFalse(changed['db_synced'])
        self.check_tables(run_id, 'queued', 0)
        self.assertEqual(journal.read_spooled(self.directory, run_id), changed)
        self.assertEqual(operations.read_run(run_id), changed)
        with patch.object(journal, '_spool', side_effect=AssertionError('already durable')):
            journal.recover_pending(self.directory, operations.TERMINAL, 10)
        self.assertEqual(self.check_tables(run_id, 'running', 0)['process_id'], 123)
        self.assertFalse(operations.run_path(run_id).exists())

    def test_unknown_commit_replays_terminal_record_and_counts_history_once(self):
        record = operations.create_run('probe', return_record=True)
        run_id = record['run_id']
        connect = journal.connection

        @contextmanager
        def lost_reply(directory):
            with connect(directory) as db:
                yield db
            raise OSError('commit reply lost')

        with patch.object(journal, 'connection', new=lost_reply), self.assertLogs(journal.logger, level='WARNING'):
            result = operations.update_run(run_id, active_record=record, status='success', state=0,
                                           end_time=operations.now())
        self.assertFalse(result['db_synced'])
        self.assertFalse(journal.read_spooled(self.directory, run_id)['db_synced'])
        self.check_tables(run_id, 'success', 1)
        operations.maintenance()
        operations.maintenance()
        self.assertTrue(self.check_tables(run_id, 'success', 0)['history_saved'])
        self.assertFalse(operations.run_path(run_id).exists())
        with GaussDB() as db:
            self.assertEqual(db.execute_query_sql('SELECT COUNT(*) FROM wfs_run_history WHERE id=?', params=(run_id,)),
                             [(1,)])
            self.assertEqual(db.execute_query_sql("SELECT SUM(executions) FROM wfs_run_summary WHERE pid='probe'"),
                             [(1,)])

    def test_rollback_after_both_writes_leaves_no_partial_new_run(self):
        connect = journal.connection
        before_rollback = []

        @contextmanager
        def rollback(directory):
            with connect(directory) as store:
                yield store
                before_rollback.append(store.execute('SELECT COUNT(*) FROM journal').fetchone()[0])
                before_rollback.append(store.execute('SELECT COUNT(*) FROM wfs_executions').fetchone()[0])
                raise OSError('failure before commit')

        with patch.object(journal, 'connection', new=rollback), self.assertLogs(journal.logger, level='WARNING'):
            record = operations.create_run('probe', return_record=True)
        self.assertEqual(before_rollback, [1, 1])
        run_id = record['run_id']
        self.assertFalse(record['db_synced'])
        self.assertEqual(journal.read_spooled(self.directory, run_id), record)
        with connect(self.directory) as store:
            self.assertEqual(store.execute('SELECT COUNT(*) FROM journal').fetchone()[0], 0)
            self.assertEqual(store.execute('SELECT COUNT(*) FROM wfs_executions').fetchone()[0], 0)
        journal.recover_pending(self.directory, operations.TERMINAL, 1)
        self.check_tables(run_id, 'queued', 0)

    def test_legacy_pending_index_without_a_file_is_synchronized_by_maintenance(self):
        record = operations.create_run('probe', return_record=True)
        run_id = record['run_id']
        operations.update_run(run_id, persist=False, status='running', db_synced=False)
        self.assertFalse(operations.run_path(run_id).exists())
        with GaussDB() as db:
            self.assertEqual(db.execute_query_sql('SELECT status FROM wfs_executions WHERE run_id=?',
                                                  params=(run_id,)), [('queued',)])
        operations.maintenance()
        self.check_tables(run_id, 'running', 0)

    def test_file_cleanup_failure_after_commit_can_retry_without_losing_sync(self):
        unlink = Path.unlink

        def locked(path, *args, **kwargs):
            if path.parent == self.directory and path.suffix == '.json':
                raise PermissionError('busy')
            unlink(path, *args, **kwargs)

        with patch.object(Path, 'unlink', new=locked), self.assertLogs(journal.logger, level='WARNING'):
            record = operations.create_run('probe', return_record=True)
        run_id = record['run_id']
        self.assertTrue(record['db_synced'])
        self.assertFalse(journal.read_spooled(self.directory, run_id)['db_synced'])
        self.check_tables(run_id, 'queued', 0)
        journal.recover_pending(self.directory, operations.TERMINAL, 10)
        self.assertEqual(self.check_tables(run_id, 'queued', 0), record)
        self.assertFalse(operations.run_path(run_id).exists())

    def test_failed_local_sync_cannot_start_a_database_transaction(self):
        with (patch.object(os, 'fsync', side_effect=OSError('disk full')),
              patch.object(journal, 'connection') as connect,
              self.assertRaisesRegex(OSError, 'disk full')):
            operations.create_run('probe')
        connect.assert_not_called()
        self.assertFalse(list(self.directory.iterdir()))

    def test_persistent_outage_does_not_restage_a_file_from_a_pending_sql_row(self):
        run_id = operations.create_run('probe')
        operations.update_run(run_id, status='success', state=0, end_time=operations.now())
        with (patch.object(journal, '_write_execution', side_effect=OSError('unavailable')) as write,
              self.assertLogs(journal.logger, level='WARNING')):
            operations.update_run(run_id, reason='newer')
            write.reset_mock()
            with patch.object(journal, '_spool', wraps=journal._spool) as stage:
                operations.maintenance()
                stage.assert_not_called()
            write.assert_called_once()
        self.assertEqual(journal.read_spooled(self.directory, run_id)['reason'], 'newer')
        operations.maintenance()
        self.assertTrue(self.check_tables(run_id, 'success', 0)['history_saved'])

    def test_small_batch_prioritizes_new_work_over_persistently_failed_files(self):
        with (patch.object(journal, '_write_execution', side_effect=OSError('unavailable')),
              self.assertLogs(journal.logger, level='WARNING')):
            ids = [operations.create_run('probe') for _ in range(3)]
        original = journal._write_execution

        def fail_two(db, record, payload):
            if record['run_id'] in ids[:2]:
                raise OSError('still unavailable')
            original(db, record, payload)

        def scan(directory, limit):
            return iter([key for key in ids if operations.run_path(key).is_file()][:limit])

        with (patch.dict(os.environ, WFS_MAINTENANCE_BATCH='1'),
              patch.object(journal, '_spool_ids', new=scan),
              patch.object(journal, '_write_execution', side_effect=fail_two) as write,
              self.assertLogs(journal.logger, level='WARNING')):
            for _ in ids:
                operations.maintenance()
        self.assertEqual([c.args[1]['run_id'] for c in write.call_args_list], ids)
        self.assertTrue(all(operations.run_path(key).exists() for key in ids[:2]))
        self.check_tables(ids[2], 'queued', 0)

    def test_portable_execution_branch_uses_the_supplied_transaction_for_insert_and_update(self):
        with journal.connection(self.directory) as store:
            store.execute('BEGIN')
            run_id = 'd' * 32
            record = dict(run_id=run_id, pid='probe', status='queued', created_at=operations.now())
            # Exercise the portable SQL against PostgreSQL without changing its actual driver.
            with patch.object(GaussDB, 'dialect', 'GaussDB/DWS'):
                journal._write_execution(store.database, record, 'first')
                journal._write_execution(store.database, dict(record, status='running'), 'second')
            rows = store.database.execute_query_sql('SELECT status,payload FROM wfs_executions WHERE run_id=?',
                                                    params=(run_id,))
            self.assertEqual(rows, [('running', 'second')])
