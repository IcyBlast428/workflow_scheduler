"""Validate capacity measurements without launching a large wave in CI."""
from contextlib import redirect_stderr
import io
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_local_integration
from scripts import benchmark_dispatch_capacity as benchmark
from scripts import dispatch_replay_metrics as metrics


class DispatchReplayTests(unittest.TestCase):
    def test_single_wave_of_one_thousand_and_legacy_defaults(self):
        options = benchmark.parse_args([])
        self.assertEqual((options.scenario, options.catalog, options.plans), ('both', 150, 75))
        options = benchmark.parse_args('--scenario peak --catalog 1000 --plans 1000 --expiry 600 --strict'.split())
        self.assertEqual((options.waves, options.plans, options.expiry), (1, 1000, 600))
        self.assertTrue(options.strict)
        self.assertEqual((options.interval_mode, options.adaptive_min_ms), ('fixed', 250))
        tuned = benchmark.parse_args('--interval-mode adaptive --adaptive-min-ms 100'.split())
        self.assertEqual((tuned.interval_mode, tuned.adaptive_min_ms), ('adaptive', 100))
        for args in ('--interval-mode off', '--adaptive-min-ms 50', '--plans 1001 --catalog 1001', '--plans 151', '--interval-ms 99',
                     '--concurrency 21', '--duration nan', '--scenario stagger --spread 60 --expiry 60'):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                benchmark.parse_args(args.split())

    def test_full_measurement_includes_early_slow_checkouts(self):
        collector = metrics.ReplayMetrics('unused')
        for i in range(1000):
            collector.record('database:pool_wait', 100 if i < 100 else 1)
        values = collector.summary('database:pool_wait')
        self.assertEqual((values['samples'], values['p95_ms'], values['p50_ms']), (1000, 100, 1))
        self.assertIsNone(collector.summary('task:history_save'))

    def test_totals_are_not_limited_to_the_live_fifteen_minute_window(self):
        collector = metrics.ReplayMetrics('unused')
        collector.clock = lambda: 1200
        collector.capacity_event('planned', at=1, count=1000)
        collector.capacity_event('started', at=1199, count=999)
        collector.capacity_event('expired', at=1200)
        self.assertEqual(collector.totals, {'planned': 1000, 'started': 999, 'expired': 1})
        self.assertEqual(collector.collect(capacity_only=True)['totals']['planned'], 0)

    def test_resource_summary_ignores_warmup_and_excludes_database_audit(self):
        collector = metrics.ReplayMetrics('unused')
        cpu = [SimpleNamespace(user=1, system=0, children_user=1, children_system=1),
               SimpleNamespace(user=2, system=1, children_user=3, children_system=2)]
        readings = [{'sample_error': 'warming up', 'start_interval_ms': 1000,
                     'interval_reason': '预热', 'resource_reason': '暂缓'},
                    {'sample_error': '', 'start_interval_ms': 500, 'cpu_percent': 40, 'memory_percent': 20},
                    {'sample_error': '', 'start_interval_ms': 500, 'cpu_percent': 20, 'memory_percent': 25}]
        with (patch.object(metrics, '_rss_mib', side_effect=[70, 75, 90, 85, 80]),
              patch.object(metrics.dispatch_control, 'sample') as sample,
              patch.object(metrics.dispatch_control, 'snapshot', side_effect=readings),
              patch.object(metrics, 'time') as clock, patch.object(metrics.os, 'times', side_effect=cpu)):
            clock.monotonic.side_effect = [2, 12]
            collector.begin()
            for _ in readings:
                collector.sample()
            report = collector.finish()
        self.assertEqual(sample.call_count, 3)
        self.assertEqual(report['samples'], 2)
        self.assertEqual(report['interval_samples'], {1000: 1, 500: 2})
        self.assertEqual(report['interval_reasons'], {'预热': 1})
        self.assertEqual(report['protected_samples'], 1)
        self.assertEqual(report['host_cpu_mean_pct'], 30)
        self.assertEqual(report['host_cpu_peak_pct'], 40)
        self.assertEqual(report['host_memory_peak_pct'], 25)
        self.assertEqual(report['scheduler_core_pct'], 20)
        self.assertEqual(report['child_core_pct'], 30 if os.name == 'posix' else None)
        self.assertEqual(report['scheduler_rss_peak_mib'], 90)

    def test_strict_requires_full_delivery_reconciliation_and_pool_return(self):
        clean = dict(planned=100, started=100, committed=100, expired=0, rejected=0,
                     concurrency=4, audit=dict(expected=100, verified=True, peak_active=4, timed_executions=100),
                     pool=dict(in_use=0, waiting=0, timeouts=0))
        benchmark.check_result(clean, True)
        expired = dict(clean, started=99, committed=99, expired=1, audit=dict(expected=100, verified=False))
        benchmark.check_result(expired, False)
        for result in [expired, dict(clean, audit=dict(expected=100, verified=False)),
                       dict(clean, concurrency=3),
                       dict(clean, audit=dict(clean['audit'], timed_executions=99)),
                       *(dict(clean, pool={**clean['pool'], key: 1}) for key in clean['pool'])]:
            with self.subTest(result=result), self.assertRaises(SystemExit):
                benchmark.check_result(result, True)
        with self.assertRaises(SystemExit):
            benchmark.check_result(dict(clean, started=99), False)
