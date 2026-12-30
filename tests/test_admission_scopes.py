"""Separate independent writes without splitting receipts from the work queue."""
import os
import unittest
from unittest.mock import MagicMock
import uuid

import test_local_integration as shared
from app.bootstrap import admission, auxiliary_store


class AdmissionScopeTests(unittest.TestCase):
    def test_queue_and_configuration_have_fixed_lock_order_and_default_includes_both(self):
        expected = {
            'queue': ['receipts', 'work_requests'],
            'configuration': ['settings', 'ddl_history', 'hook_events'],
            None: ['settings', 'receipts', 'work_requests', 'ddl_history', 'hook_events'],
        }
        for scope, tables in expected.items():
            db = MagicMock()
            store = auxiliary_store.Store('admission', db, write_scope=scope)
            store.execute('BEGIN')
            store.execute('BEGIN')
            names = ','.join('wfs_state_admission_' + table for table in tables)
            db.cursor.execute.assert_called_once_with('LOCK TABLE ' + names + ' IN SHARE ROW EXCLUSIVE MODE')

    def test_cross_scope_writes_fail_before_data_changes(self):
        db = MagicMock()
        queue = auxiliary_store.Store('admission', db, write_scope='queue')
        config = auxiliary_store.Store('admission', db, write_scope='configuration')
        with self.assertRaises(ValueError):
            queue.replace('settings', ('key', 'payload'), ('example', '{}'))
        with self.assertRaises(ValueError):
            config.execute("UPDATE work_requests SET status='accepted'")
        with self.assertRaises(ValueError):
            config.executemany('DELETE FROM receipts WHERE key=?', [('example',)])
        with self.assertRaises(ValueError):
            auxiliary_store.Store('journal', db, write_scope='queue')
        db.conn.cursor.return_value.execute.assert_not_called()

    @unittest.skipUnless(os.environ.get('WFS_POSTGRES_TEST') == 'true', 'PostgreSQL local lock timeout')
    def test_configuration_can_remain_open_while_queue_commits_and_rolls_back(self):
        marker = uuid.uuid4().hex
        with admission.store(write_scope='configuration') as config:
            config.execute('BEGIN')
            with admission.store(write_scope='queue') as queue:
                queue.database.cursor.execute("SET LOCAL lock_timeout = '1500ms'")
                queue.execute('BEGIN')
                queue.execute("SELECT payload FROM settings WHERE key='maintenance'")
            with self.assertRaisesRegex(RuntimeError, 'abort after both writes'):
                with admission.store(write_scope='queue') as queue:
                    queue.database.cursor.execute("SET LOCAL lock_timeout = '1500ms'")
                    queue.execute('BEGIN')
                    queue.execute('INSERT INTO receipts VALUES(?,?,?,?,?,?,?)',
                                  ('actor', marker, 'task', 'pending', None, None, '2026-01-01'))
                    queue.execute('INSERT INTO work_requests(id,pid,kind,status,payload,created_at,due_at,expires_at) '
                                  'VALUES(?,?,?,?,?,?,?,?)', (marker, 'task', 'manual', 'pending', '{}',
                                                           '2026-01-01', '2026-01-01', '2026-01-02'))
                    raise RuntimeError('abort after both writes')
        with admission.store() as db:
            self.assertIsNone(db.execute('SELECT pid FROM receipts WHERE key=?', (marker,)).fetchone())
            self.assertIsNone(db.execute('SELECT pid FROM work_requests WHERE id=?', (marker,)).fetchone())
