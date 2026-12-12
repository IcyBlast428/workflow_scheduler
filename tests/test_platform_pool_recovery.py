"""Real QueuePool checkout and failure paths, with an in-memory DBAPI only."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import os
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from sqlalchemy import event

from app.bootstrap import database, platform_config, platform_pool as pools


class Connection:
    def __init__(self, stale=False):
        self.autocommit = True
        self.closed = False
        self.stale = stale
        self.statements = []

    def cursor(self):
        if self.closed:
            raise OSError('connection closed')
        return SimpleNamespace(execute=self.execute, close=lambda: None)

    def execute(self, sql):
        self.statements.append(sql)
        if self.stale:
            raise OSError('disconnected')

    def rollback(self):
        if self.stale:
            raise OSError('rollback failed')

    def close(self):
        self.closed = True


class PlatformPoolRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, WFS_ENABLE_SCHEDULER='false'))
        self.enterContext(patch.object(pools, '_entries', OrderedDict()))
        self.enterContext(patch.object(pools, '_flush'))
        self.enterContext(patch('app.bootstrap.runtime_metrics.record'))
        self.addCleanup(pools.dispose)
        self.settings = dict(platform_config.defaults({}), web_pool_size=1, web_max_overflow=0,
                             pool_timeout=0.05)

    def borrow(self, creator=Connection):
        return pools.acquire('isolated-test', creator, self.settings)

    def assert_drained(self):
        stats, = pools._payload()['pools']
        self.assertEqual((stats['in_use'], stats['waiting']), (0, 0))
        return stats

    def test_multiple_stale_idle_connections_recover_without_borrowing_another_dead_slot(self):
        self.settings['web_pool_size'] = 3
        active, first, second = self.borrow(), self.borrow(), self.borrow()
        for lease in (first, second):
            lease.close()
            lease.raw.stale = True
        for old in (first, second):
            recovered = self.borrow()
            self.assertTrue(old.raw.closed)
            self.assertEqual(recovered.raw.statements, ['SELECT 1'])
            recovered.close()
        self.assertFalse(active.raw.closed)
        active.close()
        self.assertEqual(self.assert_drained()['reconnects'], 2)

    def test_checkout_fault_injection_retries_the_same_record_and_checks_it_in_once(self):
        initial = self.borrow()
        initial.close()
        pool = next(iter(pools._entries.values()))['pool']
        records, returned = [], []

        def disconnect_once(raw, record, proxy):
            records.append(record)
            if raw is initial.raw:
                raw.close()

        event.listen(pool, 'checkout', disconnect_once, insert=True)
        event.listen(pool, 'checkin', lambda raw, record: returned.append(record))
        lease = self.borrow()
        self.assertIsNot(lease.raw, initial.raw)
        lease.close()
        self.assertEqual(len(records), 2)
        self.assertIs(records[0], records[1])
        self.assertEqual(returned, [records[0]])
        self.assert_drained()

    def test_failed_replacement_does_not_consume_the_next_borrowers_retry(self):
        responses = iter([Connection(stale=True), OSError('database offline'),
                          Connection(stale=True), Connection()])

        def connect():
            result = next(responses)
            if isinstance(result, Exception):
                raise result
            return result

        with self.assertRaisesRegex(OSError, 'database offline'):
            self.borrow(connect)
        self.assert_drained()
        lease = self.borrow(connect)
        self.assertFalse(lease.raw.stale)
        lease.close()
        self.assertEqual(self.assert_drained()['opened'], 3)

    def test_recovery_holds_one_slot_and_does_not_bypass_the_concurrency_limit(self):
        entered, release = threading.Event(), threading.Event()
        original = Connection(stale=True)

        def connect():
            if not original.closed:
                return original
            entered.set()
            if not release.wait(5):
                raise AssertionError('Replacement did not resume')
            return Connection()

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.borrow, connect)
            try:
                self.assertTrue(entered.wait(3))
                with self.assertRaisesRegex(RuntimeError, '连接池已满'):
                    self.borrow(connect)
            finally:
                release.set()
            future.result(timeout=3).close()
        stats = self.assert_drained()
        self.assertEqual((stats['timeouts'], stats['opened']), (1, 2))

    def test_failed_business_write_and_rollback_discard_without_replay(self):
        old, replacement = Connection(), Connection()
        responses = iter([old, replacement])
        driver = SimpleNamespace(connect=lambda *args, **kwargs: next(responses))
        options = dict(self.settings, source='direct', host='test.invalid', database='isolated')
        with patch.object(database, 'pyodbc', driver):
            with self.assertRaisesRegex(Exception, 'disconnected'):
                with database.GaussDB(config_override=options) as db:
                    db.begin_transaction()
                    db.conn.stale = True
                    db.execute_sql('UPDATE example SET value=1')
            self.assertTrue(old.closed)
            self.assert_drained()
            with database.GaussDB(config_override=options) as db:
                self.assertIs(db.conn, replacement)
            self.assertEqual(old.statements.count('UPDATE example SET value=1'), 1)
            self.assertNotIn('UPDATE example SET value=1', replacement.statements)
        self.assert_drained()
