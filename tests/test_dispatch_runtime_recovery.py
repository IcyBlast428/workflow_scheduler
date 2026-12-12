"""Live queue reconciliation and dispatch cadence on a disposable test schema."""
from concurrent.futures import ThreadPoolExecutor
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_local_integration
from app.bootstrap import admission, core, dispatch_control, operations
from app.bootstrap import execution_requests as queue
from app.bootstrap.auxiliary_store import Store
from app.bootstrap.timebase import business_now


class DispatchRuntimeTests(unittest.TestCase):
    def setUp(self):
        for field, value in (('_dispatch_failed', False), ('_next_queue_prune', float('inf')),
                             ('_wakeup', threading.Event())):
            override = patch.object(queue, field, value)
            override.start()
            self.addCleanup(override.stop)

    def fail_final_write(self):
        original = Store._run

        def fail(store, sql, params=()):
            if sql.startswith('UPDATE work_requests SET status=?,run_id='):
                raise RuntimeError('lost final write')
            return original(store, sql, params)

        with patch.object(Store, '_run', fail), self.assertRaisesRegex(RuntimeError, 'lost final write'):
            queue.dispatch()
        self.assertEqual(queue.snapshot('task')[0]['status'], 'dispatching')

    def test_lost_final_write_links_existing_run_before_next_dispatch_without_replaying(self):
        key = queue.enqueue('task', 'manual', {}, 'admin')

        def submit(pid, actor, context):
            return operations.create_run(pid, actor=actor, request_id=context['request_id'])

        with patch.object(core, 'call_task_once', side_effect=submit) as start:
            self.fail_final_write()
            # Even an event pass before the periodic sweep must recover this claim.
            queue.dispatch(sweep=False)
            queue.dispatch()
            start.assert_called_once()
        row = queue.snapshot('task')[0]
        self.assertEqual(row['status'], 'accepted')
        self.assertEqual(operations.read_run(row['run_id'])['request_id'], key)
        with admission.store() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM wfs_audit WHERE action='dispatch_reconcile' AND target=?",
                                        (key,)).fetchone()[0], 1)

    def test_missing_evidence_releases_capacity_even_when_saturated_and_never_replays(self):
        queue.enqueue('task', 'manual', {}, 'admin')
        with patch.object(core, 'call_task_once', side_effect=RuntimeError('uncertain')) as start:
            self.fail_final_write()
            with patch.object(dispatch_control, 'available_slots', return_value=0):
                queue.dispatch()
            with admission.store() as db:
                self.assertFalse(queue._full(db, 'task', dict(max_pending=1, max_pending_per_task=1)))
            queue.dispatch()
            start.assert_called_once()
        self.assertEqual(queue.snapshot('task')[0]['status'], 'unknown')

    def test_periodic_recovery_skips_direct_and_uses_the_prune_interval(self):
        old = queue.enqueue('task', 'manual', {}, 'admin')
        direct = queue.enqueue('http', 'manual', {}, 'admin')
        with admission.store() as db:
            db.execute("UPDATE work_requests SET status='dispatching' WHERE id=?", (old,))
            db.execute("UPDATE work_requests SET kind='direct', status='dispatching' WHERE id=?", (direct,))
        with patch.object(core, 'call_task_once') as start:
            queue.dispatch()
            self.assertEqual(queue.snapshot('task')[0]['status'], 'dispatching')
            queue._next_queue_prune = 0
            queue.dispatch()
            self.assertEqual(queue.snapshot('task')[0]['status'], 'unknown')
            self.assertEqual(queue.snapshot('http')[0]['status'], 'dispatching')
            start.assert_not_called()

    def test_second_pass_cannot_reconcile_an_active_claim(self):
        queue.enqueue('task', 'manual', {}, 'admin')
        entered, release = threading.Event(), threading.Event()

        def submit(*args, **kwargs):
            entered.set()
            if not release.wait(10):
                raise TimeoutError('test did not release the active claim')
            return 'a' * 32

        with patch.object(core, 'call_task_once', side_effect=submit) as start, ThreadPoolExecutor(1) as pool:
            pending = pool.submit(queue.dispatch)
            try:
                self.assertTrue(entered.wait(5))
                queue._next_queue_prune = 0
                queue.dispatch()
                self.assertEqual(queue.snapshot('task')[0]['status'], 'dispatching')
            finally:
                release.set()
            pending.result(timeout=5)
            queue.dispatch()
            start.assert_called_once()
        self.assertEqual(queue.snapshot('task')[0]['status'], 'accepted')

    def test_wake_only_for_new_immediately_due_work(self):
        with patch.object(queue, 'wake') as wake:
            key = queue.enqueue('task', 'manual', {}, 'admin')
            queue.enqueue('task', 'manual', {}, 'admin', identifier=key)
            queue.enqueue('task', 'manual', {}, 'admin', delay=60)
            wake.assert_called_once_with()
            job = SimpleNamespace(args=['main.py', 'schedule'], kwargs={}, misfire_grace_time=60)
            planned = business_now()
            queue.enqueue_scheduled(job, planned)
            queue.enqueue_scheduled(job, planned)
            self.assertEqual(wake.call_count, 2)

    def test_burst_wakes_are_coalesced_without_resampling_or_losing_the_idle_tick(self):
        now = 0.0
        passes = []

        def advance(seconds):
            nonlocal now
            now += seconds

        def wait(timeout):
            if not queue._wakeup.is_set():
                advance(timeout)

        def dispatch(recover, *, sweep):
            passes.append((now, recover, sweep))
            if len(passes) == 1:
                for _ in range(100):
                    queue.wake()
            if len(passes) == 3:
                raise SystemExit()

        clock = SimpleNamespace(monotonic=lambda: now, sleep=advance)
        with (patch.object(queue, 'time', clock), patch.object(queue._wakeup, 'wait', wait),
              patch.object(queue, 'dispatch', dispatch), patch.object(dispatch_control, 'sample') as sample,
              self.assertRaises(SystemExit)):
            queue._dispatch_loop()
        self.assertEqual(passes, [(0.0, True, True), (0.1, False, False), (1.0, False, True)])
        self.assertEqual(sample.call_count, 2)
