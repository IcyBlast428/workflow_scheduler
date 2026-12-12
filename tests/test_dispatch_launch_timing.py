"""Launch spacing at the monotonic deadline and across competing workers."""
from concurrent.futures import ThreadPoolExecutor
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_local_integration  # Disposable database settings before application imports.
from app.bootstrap import admission, dispatch_control as control, timebase
from app.bootstrap.global_vars import runnings


class LaunchTimingTests(unittest.TestCase):
    def setUp(self):
        self.policy = dict(load_protection=False, start_interval_ms=135)
        self.enterContext(patch.object(control, 'load', return_value=self.policy))
        self.enterContext(patch.object(control, '_next_start', 0.0))
        self.enterContext(patch.object(control, '_blocked', False))
        self.enterContext(patch.object(control, '_sample_at', 100.0))
        self.enterContext(patch.object(control, '_error', ''))

    def clock(self):
        self.now = 100.0
        self.waits = []
        lock = self.enterContext(patch.object(admission, 'lock', threading.Lock()))

        def sleep(seconds):
            self.assertFalse(control._lock.locked())
            self.assertFalse(lock.locked())
            self.assertGreater(seconds, 0)
            self.assertLessEqual(seconds, 0.1)
            self.assertLess(len(self.waits), 5, 'unexpected polling loop')
            self.waits.append(round(seconds, 6))
            self.now += seconds

        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=sleep)
        self.enterContext(patch.object(control, 'time', clock))
        self.check = self.enterContext(patch.object(admission, 'ensure_open'))

    def test_wait_uses_exact_remainder_and_rechecks_long_intervals_without_locks(self):
        self.clock()
        control._next_start = self.now + 0.237
        with patch.object(control, 'reserve_launch', wraps=control.reserve_launch) as reserve:
            launched = control.wait_for_launch(object(), launch=lambda: self.now)
            reserve.assert_called_once_with()
        self.assertEqual(self.waits, [0.1, 0.1, 0.037])
        self.assertAlmostEqual(launched, 100.237)
        self.assertAlmostEqual(control._next_start, 100.372)
        self.check.assert_called_with(fresh=True)

    def test_competing_reservation_before_lock_acquisition_rechecks_interval(self):
        self.clock()

        def competitor(**kwargs):
            if not self.waits:
                control._next_start = self.now + 0.017
            return ''

        with patch.object(control, 'reason', side_effect=competitor):
            control.wait_for_launch(object())
        self.assertEqual(self.waits, [0.017])
        self.assertEqual(sum(bool(c.kwargs.get('fresh')) for c in self.check.call_args_list), 1)

    def test_load_change_during_final_check_cannot_bypass_reservation_or_spin(self):
        self.clock()
        self.policy['load_protection'] = True

        def change_load(*, fresh=False):
            if fresh:
                control._blocked = True

        self.check.side_effect = change_load
        with (patch.object(runnings, 'is_cancelled', side_effect=lambda _: len(self.waits) == 2),
              self.assertRaises(control.LaunchCancelled)):
            control.wait_for_launch(object(), launch=lambda: self.fail('started under load'))
        self.assertEqual(self.waits, [0.1, 0.1])
        self.assertEqual(control._next_start, 0.0)

    def test_cancellation_and_deadline_are_rechecked_just_before_reserving(self):
        self.clock()
        with patch.object(control, 'reserve_launch') as reserve:
            with (patch.object(runnings, 'is_cancelled', side_effect=[False, True]),
                  self.assertRaises(control.LaunchCancelled)):
                control.wait_for_launch(object())
            with (patch.object(timebase, 'business_now', side_effect=['2026-01-01', '2026-01-02']),
                  self.assertRaises(control.LaunchExpired)):
                control.wait_for_launch(object(), deadline='2026-01-02')
            reserve.assert_not_called()

    def test_contending_workers_cannot_consume_the_same_interval(self):
        barrier = threading.Barrier(4)

        def compete():
            barrier.wait(timeout=5)
            # Read the exact next deadline inside the protected launch callback.
            return control.wait_for_launch(object(), launch=lambda: control._next_start)

        with ThreadPoolExecutor(max_workers=4) as pool:
            deadlines = sorted(f.result(timeout=10) for f in [pool.submit(compete) for _ in range(4)])
        for earlier, later in zip(deadlines, deadlines[1:]):
            self.assertGreaterEqual(later - earlier, 0.135 - 1e-6)
