"""Checks for the bounded multi-batch replay and its two controlled failures."""
from contextlib import redirect_stderr
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_local_integration
from app.bootstrap import journal, operations, runtime_metrics
from scripts import benchmark_dispatch_capacity as benchmark
from scripts import dispatch_replay_soak as soak
from scripts.dispatch_replay_metrics import ReplayMetrics
from scripts.dispatch_replay_pool import PoolProbe


class DispatchSoakTests(unittest.TestCase):
    def test_bounded_rounds_are_separate_from_minute_waves(self):
        self.assertEqual(benchmark.parse_args([]).rounds, 1)
        for args in ('--rounds 2', '--scenario peak --rounds 201', '--scenario peak --rounds 150',
                     '--scenario peak --rounds 2 --waves 2', '--scenario peak --rounds 2 --probe-recovery'):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                benchmark.parse_args(args.split())
        with patch.dict(os.environ, WFS_POSTGRES_TEST='false'), self.assertRaisesRegex(RuntimeError, 'disposable'):
            soak.run_rounds(None, None, None)

    def test_timing_memory_is_bounded_and_does_not_truncate_counters(self):
        metrics = ReplayMetrics('unused', bounded=True)
        for _ in range(runtime_metrics.MAX_SAMPLES * 3):
            metrics.record('database:pool_wait', 1)
            metrics.capacity_event('started')
        self.assertEqual(metrics.summary('database:pool_wait')['samples'], runtime_metrics.MAX_SAMPLES)
        self.assertEqual(metrics.totals['started'], runtime_metrics.MAX_SAMPLES * 3)

    def test_an_earlier_leak_fails_strict_mode_even_if_the_last_batch_is_clean(self):
        row = dict(active=0, in_use=0, waiting=0, pending=0, files=0, history=1)
        self.assertTrue(soak._drained(row, 1))
        for key in row:
            self.assertFalse(soak._drained({**row, key: row[key] + 1}, 1))
        result = dict(planned=3, committed=3, started=3, expired=0, rejected=0,
                      concurrency=4, audit=dict(expected=3, verified=True, peak_active=2, timed_executions=3), soak=dict(verified=False),
                      pool=dict(timeouts=0, in_use=0, waiting=0))
        with self.assertRaises(SystemExit):
            benchmark.check_result(result, True)

    def test_one_stale_checkout_and_one_deferred_checkpoint_in_a_shared_real_pool(self):
        options = benchmark.parse_args('--scenario peak --plans 1 --rounds 3 --probe-recovery'.split())
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(operations, '_directory', root / 'executions'))
        self.enterContext(patch.object(operations, 'DATA_DIR', root))

        def complete():
            run_id = operations.create_run('soak')
            record = operations.update_run(run_id, status='success', state=0, end_time=operations.now())
            operations.save_history(record)

        with PoolProbe() as pool, self.assertLogs(journal.logger, 'WARNING'):
            result = soak.run_rounds(options, pool, complete)
        self.assertTrue(result['verified'], result)
        self.assertEqual([row['reconnects'] for row in result['rounds']], [0, 1, 1])
        self.assertEqual([row['history'] for row in result['rounds']], [1, 2, 3])
        self.assertEqual(result['probe'], dict(reconnected=True, checkpoint_retained=True, checkpoint_restored=True))

    def test_probe_rejects_a_missing_execution_marker_even_if_the_index_is_clear(self):
        with patch.object(soak, 'GaussDB') as factory:
            db = factory.return_value.__enter__.return_value
            saved = '{"run_id":"target","db_synced":true,"history_saved":true}'
            db.execute_query_sql.return_value = [('{}', saved, 0, 1)]
            self.assertFalse(soak._checkpoint_restored('target'))
            db.execute_query_sql.return_value = [(saved, saved, 0, 2)]
            self.assertFalse(soak._checkpoint_restored('target'))
