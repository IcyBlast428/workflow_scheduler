"""Guard the synthetic replay and the history indexes used by maintenance upgrades."""
from contextlib import redirect_stderr
import io
import os
import unittest
from unittest.mock import Mock, patch

import test_local_integration
from app.bootstrap.database import GaussDB
from scripts import benchmark_postgres_history as bench
from scripts.upgrade_performance_indexes import upgrade


class HistoryBenchmarkTests(unittest.TestCase):
    def test_default_million_is_bounded_and_no_seeding_on_persistent_schemas(self):
        self.assertEqual(bench.parse_args([]).rows, 1_000_000)
        for args in ('--rows 29999', '--rows 2000001', '--repeat 0', '--repeat 11'):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                bench.parse_args(args.split())
        fixture = 'test_' + '1' * 16
        for database, schema, enabled in [('wfstest', 'wfs', 'true'), ('other', fixture, 'true'),
                                          ('wfstest', fixture, 'false'), ('wfstest', 'test_' + '2'*16, 'true')]:
            db = Mock()
            db.execute_query_sql.return_value = [(database, schema)]
            with (patch.dict(os.environ, WFS_POSTGRES_TEST=enabled, WFS_DB_ID='wfstest_' + fixture),
                  self.assertRaisesRegex(RuntimeError, 'Disposable')):
                bench.seed(db, 30_000)
            db.execute_sql.assert_not_called()

    def test_history_indexes_preview_is_read_only_and_restores_exact_baseline_definitions(self):
        names = {'idx_wfs_run_seek', 'idx_wfs_run_pid_seek', 'idx_wfs_archive_seek',
                 'idx_wfs_archive_pid_seek', 'idx_wfs_summary_pending', 'idx_wfs_summary_bucket'}
        with GaussDB() as db:
            def definitions():
                return {key: sql for key, sql in db.execute_query_sql(
                    'SELECT indexname,indexdef FROM pg_indexes WHERE schemaname=current_schema()') if key in names}

            original = definitions()
            self.assertEqual(set(original), names)
            try:
                for name in names:
                    db.execute_sql('DROP INDEX ' + name)
                self.assertEqual(set(upgrade(db)), names)
                self.assertEqual(definitions(), {})
                self.assertEqual(set(upgrade(db, apply=True)), names)
                self.assertEqual(definitions(), original)
                self.assertEqual(upgrade(db, apply=True), [])
            finally:
                for name in names - definitions().keys():
                    db.execute_sql(original[name])
