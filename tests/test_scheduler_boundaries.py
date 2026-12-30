"""Regression contracts for registration, APScheduler callbacks and crash recovery."""
from contextlib import nullcontext
import datetime as dt
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MAX_INSTANCES, EVENT_JOB_MISSED
from apscheduler.schedulers.background import BackgroundScheduler

import test_local_integration  # Configure the temporary database before importing the application.
from app.bootstrap import (core, execution, execution_recovery, journal, operations, schedule_sync,
                           scheduler_events, scheduler_registration, task_loader)
from app.bootstrap.database import GaussDB
from app.bootstrap.dispatch_spec import TaskInvocation
from app.bootstrap.timebase import BUSINESS_TZ


def spec(pid):
    return dict(pid=pid, task_name=pid, dir_name='team/' + pid, group_name='team', folder_name=pid,
                main_file_path='main.py', schedule_configured=True, schedule_enabled=True, start_enabled=True,
                trigger='interval', schedule_rules={'MINUTES': '15'}, max_instances=2, raw_start='true',
                schedule_form={'misfire_grace_seconds': 90}, config_record={'version': 12})


class RegistrationTests(unittest.TestCase):
    def test_full_refresh_preserves_manual_jobs_and_keeps_valid_schedules_after_failure(self):
        scheduler = Mock()
        scheduler.get_jobs.return_value = [SimpleNamespace(id=key) for key in ('manual_wait', 'stale', 'good')]
        scheduler.get_job.side_effect = lambda key: object() if key in {'stale', 'manual_wait'} else None
        bad, good = spec('bad'), spec('good')
        bad['trigger'] = 'invalid'
        with (patch.object(schedule_sync, 'scheduler', scheduler),
              patch.object(schedule_sync, 'should_process_in_dev', return_value=True),
              patch.object(task_loader, 'discover_task_specs', return_value=[bad, good]),
              patch.object(scheduler_registration, 'record_application') as receipt,
              patch.object(schedule_sync, '_sync_job_stats') as stats,
              patch.object(schedule_sync, 'ensure_listener_registered'),
              self.assertLogs(scheduler_registration.logger, 'WARNING')):
            schedule_sync.sync_schedules()

        scheduler.remove_job.assert_called_once_with('stale')
        self.assertEqual([c.args[:3] for c in receipt.call_args_list], [('bad', 12, 'failed'), ('good', 12, 'applied')])
        self.assertTrue(stats.call_args.kwargs['prune_missing'])
        scheduler.add_job.assert_called_once()
        job = scheduler.add_job.call_args.kwargs
        self.assertIs(job['func'], execution.execute_py)
        self.assertEqual(job['args'], TaskInvocation.from_spec('good', good).scheduler_args())
        self.assertEqual(job['kwargs']['limits'], {'misfire_grace_seconds': 90, '_schedule_revision': 12})
        self.assertEqual((job['max_instances'], job['coalesce'], job['misfire_grace_time']), (2, True, 90))
        self.assertNotIn('_schedule_revision', good['schedule_form'])

    def test_failed_targeted_registration_removes_the_new_job_and_propagates_to_publisher(self):
        scheduler = Mock()
        scheduler.get_job.side_effect = [object(), None, object()]
        scheduler.resume_job.side_effect = RuntimeError('cannot resume')
        with (patch.object(scheduler_registration, 'record_application') as receipt,
              self.assertLogs(scheduler_registration.logger, 'WARNING'),
              self.assertRaisesRegex(RuntimeError, 'cannot resume')):
            scheduler_registration.apply_schedule(scheduler, spec('task'), targeted=True, action='refresh')
        self.assertEqual(scheduler.remove_job.call_args_list, [call('task'), call('task')])
        receipt.assert_called_once_with('task', 12, 'failed', 'cannot resume')

    def test_initial_sync_failure_never_announces_readiness_or_starts_downtime_monitor(self):
        with (patch.object(core, 'start_operations') as startup,
              patch('app.bootstrap.system_metrics.cpu_monitor_snapshot'),
              patch.object(schedule_sync, 'sync_schedules', side_effect=RuntimeError('stats unavailable')),
              patch.object(core, 'mark_ready') as ready, patch('app.bootstrap.runtime_snapshot.start') as snapshot,
              self.assertRaisesRegex(RuntimeError, 'stats unavailable')):
            core.aps_start()
        startup.assert_called_once_with()
        ready.assert_not_called()
        snapshot.assert_not_called()

    def test_full_stats_update_uses_one_connection_and_protects_managed_tasks(self):
        managed = 'testJob__test_job1'
        with GaussDB() as db:
            for pid in (managed, 'removed', 'current'):
                db.execute_sql('INSERT INTO wfs_job_stats(pid,task_name,failed_times) VALUES(?,?,3)', params=(pid, pid))
            with (patch.object(schedule_sync, 'GaussDB', return_value=nullcontext(db)) as connect,
                  patch('app.bootstrap.version_registry.registry', side_effect=AssertionError('extra connection'))):
                schedule_sync._sync_job_stats([('current', 'team', 'job', 'New name', 'true')], prune_missing=True)
            connect.assert_called_once_with()
            rows = db.execute_query_sql('SELECT pid,task_name,failed_times FROM wfs_job_stats ORDER BY pid')
        self.assertEqual(rows, [('current', 'New name', 3), (managed, managed, 3)])

    def test_stats_failure_rolls_back_pruning(self):
        db = Mock()
        db.execute_query_sql.side_effect = [[('stale',)], []]
        db.execute_sql.side_effect = [None, RuntimeError('insert failed')]
        with (patch.object(schedule_sync, 'GaussDB', return_value=nullcontext(db)),
              self.assertRaisesRegex(RuntimeError, 'insert failed')):
            schedule_sync._sync_job_stats([('new', '', '', '', 'false')], prune_missing=True)
        db.set_rollback.assert_called_once_with()
        db.set_commit.assert_not_called()


class EventTests(unittest.TestCase):
    def test_repeated_registration_delivers_each_event_once_with_all_planned_times(self):
        scheduler = BackgroundScheduler(timezone=BUSINESS_TZ)
        pid = 'scheduler_events'
        first = BUSINESS_TZ.localize(dt.datetime(2025, 1, 1, 10, 0))
        plans = [first, first + dt.timedelta(minutes=15)]
        with (patch.object(scheduler_events, 'scheduler', scheduler),
              patch.object(scheduler_events, 'discover_task_specs', return_value=[spec(pid)])):
            self.assertIs(core.my_listener, scheduler_events.my_listener)
            for _ in range(3):
                scheduler_events.ensure_listener_registered()
            for event in (SimpleNamespace(code=EVENT_JOB_MAX_INSTANCES, job_id=pid, scheduled_run_times=plans),
                          SimpleNamespace(code=EVENT_JOB_MISSED, job_id=pid, scheduled_run_time=first),
                          SimpleNamespace(code=EVENT_JOB_ERROR, job_id=pid)):
                scheduler._dispatch_event(event)
        records = operations.list_runs(pid)
        self.assertCountEqual([(r['status'], r['scheduled_time']) for r in records],
                              [('skipped', '2025-01-01 10:00:00'), ('skipped', '2025-01-01 10:15:00'),
                               ('missed', '2025-01-01 10:00:00')])
        with GaussDB() as db:
            for table in ('wfs_run_history', 'wfs_schedule_history'):
                rows = db.execute_query_sql('SELECT COUNT(*) FROM ' + table + ' WHERE pid=?', params=(pid,))
                self.assertEqual(rows[0][0], 3)


class RecoveryTests(unittest.TestCase):
    def test_invalid_active_index_cannot_leave_a_partially_interrupted_batch(self):
        interrupt = Mock()
        with (patch.object(journal, 'cleanup_pending', return_value=[]),
              patch.object(journal, 'active', side_effect=OSError('unreadable')),
              self.assertRaisesRegex(OSError, 'unreadable')):
            execution_recovery.recover_active(Path('unused'), ['db-only'], read_run=Mock(), recover_record=interrupt)
        interrupt.assert_not_called()

    def test_periodic_recovery_skips_newer_files_rotates_failures_and_honors_deadline(self):
        directory = Path('unused')
        ids = [f'{i:032x}' for i in range(5)]
        repair = Mock(side_effect=[OSError('temporary failure'), False, True])
        paths = Mock(side_effect=[Mock(exists=Mock(return_value=i == 0)) for i in range(4)])
        with (patch.object(journal, 'pending', return_value=[{'run_id': rid} for rid in ids]) as scan,
              patch.object(journal, 'defer') as defer,
              patch.object(execution_recovery, 'time') as clock, self.assertLogs(execution_recovery.logger, 'ERROR')):
            clock.monotonic.side_effect = [0, 1, 2, 3, 4]
            count = execution_recovery.replay_pending(directory, 5, 4, run_path=paths, repair=repair)
        scan.assert_called_once_with(directory, 5, include_spooled=False)
        self.assertEqual(count, 1)
        self.assertEqual(repair.call_args_list, [call(rid) for rid in ids[1:4]])
        self.assertEqual(defer.call_args_list, [call(directory, ids[0], seconds=300),
                                               call(directory, ids[1]), call(directory, ids[2])])
