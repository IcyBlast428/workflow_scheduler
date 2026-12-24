"""Adaptive pacing is a rate choice only. Launch admission remains authoritative."""
from concurrent.futures import ThreadPoolExecutor
import os
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_local_integration
from app.bootstrap import admission, dispatch_control as gate, operational_policy as policies
from app.bootstrap import platform_pool, runtime_metrics
from app.bootstrap.launch_pacing import AdaptivePacing


class PacingTests(unittest.TestCase):
    def setUp(self):
        self.policy = dict(policies.DISPATCH_DEFAULT, interval_mode='adaptive')
        self.state = AdaptivePacing()
        self.now = 10

    def feed(self, count, cpu=30, memory=40, demand=True, **options):
        for _ in range(count):
            self.now += 1
            if demand:
                self.state.demand_at = self.now
            self.state.observe(self.policy, self.now, cpu, memory, **options)
        return self.state.current(self.policy, self.now)[0]

    def test_idle_does_not_accelerate_and_continuous_demand_obeys_each_floor(self):
        for minimum in (100, 250, 500):
            with self.subTest(minimum=minimum):
                self.policy['adaptive_min_ms'] = minimum
                self.state = AdaptivePacing()
                self.assertEqual(self.feed(20, demand=False), 1000)
                self.assertEqual(self.feed(2), 1000)
                self.assertEqual(self.feed(1), 500)
                self.assertEqual(self.feed(3), max(minimum, 250))
                self.assertEqual(self.feed(12), minimum)
                self.assertEqual(self.feed(6, demand=False), 1000)

    def test_slowdown_is_immediate_recovery_is_gradual_and_near_threshold_cannot_flap(self):
        self.assertEqual(self.feed(6), 250)
        self.assertEqual(self.feed(1, cpu=75), 500)
        for _ in range(10):
            self.assertEqual(self.feed(2), 500)
            self.assertEqual(self.feed(1, memory=85), 500)
        for failure in (dict(cpu=85), dict(memory=90), dict(blocked=True),
                        dict(pool_busy=True), dict(cpu=None, memory=None)):
            self.assertEqual(self.feed(6), 250)
            self.assertEqual(self.feed(1, **failure), 1000)
            self.assertEqual(self.feed(2), 1000)
            self.assertEqual(self.feed(1), 500)

    def test_middle_band_allows_one_step_only_and_does_not_override_hard_pause(self):
        self.assertEqual(self.feed(2, memory=89), 1000)
        self.assertEqual(self.feed(1, memory=89), 500)
        self.assertEqual(self.feed(10, cpu=84, memory=89), 500)
        self.assertEqual(self.feed(1, memory=90), 1000)
        self.assertEqual(self.feed(5, memory=89, blocked=True), 1000)
        self.assertEqual(self.feed(2, cpu=84), 1000)
        self.assertEqual(self.feed(1, cpu=84), 500)
        self.assertEqual(self.feed(2), 500)
        self.assertEqual(self.feed(1), 250)

    def test_stale_sample_and_new_policy_reset_fast_state(self):
        self.assertEqual(self.feed(6), 250)
        self.now += 6
        self.assertEqual(self.state.current(self.policy, self.now)[0], 1000)
        self.assertEqual(self.feed(1), 1000)
        self.assertEqual(self.feed(5), 250)
        self.policy.update(revision=1, adaptive_min_ms=500)
        self.assertEqual(self.state.current(self.policy, self.now)[0], 1000)
        self.assertEqual(self.feed(2), 1000)
        self.assertEqual(self.feed(1), 500)

    def test_legacy_settings_fixed_mode_and_compare_and_swap(self):
        old = policies.load('dispatch')
        self.assertEqual((old['interval_mode'], old['start_interval_ms']), ('fixed', 1000))
        first = policies.save('dispatch', '', dict(old, start_interval_ms=375, max_active=10,
                              interval_mode='adaptive', adaptive_min_ms=100), 'test')
        self.assertEqual(policies.load('dispatch'), first)
        with self.assertRaises(RuntimeError):
            policies.save('dispatch', '', old, 'test')
        fixed = policies.save('dispatch', '', dict(first, interval_mode='fixed'), 'test')
        self.assertEqual((fixed['start_interval_ms'], fixed['adaptive_min_ms']), (375, 100))
        for key, value in [('interval_mode', 'unknown'), ('interval_mode', True),
                           ('adaptive_min_ms', 0), ('adaptive_min_ms', 100.0), ('adaptive_min_ms', '100'),
                           ('adaptive_min_ms', 50), ('start_interval_ms', 0)]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                policies.validate_dispatch({**fixed, key: value})
        self.assertEqual(policies.validate_dispatch({'start_interval_ms': 900})['interval_mode'], 'fixed')


class GateTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.policy = dict(policies.DISPATCH_DEFAULT, interval_mode='adaptive', max_active=10)
        self.pacing = AdaptivePacing()
        self.enterContext(patch.multiple(gate, _next_start=0.0, _last_start=None, _last_adaptive=False,
                                         _pacing=self.pacing,
                                         _blocked=False, _high_samples=0, _low_samples=0,
                                         _error='', _sample_at=0.0, _disk_at=0.0, _disk_free_mb=None))
        self.enterContext(patch.object(gate, 'time', SimpleNamespace(monotonic=lambda: self.now)))
        self.enterContext(patch.object(gate, 'load', return_value=self.policy))
        self.read = self.enterContext(patch.object(gate, '_measure', return_value=(25, 50)))
        self.pool = self.enterContext(patch.object(platform_pool, 'launch_pressure', return_value=False))
        self.collector = runtime_metrics.Collector('unused', clock=lambda: self.now)
        self.enterContext(patch.object(runtime_metrics, '_current', return_value=self.collector))

    def ticks(self, count):
        for _ in range(count):
            self.now += 1
            self.pacing.demand_at = self.now
            gate.sample()

    def test_competing_workers_only_one_wins_and_slowdown_extends_deadline(self):
        self.ticks(6)
        barrier = threading.Barrier(10)

        def submit(_):
            barrier.wait(5)
            return gate.reserve_launch()

        with ThreadPoolExecutor(max_workers=10) as pool:
            self.assertEqual(sum(pool.map(submit, range(10))), 1)
        self.assertEqual(gate._next_start, self.now + .25)
        self.now += .15
        self.pool.return_value = True
        gate.sample()
        self.now += .2
        self.assertFalse(gate.reserve_launch())
        self.assertAlmostEqual(gate._next_start - self.now, .65)
        self.now = gate._next_start
        self.assertTrue(gate.reserve_launch())

    def test_unavailable_measurements_conservative_or_closed_as_configured(self):
        self.ticks(6)
        self.read.side_effect = OSError('monitor offline')
        self.ticks(1)
        self.assertTrue(gate.reserve_launch())
        self.assertEqual(gate._next_start, self.now + 1)
        self.policy['load_protection'] = True
        self.now += 2
        self.assertFalse(gate.reserve_launch())
        self.read.side_effect = None
        self.read.return_value = (float('nan'), 20)
        self.ticks(1)
        self.assertFalse(gate.reserve_launch())
        self.read.return_value = (95, 50)
        self.ticks(3)
        self.assertFalse(gate.reserve_launch())
        self.read.return_value = (30, 50)
        self.ticks(2)
        self.assertFalse(gate.reserve_launch())
        self.ticks(1)
        self.assertTrue(gate.reserve_launch())
        self.assertEqual(gate._next_start, self.now + 1)
        self.now += 6
        self.assertFalse(gate.reserve_launch())

    def test_return_to_fixed_does_not_squeeze_in_a_final_fast_launch(self):
        self.ticks(6)
        self.assertTrue(gate.reserve_launch())
        self.policy.update(interval_mode='fixed', revision=1, start_interval_ms=1500)
        self.now += .3
        self.assertFalse(gate.reserve_launch())
        self.now += 1.2
        self.assertTrue(gate.reserve_launch())
        self.assertEqual(gate._next_start, self.now + 1.5)

    def test_mode_switches_preserve_spacing_and_deployment_cap(self):
        self.ticks(6)
        self.policy.update(interval_mode='fixed', revision=1, start_interval_ms=1500)
        self.assertTrue(gate.reserve_launch())
        self.policy.update(interval_mode='adaptive', revision=2)
        self.now += 1.2
        self.assertFalse(gate.reserve_launch())
        self.now = gate._next_start
        self.assertTrue(gate.reserve_launch())
        self.assertEqual(gate._next_start, self.now + 1)
        with patch.dict(os.environ, WFS_MAX_ACTIVE_RUNS='4'):
            self.ticks(6)
            limits = runtime_metrics.capacity_snapshot()['limits']
            self.assertEqual((limits['max_active'], limits['interval_mode']), (4, 'adaptive'))
            self.assertEqual((limits['adaptive_min_ms'], limits['start_interval_ms'],
                              limits['starts_per_minute']), (250, 250, 240))
            self.policy.update(interval_mode='fixed', revision=3)
            self.ticks(1)
            self.assertEqual(runtime_metrics.capacity_snapshot()['limits'],
                             dict(max_active=4, start_interval_ms=1500, starts_per_minute=40))

    def test_real_interval_wait_is_the_demand_signal_and_no_burst_after_idle(self):
        self.assertTrue(gate.reserve_launch())
        self.assertGreater(gate._interval_wait(), 0)
        for _ in range(3):
            self.now += 1
            gate.sample()
        self.assertEqual(gate.snapshot()['start_interval_ms'], 1000)
        for _ in range(3):
            self.assertTrue(gate.reserve_launch())
            self.now += .1
            self.assertGreater(gate._interval_wait(), 0)
            self.now += 1
            gate.sample()
        self.assertEqual(gate.snapshot()['start_interval_ms'], 500)
        self.now += 10
        self.assertTrue(gate.reserve_launch())
        self.assertFalse(gate.reserve_launch())
        self.assertEqual(gate._next_start, self.now + 1)

    def test_fast_mode_still_checks_deadline_after_entering_admission_lock(self):
        self.ticks(6)
        self.assertEqual(gate.snapshot()['start_interval_ms'], 250)
        with (patch.object(admission, 'ensure_open'),
              patch('app.bootstrap.global_vars.runnings.is_cancelled', return_value=False),
              patch('app.bootstrap.timebase.business_now', side_effect=['2026-01-01', '2026-01-02']),
              self.assertRaises(gate.LaunchExpired)):
            gate.wait_for_launch(object(), '2026-01-02', lambda: self.fail('expired launch'))
        self.assertIsNone(gate._last_start)

    def test_disk_and_cancellation_take_precedence_over_speed(self):
        self.ticks(6)
        self.policy['disk_min_mb'] = 100
        self.assertFalse(gate.reserve_launch())
        with (patch.object(admission, 'ensure_open'),
              patch('app.bootstrap.global_vars.runnings.is_cancelled', return_value=True),
              self.assertRaises(gate.LaunchCancelled)):
            gate.wait_for_launch(object(), launch=lambda: self.fail('must not start'))
        self.assertEqual(gate._next_start, 0.0)
