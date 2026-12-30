"""Single-owner reservation handoff and durable launch checkpoints."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MISSED
import test_local_integration as shared
from app.bootstrap import admission, core, execution, journal, operations
from app.bootstrap.database import GaussDB
from app.bootstrap.global_vars import runnings


class ExecutionHandoffTests(unittest.TestCase):
    pid = 'testJob__test_job1'

    def submit(self):
        with patch.object(core.scheduler, 'add_job') as add:
            run_id = core.call_task_once(self.pid, actor='operator', context={'request_id': 'handoff-test'})
        job = add.call_args.kwargs
        # Avoid contaminating another test if the assertion about capacity fails.
        self.addCleanup(runnings.remove, job['args'][-1])
        self.addCleanup(core.manual_submissions.take, job['id'])
        self.assertEqual(run_id, job['kwargs']['run_id'])
        return job

    def execute(self, job):
        return job['func'](*job['args'], **job['kwargs'])

    def test_policy_error_after_handoff_releases_capacity_and_closes_the_run(self):
        for _ in range(4):
            job = self.submit()
            with (patch.object(admission, 'maintenance', side_effect=OSError('policy unavailable')),
                  patch.object(execution.subprocess, 'Popen') as start,
                  self.assertRaises(OSError)):
                self.execute(job)
            start.assert_not_called()
            self.assertEqual(runnings.count(self.pid), 0)
            self.assertNotIn(job['id'], core.manual_submissions)
            core.my_listener(SimpleNamespace(code=EVENT_JOB_ERROR, job_id=job['id']))
            record = operations.read_run(job['kwargs']['run_id'])
            self.assertEqual(record['status'], 'failed')
            self.assertIn('未启动', record['reason'])
            self.assertTrue(record['history_saved'])
            self.assertFalse(record['process_id'])
            self.assertFalse(record['start_time'])
        self.assertEqual(self.execute(self.submit()), 0)

    def test_offline_handoff_is_spooled_then_recovered_once(self):
        job = self.submit()
        run_id = job['kwargs']['run_id']
        with (patch.object(admission, 'maintenance', side_effect=OSError('offline')),
              patch.object(journal, 'connection', side_effect=OSError('offline')),
              patch.object(operations, 'GaussDB', side_effect=OSError('offline')),
              self.assertLogs(level='WARNING'), self.assertRaises(OSError)):
            self.execute(job)
        self.assertFalse(runnings.is_running(self.pid))
        pending = journal.read_spooled(operations._directory, run_id)
        self.assertEqual(pending['status'], 'failed')
        self.assertEqual(pending['actor'], 'operator')
        self.assertEqual(pending['request_id'], 'handoff-test')
        self.assertFalse(pending['db_synced'])
        operations.maintenance()
        operations.maintenance()
        self.assertTrue(operations.read_run(run_id)['history_saved'])
        with GaussDB() as db:
            count = db.execute_query_sql('SELECT COUNT(*) FROM wfs_run_history WHERE id=?', params=(run_id,))
            self.assertEqual(count[0][0], 1)

    def test_missed_callback_cannot_launch_a_released_reservation(self):
        job = self.submit()
        core.my_listener(SimpleNamespace(code=EVENT_JOB_MISSED, job_id=job['id']))
        with patch.object(core, 'execute_py') as launch:
            self.execute(job)
            launch.assert_not_called()
        self.assertFalse(runnings.is_running(self.pid))
        self.assertEqual(operations.read_run(job['kwargs']['run_id'])['status'], 'missed')

    def test_preparation_and_process_identity_are_persisted_once_per_stage(self):
        checkpoints = []
        original = operations._persist_record

        def persist(record):
            checkpoints.append(dict(record))
            original(record)

        with patch.object(operations, '_persist_record', side_effect=persist):
            job = self.submit()
            self.assertEqual(self.execute(job), 0)
        self.assertEqual([row['status'] for row in checkpoints],
                         ['queued', 'queued', 'running', 'success', 'success'])
        prepared, running = checkpoints[1:3]
        self.assertEqual(prepared['output_layout'], 'per-run-v1')
        self.assertTrue(prepared['code_version']['entry_sha256'])
        self.assertTrue(running['process_id'])
        self.assertIn('process_identity', running)
        self.assertGreaterEqual(running['start_delay_seconds'], 0)
        self.assertTrue(checkpoints[-1]['history_saved'])

    def test_preparation_failure_keeps_provenance_without_starting(self):
        job = self.submit()
        with (patch.object(admission, 'connection_environment', side_effect=ValueError('missing connection')),
              self.assertLogs(execution.logger, level='ERROR')):
            self.assertEqual(self.execute(job), 1)
        record = operations.read_run(job['kwargs']['run_id'])
        self.assertEqual(record['status'], 'failed')
        self.assertIn('missing connection', record['reason'])
        self.assertTrue(record['code_version']['entry_sha256'])
        self.assertFalse(record['process_id'])
        self.assertFalse(runnings.is_running(self.pid))

    def test_reader_start_failure_still_releases_and_records_terminal_state(self):
        job = self.submit()
        with (patch.object(execution, 'threading') as threads,
              patch('app.bootstrap.execution_requests.wake') as wake,
              self.assertLogs(execution.logger, level='ERROR')):
            reader = threads.Thread.return_value
            reader.ident = None
            reader.start.side_effect = RuntimeError('cannot start log reader')
            self.assertEqual(self.execute(job), 1)
            reader.join.assert_not_called()
            wake.assert_called_once_with()
        record = operations.read_run(job['kwargs']['run_id'])
        self.assertEqual(record['status'], 'failed')
        self.assertTrue(record['history_saved'])
        self.assertTrue(record['log_error'])
        self.assertFalse(runnings.is_running(self.pid))

    def test_registration_failure_after_popen_still_reaps_the_child_once(self):
        job = self.submit()
        children = []
        popen = execution.subprocess.Popen

        def capture(*args, **kwargs):
            children.append(popen(*args, **kwargs))
            return children[-1]

        with (patch.object(execution.subprocess, 'Popen', capture),
              patch.object(runnings, 'set_process', side_effect=RuntimeError('registration failed')),
              patch.object(execution, 'release_reservation', wraps=execution.release_reservation) as release,
              self.assertLogs(execution.logger, level='ERROR')):
            self.assertEqual(self.execute(job), 1)
        release.assert_called_once_with(job['args'][-1])
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].returncode)
        self.assertTrue(children[0].stdout.closed)
        record = operations.read_run(job['kwargs']['run_id'])
        self.assertEqual(record['exit_cause'], 'executor_error')
        self.assertEqual(record['process_id'], children[0].pid)
        self.assertFalse(runnings.is_running(self.pid))

    def test_protected_slot_released_once_even_if_heartbeat_cleanup_fails(self):
        from app.bootstrap import operational_policy
        job = self.submit()
        load = operational_policy.load

        def policy(kind, *args, **kwargs):
            result = load(kind, *args, **kwargs)
            return dict(result, failure_pause=True) if kind == 'task' else result

        slots = []

        def fail(run_id):
            slots.append(bool(runnings.is_running(self.pid)))
            raise RuntimeError('heartbeat unavailable')

        with (patch.object(operational_policy, 'load', policy),
              patch.object(operations, 'forget_run_heartbeat', side_effect=fail),
              patch.object(execution, 'release_reservation', wraps=execution.release_reservation) as release,
              self.assertLogs(operations.logger, level='ERROR')):
            self.assertEqual(self.execute(job), 0)
        # Both the terminal checkpoint and history_saved can clear telemetry.
        self.assertTrue(slots and all(slots))
        release.assert_called_once_with(job['args'][-1])
        self.assertFalse(runnings.is_running(self.pid))
        record = operations.read_run(job['kwargs']['run_id'])
        self.assertEqual(record['status'], 'success')
        self.assertTrue(record['history_saved'])

    def test_running_write_failure_retains_actual_start_evidence(self):
        script = Path(shared._tmp.name) / 'checkpoint.py'
        script.write_text('print("ok")', encoding='utf-8')
        original = journal._spool

        def fail_running(directory, record):
            if record['status'] == 'running':
                raise OSError('running checkpoint unavailable')
            original(directory, record)

        with (patch.object(journal, '_spool', side_effect=fail_running),
              patch('app.bootstrap.runtime_metrics.capacity_event') as event,
              self.assertLogs(execution.logger, level='ERROR')):
            self.assertEqual(execution.execute_py(script, 'checkpoint'), 1)
            self.assertEqual([call.args[0] for call in event.call_args_list], ['started'])
        record = operations.list_runs('checkpoint')[0]
        self.assertEqual(record['status'], 'failed')
        self.assertTrue(record['process_id'])
        self.assertIn('process_identity', record)
        self.assertTrue(record['history_saved'])
        self.assertFalse(runnings.is_running('checkpoint'))
