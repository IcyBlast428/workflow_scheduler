"""Fault injection uses disposable schemas, local scratch directories and no external senders."""
import datetime as dt
import json
import os
from pathlib import Path
import signal
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_local_integration
from app.bootstrap import (admission, dispatch_control, execution, execution_requests as queue,
                           execution_state, journal, notifications, operational_policy, operations,
                           readiness, schedule_spool, scheduler_health)
from app.bootstrap.database import GaussDB
from app.bootstrap.timebase import business_now
from app.bootstrap.scheduled_executor import ScheduledExecutor


class StabilityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(operations, '_directory', self.root / 'executions'))
        self.enterContext(patch.object(dispatch_control, '_next_start', 0))
        self.job = SimpleNamespace(func=execution.execute_py, args=['main.py','reports','reports'],
                                   kwargs={'limits':{'_schedule_revision':4}}, misfire_grace_time=60)

    def defer(self, planned):
        with patch.object(queue, 'load', side_effect=OSError('offline')), self.assertLogs(schedule_spool._log):
            ScheduledExecutor(1).submit_job(self.job, [planned])
        self.assertEqual(len(list(schedule_spool.directory().glob('*.json'))), 1)
        self.assertFalse(queue.snapshot())

    def _recover_pair(self, merge):
        now = business_now().replace(hour=12)
        older, newer = (now - dt.timedelta(seconds=n) for n in (30, 5))
        if merge:
            with patch.object(operational_policy, 'business_now', return_value=now-dt.timedelta(days=1)):
                operational_policy.save('task', 'reports', dict(operational_policy.load('task', 'reports'),
                                                               merge_pending=True), 'admin')
        with (patch.object(queue, 'business_now', return_value=now),
              patch('app.bootstrap.core.call_task_once', return_value='run') as start,
              patch.object(queue, 'dispatch_ticks', return_value=[True, True])):
            self.defer(older)
            queue.enqueue_scheduled(self.job, newer)
            # Restart with the receipt still outside the current replay batch.
            with patch.object(schedule_spool, '_pending', {}), patch.object(schedule_spool, 'recover'):
                queue._dispatch_loop()
                start.assert_not_called()
            queue._dispatch_loop()
        calls = [call.kwargs['context']['scheduled_time'] for call in start.call_args_list]
        self.assertEqual(calls, [str(newer)] if merge else [str(older), str(newer)])

    def test_receipt_does_not_block_unrelated_tasks(self):
        now = business_now()
        self.defer(now - dt.timedelta(seconds=5))
        queue.enqueue_scheduled(self.job, now)
        queue.enqueue('other', 'manual', {}, 'admin')
        with patch('app.bootstrap.core.call_task_once', return_value='unrelated') as start:
            queue.dispatch()
            self.assertEqual([c.args[0] for c in start.call_args_list], ['other'])
        self.assertEqual(queue.snapshot('reports')[0]['status'], 'pending')

    def test_recover_before_dispatch_preserves_fifo(self):
        self._recover_pair(False)

    def test_recover_before_dispatch_only_runs_latest_when_merged(self):
        self._recover_pair(True)
        self.assertCountEqual([r['status'] for r in queue.snapshot()], ['merged', 'accepted'])

    def test_older_receipt_after_newer_dispatch_requires_review(self):
        now = business_now()
        self.defer(now - dt.timedelta(seconds=10))
        with patch.object(schedule_spool, '_pending', {}), patch('app.bootstrap.core.call_task_once', return_value='run'):
            queue.enqueue_scheduled(self.job, now)
            queue.dispatch()
        schedule_spool.recover(queue._persist_scheduled)
        self.assertCountEqual([r['status'] for r in queue.snapshot()], ['rejected', 'accepted'])

    def test_outage_before_read_does_not_adopt_later_parameters(self):
        planned = business_now() - dt.timedelta(seconds=5)
        self.defer(planned)
        policy = operational_policy.load('task', 'reports')
        operational_policy.save('task', 'reports', dict(policy, parameters={'region':'changed'}), 'admin')
        with patch.object(queue, '_unverified_policy', side_effect=OSError('offline')), self.assertLogs(schedule_spool._log):
            queue.enqueue_scheduled(self.job, planned)
        schedule_spool.recover(queue._persist_scheduled)
        row, = queue.snapshot()
        self.assertEqual(row['status'], 'rejected')
        self.assertNotIn('changed', row['context'])
        self.assertIn('参数', row['message'])

    def test_retry_conflict_blocks_new_direct_calls_but_not_receipt_replay(self):
        pid = 'reports'
        policy = operational_policy.load('task', pid)
        operational_policy.save('task', pid, dict(policy, idempotent=True, retry_enabled=True, retry_limit=1), 'admin')
        key = 'manual_request_first'
        admission.manual_request('admin', pid, key, lambda: 'original', direct=True)
        retry = queue.enqueue(pid, 'retry', dict(retry_attempt=1), 'automatic-retry', delay=60)
        replay = admission.manual_request('admin', pid, key, self.fail, direct=True)
        self.assertTrue(replay['replayed'])
        with self.assertRaises(admission.RetryConflict):
            admission.manual_request('admin', pid, 'manual_request_second', self.fail, direct=True)
        queue.cancel(retry)
        result = admission.manual_request('admin', pid, 'manual_request_second', lambda: 'ok', direct=True)
        self.assertEqual(result['run_id'], 'ok')

    def test_unconfirmed_cleanup_does_not_starve_new_history(self):
        first = operations.create_run('cleanup')
        operations.update_run(first, status='timed_out', state=-9, end_time=operations.now(),
                              cleanup_pending=True, history_saved=True, process_id=123456)
        second = operations.create_run('unrelated')
        operations.update_run(second, status='success', state=0, end_time=operations.now())
        with (patch.dict(os.environ, {'WFS_MAINTENANCE_BATCH':'1'}),
              patch('app.bootstrap.process_guard.stopped', return_value=False)):
            operations.maintenance()
            operations.maintenance()
        self.assertTrue(operations.read_run(first)['cleanup_pending'])
        self.assertTrue(operations.read_run(second)['history_saved'])

    def test_outage_before_policy_read_and_duplicate_firing(self):
        planned = business_now()
        self.defer(planned)
        schedule_spool.recover(queue._persist_scheduled)
        queue.enqueue_scheduled(self.job, planned)
        rows = queue.snapshot()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['status'], 'pending')
        self.assertEqual(json.loads(rows[0]['context'])['schedule_revision'], 4)
        self.assertEqual(rows[0]['expires_at'], str(planned + dt.timedelta(seconds=60)))
        self.assertFalse(list(schedule_spool.directory().glob('*.json')))

    def test_real_scheduler_defers_an_offline_firing_without_running_the_script(self):
        from apscheduler.events import EVENT_JOB_SUBMITTED
        from app import extensions
        from app.bootstrap.timebase import TIMEZONE_NAME
        monitor = scheduler_health.Monitor()
        scheduler = extensions.MonitoredScheduler(timezone=TIMEZONE_NAME,
                                                   executors={'default': ScheduledExecutor(1)})
        submitted = threading.Event()
        scheduler.add_listener(lambda event: submitted.set(), EVENT_JOB_SUBMITTED)
        scheduler.add_job(self.job.func, 'date', run_date=business_now(), args=self.job.args,
                          kwargs=self.job.kwargs, misfire_grace_time=60)
        with (patch.object(extensions, 'monitor', monitor),
              patch.object(queue, 'load', side_effect=OSError('offline')),
              self.assertLogs(schedule_spool._log)):
            scheduler.start()
            try:
                self.assertTrue(submitted.wait(5))
            finally:
                scheduler.shutdown()
        self.assertIn('trigger', monitor._workers)
        self.assertFalse(queue.snapshot())
        schedule_spool.recover(queue._persist_scheduled)
        self.assertEqual([row['status'] for row in queue.snapshot()], ['pending'])

    def test_unreadable_receipt_retained_without_blocking_other_plans(self):
        planned = business_now()
        self.defer(planned)
        damaged = next(schedule_spool.directory().glob('*.json'))
        damaged.write_text('invalid')
        os.utime(damaged, (1, 1))
        self.assertTrue(schedule_spool.has_backlog())
        with self.assertLogs(schedule_spool._log):
            with self.assertRaises(ValueError):
                queue.enqueue_scheduled(self.job, planned)
            with patch.object(queue, 'load', side_effect=OSError('offline')):
                queue.enqueue_scheduled(self.job, planned - dt.timedelta(seconds=1))
            schedule_spool.recover(queue._persist_scheduled)
        self.assertEqual(damaged.read_text(), 'invalid')
        self.assertEqual([row['status'] for row in queue.snapshot()], ['pending'])

    def test_ambiguous_commit_does_not_replace_an_existing_dispatch(self):
        original = queue._persist_scheduled
        def lost(item, **kwargs):
            original(item, **kwargs)
            raise OSError('lost commit ack')
        with patch.object(queue,'_persist_scheduled',lost), self.assertLogs(schedule_spool._log):
            key = queue.enqueue_scheduled(self.job, business_now())
        with admission.store() as db:
            db.execute("UPDATE work_requests SET status='unknown' WHERE id=?", (key,))
        schedule_spool.recover(queue._persist_scheduled)
        self.assertEqual([r['status'] for r in queue.snapshot()], ['unknown'])

    def test_snapshot_is_private_and_pinned_when_database_write_fails(self):
        task = operational_policy.load('task','reports')
        operational_policy.save('task','reports',dict(task,parameters={'region':'keep-private'}),'admin')
        planned = business_now()
        with patch.object(queue,'_full',side_effect=OSError('offline')), self.assertLogs(schedule_spool._log):
            queue.enqueue_scheduled(self.job, planned)
        saved = next(schedule_spool.directory().glob('*.json'))
        self.assertNotIn('keep-private', saved.read_text())
        task = operational_policy.load('task','reports')
        operational_policy.save('task','reports',dict(task,parameters={'region':'new'}),'admin')
        schedule_spool.recover(queue._persist_scheduled)
        self.assertEqual(json.loads(queue.snapshot()[0]['context'])['parameters']['region'], 'keep-private')

    def test_maintenance_between_failure_and_recovery_prevents_launch(self):
        self.defer(business_now() - dt.timedelta(seconds=2))
        admission.set_maintenance(True, 0, 'hold', 'admin')
        admission.set_maintenance(False, 1, '', 'admin')
        schedule_spool.recover(queue._persist_scheduled)
        self.assertEqual(queue.snapshot()[0]['status'], 'cancelled')

    def test_outage_does_not_extend_expiry(self):
        self.defer(business_now()-dt.timedelta(seconds=70))
        schedule_spool.recover(queue._persist_scheduled)
        self.assertEqual(queue.snapshot()[0]['status'], 'expired')

    def test_disk_unavailable_still_admits_to_healthy_database(self):
        with patch.object(schedule_spool, '_save', side_effect=OSError('full')), self.assertLogs(schedule_spool._log):
            queue.enqueue_scheduled(self.job, business_now())
        self.assertEqual(queue.snapshot()[0]['status'],'pending')

    def test_full_queue_does_not_block_history_alert_or_retry_recovery(self):
        pid = 'reports'
        task = operational_policy.load('task',pid)
        operational_policy.save('task',pid, dict(task,idempotent=True,retry_enabled=True,retry_limit=1), 'admin')
        with GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_job_stats(pid,task_name,failed_times,email_receiver) VALUES(?,?,0,?)',
                           params=(pid,pid,'test@example.invalid'))
        run = operations.create_run(pid)
        record = operations.update_run(run, status='failed', state=1, end_time=operations.now(),
                                       exit_cause='script_error', retry_pending=True, code_version={'task_release':'a'*32})
        with (patch.object(queue,'_full',return_value=True),
              patch.object(notifications,'get_runtime_env',return_value='production'),
              self.assertLogs(operations.logger)):
            self.assertFalse(operations.complete_run(record))
            self.assertTrue(operations.read_run(run)['history_saved'])
            self.assertTrue(operations.read_run(run)['retry_pending'])
            self.assertEqual(journal.pending(operations._directory, 5)[0]['run_id'],run)
        self.assertFalse(queue.snapshot())
        with self.assertRaises(admission.RetryConflict):
            admission.manual_request('admin', pid, 'manual_before_retry', self.fail, direct=True)
        operations.maintenance()
        operations.maintenance()
        self.assertFalse(operations.read_run(run)['retry_pending'])
        self.assertFalse(journal.pending(operations._directory, 5))
        self.assertEqual([r['id'] for r in queue.snapshot()], ['retry_'+run])
        with GaussDB() as db:
            self.assertEqual(db.execute_query_sql('SELECT failed_times FROM wfs_job_stats WHERE pid=?',params=(pid,)),[(1,)])
            self.assertEqual(db.execute_query_sql('SELECT count(*) FROM wfs_notifications WHERE pid=?',params=(pid,)),[(1,)])
            self.assertEqual(db.execute_query_sql('SELECT count(*) FROM wfs_run_history WHERE id=?',params=(run,)),[(1,)])

    @unittest.skipIf(os.name=='nt','POSIX signals')
    def test_signal_exit_is_not_platform_timeout_or_cancel(self):
        script = self.root / 'terminate.py'
        for sig in ('SIGKILL','SIGTERM','SIGHUP'):
            script.write_text(f'import os,signal\nos.kill(os.getpid(), signal.{sig})\n')
            with patch.object(queue, 'retry_result') as retry:
                self.assertEqual(execution.execute_py(str(script),sig), execution_state.SIGNALLED)
                retry.assert_not_called()
            row = operations.list_runs(sig)[0]
            self.assertEqual(row['exit_code'], -int(getattr(signal,sig)))
            self.assertEqual(row['exit_signal'], int(getattr(signal,sig)))
            self.assertEqual(row['status'],'failed')
            self.assertIn(sig, row['reason'])
            self.assertTrue(row['history_saved'])
        self.assertEqual(execution._exit_result(-signal.SIGXCPU,False,False)[0], execution_state.RESOURCE_LIMIT)
        self.assertEqual(execution._exit_result(-15,True,False)[0], -15)
        self.assertEqual(execution._exit_result(-9,True,True)[0], -1)

    def test_real_timeout_keeps_both_platform_cause_and_signal(self):
        script = self.root / 'timeout_task.py'
        script.write_text('import time\ntime.sleep(10)\n')
        self.assertEqual(execution.execute_py(str(script),'timeout-test',timeout_seconds=.4), -9)
        row = operations.list_runs('timeout-test')[0]
        self.assertEqual((row['status'],row['exit_cause']),('timed_out','timeout'))
        if os.name!='nt':
            self.assertEqual(row['exit_code'],-signal.SIGTERM)

    def test_worker_stalls_failures_and_recovery_are_independent(self):
        monitor = scheduler_health.Monitor()
        with patch.object(scheduler_health.time,'monotonic',return_value=100) as clock:
            for name in ('trigger','dispatch','maintenance'):
                monitor.watch(name)
            self.assertEqual(monitor.snapshot()['status'],'ready')
            monitor.pulse('dispatch', success=False)
            self.assertEqual(monitor.snapshot()['status'],'degraded')
            clock.return_value = 161
            monitor.pulse('maintenance')
            monitor.pulse('trigger')
            self.assertEqual(monitor.snapshot()['status'],'unavailable')
            monitor.pulse('dispatch')
            self.assertEqual(monitor.snapshot()['status'],'ready')
            worker = threading.Thread(target=monitor.watch, args=('trigger',))
            worker.start()
            worker.join(5)
            self.assertFalse(monitor.snapshot()['workers']['trigger']['alive'])
            self.assertEqual(monitor.snapshot()['status'],'unavailable')

    def test_readiness_proxy_handles_unreachable_scheduler(self):
        import requests
        with (patch('app.settings.WFS_SCHEDULER_CONTROL_URL','http://localhost:18009'),
              patch('app.settings.WFS_ENABLE_SCHEDULER',False),
              patch.object(requests,'get',side_effect=requests.ConnectionError('private-host'))):
            result=readiness.snapshot()
            self.assertFalse(result['ready'])
            self.assertNotIn('private-host', str(result))

    def test_readiness_proxy_only_shares_worker_progress(self):
        import requests
        monitor = scheduler_health.Monitor()
        for name in ('trigger', 'dispatch', 'maintenance'):
            monitor.watch(name)
        monitor.pulse('dispatch', success=False)
        with (patch('app.settings.WFS_SCHEDULER_CONTROL_URL', 'http://localhost:18009'),
              patch('app.settings.WFS_ENABLE_SCHEDULER', False), patch.object(requests, 'get') as get):
            for healthy, expected in [(True, 'degraded'), (False, 'unavailable')]:
                progress = monitor.snapshot()
                progress['message'] = 'private-host'
                progress['workers']['dispatch']['details'] = 'private-host'
                get.return_value.status_code = 200 if healthy else 503
                get.return_value.json.return_value = {'data': {'ready': healthy, 'components': {'scheduler': progress}}}
                result = readiness.snapshot()
                self.assertEqual(result['ready'], healthy)
                self.assertEqual(result['components']['scheduler']['status'], expected)
                self.assertIn('队列派发', result['components']['scheduler']['message'])
                self.assertNotIn('private-host', str(result))
                monitor = scheduler_health.Monitor()
