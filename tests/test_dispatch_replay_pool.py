"""Exercise replay instrumentation using the disposable PostgreSQL test schema."""
import os
import unittest
from unittest.mock import patch

import test_local_integration as shared
from app.bootstrap import platform_pool
from app.bootstrap.database import GaussDB
from scripts.dispatch_replay_pool import PoolProbe


class DispatchReplayPoolTests(unittest.TestCase):
    def test_isolates_warmup_counts_tracks_overlap_and_freezes_the_result(self):
        factory = platform_pool.QueuePool
        with GaussDB():
            pass
        with PoolProbe() as probe:
            self.assertEqual(probe.report()['acquired'], 0)
            with GaussDB(), GaussDB():
                self.assertEqual(probe.report()['in_use'], 2)
            with GaussDB():
                pass
        self.assertIs(platform_pool.QueuePool, factory)
        report = probe.report()
        self.assertEqual(report['peak_in_use'], 2)
        self.assertEqual(report['acquired'], 3)
        self.assertEqual(report['opened'], 2)
        self.assertGreaterEqual(report['limit'], 2)
        for key in ('timeouts', 'reconnects', 'in_use', 'waiting'):
            self.assertEqual(report[key], 0)
        with GaussDB():
            self.assertEqual(probe.report(), report)

    def test_refuses_busy_pool_or_non_test_configuration(self):
        with GaussDB() as db:
            with self.assertRaisesRegex(RuntimeError, 'busy'), PoolProbe():
                self.fail('busy pool was reset')
            self.assertEqual(db.execute_query_sql('SELECT 1'), [(1,)])
        with patch.dict(os.environ, WFS_POSTGRES_TEST='false'), \
                self.assertRaisesRegex(RuntimeError, 'disposable'), PoolProbe():
            self.fail('non-test configuration accepted')

    def test_exception_restores_factory_and_preserves_final_counts(self):
        factory = platform_pool.QueuePool
        with self.assertRaisesRegex(ValueError, 'stop'), PoolProbe() as probe, GaussDB():
            raise ValueError('stop')
        self.assertIs(platform_pool.QueuePool, factory)
        self.assertEqual(probe.report()['peak_in_use'], 1)
        self.assertEqual(probe.report()['in_use'], 0)
