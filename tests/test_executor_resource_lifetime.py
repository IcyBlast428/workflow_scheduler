"""One-shot executor state and subprocess output must end with their owner."""
from concurrent.futures import Future, ThreadPoolExecutor
import os
from pathlib import Path
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import patch

from apscheduler.executors.base import MaxInstancesReachedError

import test_local_integration as shared
from app.bootstrap import admission, core, execution, operations
from app.bootstrap.scheduled_executor import ScheduledExecutor


class ExecutorResourceTests(unittest.TestCase):
    def executor(self):
        executor = ScheduledExecutor(max_workers=1)
        self.addCleanup(executor.shutdown)
        executor.start(SimpleNamespace(_create_lock=threading.RLock), 'fixture')
        return executor

    def job(self, n):
        return SimpleNamespace(id=f'manual_{n}', func=lambda: None, max_instances=1)

    def test_already_finished_futures_leave_no_one_shot_job_ids(self):
        executor = self.executor()
        completed = Future()
        completed.set_result([])
        # add_done_callback runs synchronously when a fast worker wins the race.
        with patch.object(executor._pool, 'submit', return_value=completed):
            for n in range(200):
                executor.submit_job(self.job(n), [])
        self.assertEqual(len(executor._instances), 0)

    def test_rejected_submission_does_not_retain_an_id_or_release_a_busy_slot(self):
        executor = self.executor()
        busy = Future()
        with patch.object(executor._pool, 'submit', side_effect=[busy, RuntimeError('unavailable')]):
            executor.submit_job(self.job(1), [])
            with self.assertRaises(MaxInstancesReachedError):
                executor.submit_job(self.job(1), [])
            with self.assertRaisesRegex(RuntimeError, 'unavailable'):
                executor.submit_job(self.job(2), [])
            self.assertEqual(dict(executor._instances), {'manual_1': 1})
            busy.set_result([])
        self.assertEqual(len(executor._instances), 0)

    def manual_job(self):
        pid = 'testJob__test_job1'
        with patch.object(core.scheduler, 'add_job') as add:
            run_id = core.call_task_once(pid)
        job = SimpleNamespace(**add.call_args.kwargs)
        self.addCleanup(core._manual_reservations.pop, job.id, None)
        self.addCleanup(core.runnings.remove, job.args[-1])
        return pid, job, run_id

    def test_pool_rejection_releases_unclaimed_manual_reservation(self):
        executor = self.executor()
        pid, job, run_id = self.manual_job()
        # A publisher can own both locks while awaiting the scheduler job store.
        # The scheduler's rejection path must not acquire either in reverse.
        with (patch.object(executor._pool, 'submit', side_effect=RuntimeError('unavailable')),
              ThreadPoolExecutor(max_workers=1) as scheduler,
              core._configuration_lock, admission.lock,
              self.assertRaisesRegex(RuntimeError, 'unavailable')):
            scheduler.submit(executor.submit_job, job, []).result(timeout=5)
        self.assertNotIn(job.id, core._manual_reservations)
        self.assertFalse(core.runnings.is_running(pid))
        self.assertEqual(operations.read_run(run_id)['status'], 'interrupted')
        with patch.object(core, 'execute_py') as start:
            job.func(*job.args, **job.kwargs)
            start.assert_not_called()

    def test_cancelled_future_releases_the_pending_handoff(self):
        executor = self.executor()
        pid, job, run_id = self.manual_job()
        future = Future()
        with patch.object(executor._pool, 'submit', return_value=future):
            executor.submit_job(job, [])
        with self.assertLogs(executor._logger, level='ERROR'):
            future.cancel()
        self.assertFalse(executor._instances)
        self.assertNotIn(job.id, core._manual_reservations)
        self.assertFalse(core.runnings.is_running(pid))
        self.assertEqual(operations.read_run(run_id)['status'], 'interrupted')

    def test_late_executor_error_cannot_release_a_claimed_run(self):
        executor = self.executor()
        pid, job, run_id = self.manual_job()
        future = Future()
        with patch.object(executor._pool, 'submit', return_value=future):
            executor.submit_job(job, [])
        with patch.object(core, 'execute_py') as start:
            job.func(*job.args, **job.kwargs)
            start.assert_called_once()
        with self.assertLogs(executor._logger, level='ERROR'):
            future.set_exception(RuntimeError('late failure'))
        self.assertFalse(executor._instances)
        self.assertTrue(core.runnings.is_running(pid))
        self.assertEqual(operations.read_run(run_id)['status'], 'queued')

    def test_open_writer_after_exit_cannot_retain_the_log_reader(self):
        entry = Path(shared._tmp.name) / 'pipe-owner.py'
        entry.write_text('print("output before exit")', encoding='utf-8')
        read_fd, write_fd = os.pipe()
        pipe = os.fdopen(read_fd, 'rb', buffering=0)
        self.addCleanup(pipe.close)
        self.addCleanup(os.close, write_fd)
        popen = execution.subprocess.Popen
        drain = execution._drain_output
        readers = []

        def launch(command, **kwargs):
            if not any(str(arg).endswith('worker.py') for arg in command):
                return popen(command, **kwargs)
            # Keep an extra writer, as if a descendant inherited stdout.
            kwargs['stdout'] = write_fd
            child = popen(command, **kwargs)
            child.stdout = pipe
            return child

        def capture_reader(*args):
            readers.append(threading.current_thread())
            drain(*args)

        with (patch.object(execution.subprocess, 'Popen', launch),
              patch.object(execution, '_drain_output', capture_reader),
              patch.object(execution, '_LOG_DRAIN_TIMEOUT', 0.25)):
            self.assertEqual(execution.execute_py(entry, 'pipe_lifetime'), 0)
        self.assertEqual(len(readers), 1)
        self.assertFalse(readers[0].is_alive())
        self.assertTrue(pipe.closed)
        record, = operations.list_runs('pipe_lifetime')
        self.assertTrue(record['log_error'])
        self.assertIn(b'output before exit', operations.run_path(record['run_id'], 'log').read_bytes())
