"""Restart reconciliation, admission guards and process timing in isolated storage."""
import datetime as dt
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_local_integration
from app.bootstrap import (admission, attention, core, dispatch_control, downtime, execution,
                           execution_requests as queue, failure_guard, notifications,
                           operational_policy as policy, operations, process_guard, schedule_spool, task_loader)
from app.bootstrap.database import GaussDB
from app.bootstrap.global_vars import runnings
from app.bootstrap.timebase import business_now


class ResilienceTests(unittest.TestCase):
    pid = 'recover_test'

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(operations, '_directory', self.root / 'executions'))
        self.enterContext(patch.object(dispatch_control, '_next_start', 0))
        self.script = self.root / 'main.py'
        self.script.write_text('print(42)')
        self.now = business_now()
        self.first = self.now - dt.timedelta(minutes=3)
        self.spec = dict(pid=self.pid, task_name='report', trigger='interval', schedule_rules={'MINUTES': '1'},
                         config_record={'version': 7}, task_release='a'*32, start_enabled=True,
                         schedule_enabled=True, main_file='main.py', main_file_path=str(self.script), max_instances=4)
        self.job = SimpleNamespace(id=self.pid, args=[str(self.script), self.pid], func=execution.execute_py,
                                   next_run_time=self.first, kwargs={'limits': {'_schedule_revision': 7}},
                                   misfire_grace_time=600)
        self.plan = downtime.capture([self.job])[self.pid]

    def configure(self, **kw):
        with patch.object(policy, 'business_now', return_value=self.now-dt.timedelta(days=10)):
            return policy.save('task', self.pid, dict(policy.load('task', self.pid), **kw), 'admin')

    def reconcile(self, budget=20):
        return downtime.reconcile(self.spec, self.plan, self.now, budget)

    def test_upgrade_and_default_only_record_missing_firings(self):
        self.assertEqual(downtime.previous(), {})
        downtime.save({self.pid: self.plan})
        self.assertEqual(downtime.previous()[self.pid], self.plan)
        self.assertNotIn(self.pid, next(downtime._checkpoint().glob('*.json')).read_text())
        self.assertEqual(self.reconcile(), 0)
        self.assertEqual(self.reconcile(), 0)
        summary, = queue.snapshot()
        self.assertEqual((summary['status'], summary['kind']), ('expired','missed'))
        self.assertEqual(json.loads(summary['context'])['missed_count'], 3)
        self.assertFalse(summary['confirmable'])

    def test_latest_excludes_uncertain_dispatch_and_local_receipt(self):
        self.configure(idempotent=True, missed_policy='latest')
        key = queue.enqueue_scheduled(self.job, self.now-dt.timedelta(minutes=1))
        with admission.store() as db:
            db.execute("UPDATE work_requests SET status='unknown' WHERE id=?", (key,))
        with patch.object(queue,'load',side_effect=OSError()), self.assertLogs(schedule_spool._log):
            queue.enqueue_scheduled(self.job, self.now-dt.timedelta(minutes=2))
        self.assertEqual(self.reconcile(), 1)
        self.assertEqual(self.reconcile(), 0)
        row, = [r for r in queue.snapshot() if r['status']=='pending']
        self.assertEqual(row['kind'], 'backfill')
        self.assertEqual(json.loads(row['context'])['scheduled_time'], str(self.first))
        self.assertEqual(row['id'], downtime._request_id(self.pid,self.first))
        self.assertEqual([r['status'] for r in queue.snapshot() if r['id']==key], ['unknown'])

    def test_daily_is_bounded_and_ordered(self):
        self.configure(idempotent=True, missed_policy='daily', missed_limit=3)
        self.spec.update(trigger='daily_times',schedule_rules={'TIMES':['02:00','09:00']})
        self.plan['next'] = str((self.now-dt.timedelta(days=10)).replace(hour=2,minute=0,second=0,microsecond=0))
        self.assertEqual(self.reconcile(2), 2)
        rows = sorted((r for r in queue.snapshot() if r['status']=='pending'), key=lambda r:r['due_at'])
        days = [json.loads(r['context'])['business_date'] for r in rows]
        self.assertEqual(len(set(days)),2)
        self.assertEqual(days,sorted(days))
        self.assertTrue(all(r['expires_at'] > r['due_at'] for r in rows))

    def test_restart_scanner_and_ordinary_dispatch_execute_one_bounded_backfill(self):
        from app.extensions import scheduler
        from app.bootstrap import release_files, version_registry
        import sys
        self.configure(idempotent=True, missed_policy='latest')
        downtime.save({self.pid:self.plan})
        with (patch('app.bootstrap.schedule_scope.should_process_in_dev', return_value=True),
              patch('app.bootstrap.task_loader.discover_task_specs',return_value=[self.spec]),
              patch.object(scheduler,'get_jobs',return_value=[]),
              patch.object(downtime,'time') as clock):
            clock.sleep.side_effect = StopIteration
            with self.assertRaises(StopIteration):
                downtime.monitor(self.now)
        self.assertEqual(downtime.previous(),{})
        self.assertEqual(queue.queue_status()['counts']['pending'],1)
        code = self.root / 'code'
        code.mkdir()
        marker = self.root / 'business-day'
        (code / 'main.py').write_text(f'import os\nfrom pathlib import Path\nPath({str(marker)!r}).write_text(os.environ["WFS_BUSINESS_DATE"])')
        release = dict(pid=self.pid, version=self.spec['task_release'], status='applied', main_file='main.py',
                       manifest=[{'path': 'main.py'}], python=sys.executable)
        with (patch.object(task_loader, 'get_task_spec',return_value=self.spec),
              patch.object(version_registry,'release',return_value=release),
              patch.object(release_files,'release_dir',return_value=self.root),
              patch.object(scheduler,'add_job') as add):
            queue.dispatch()
            job=add.call_args.kwargs
            self.addCleanup(core.abort_manual_submission,job['id'])
            self.assertEqual(job['func'](*job['args'], **job['kwargs']),0)
            queue.dispatch()
            self.assertEqual(add.call_count,1)
        self.assertEqual(marker.read_text(),str((self.now-dt.timedelta(minutes=1)).date()))
        run, = operations.list_runs(self.pid)
        self.assertEqual((run['source'],run['downtime']),('backfill','latest'))

    def test_queue_expiry_remains_distinct_from_launch_expiry(self):
        queue.enqueue_scheduled(self.job,self.now-dt.timedelta(hours=1))
        self.assertEqual(queue.snapshot()[0]['exit_cause'],'queue_timeout')
        self.assertEqual(queue.queue_status()['items'][0]['exit_cause'],'queue_timeout')
        self.assertFalse(operations.list_runs(self.pid))

    def test_confirmation_is_scoped_once_and_version_checked(self):
        self.configure(idempotent=True, missed_policy='confirm')
        self.spec.update(trigger='date', schedule_rules={'RUN_DATE':str(self.first)})
        self.assertEqual(self.reconcile(),0)
        item, = queue.snapshot()
        self.assertTrue(item['confirmable'])
        self.assertTrue(queue.queue_status()['items'][0]['confirmable'])
        with patch('app.bootstrap.task_loader.get_task_spec',return_value=self.spec):
            with self.assertRaises(ValueError):
                downtime.confirm('other',item['id'],'user')
            key = downtime.confirm(self.pid,item['id'],'user')
            self.assertEqual(downtime.confirm(self.pid,item['id'],'user'), key)
        request, = [r for r in queue.snapshot() if r['status']=='pending']
        ctx = json.loads(request['context'])
        self.assertEqual(ctx['actor'],'user')
        self.assertEqual(ctx['scheduled_time'],str(self.first))
        with patch.object(task_loader, 'get_task_spec',return_value=dict(self.spec,task_release='b'*32)):
            queue.dispatch()
        self.assertEqual([r['status'] for r in queue.snapshot() if r['id']==key],['cancelled'])

    def test_queued_downtime_backfill_cannot_cross_maintenance(self):
        self.configure(idempotent=True, missed_policy='latest')
        self.assertEqual(self.reconcile(), 1)
        admission.set_maintenance(True, 0, 'hold', 'admin')
        admission.set_maintenance(False, 1, '', 'admin')
        with patch.object(task_loader, 'get_task_spec', return_value=self.spec), patch.object(core.scheduler, 'add_job') as add:
            queue.dispatch()
            add.assert_not_called()
        rows = queue.snapshot()
        self.assertEqual([r['status'] for r in rows if r['kind'] == 'missed'], ['expired'])
        row, = [r for r in rows if r['kind'] == 'backfill']
        self.assertEqual(row['status'], 'cancelled')
        self.assertIn('维护', row['message'])

    def test_downtime_backfill_rechecks_maintenance_at_process_launch(self):
        run = operations.create_run(self.pid, source='backfill', downtime='latest', scheduled_time=str(self.first))
        admission.set_maintenance(True, 0, 'hold', 'admin')
        admission.set_maintenance(False, 1, '', 'admin')
        with patch.object(execution.subprocess, 'Popen') as popen:
            execution.execute_py(self.script, self.pid, run_id=run)
            popen.assert_not_called()
        self.assertEqual(operations.read_run(run)['status'], 'cancelled')

    def test_disabled_changed_or_maintenance_does_not_restart(self):
        self.configure(idempotent=True, missed_policy='latest')
        for changed in [dict(start_enabled=False),dict(config_record={'version':8}),dict(main_file_path='new')]:
            self.assertEqual(downtime.reconcile(dict(self.spec,**changed),self.plan,self.now,20),0)
        self.assertFalse(queue.snapshot())
        admission.set_maintenance(True,0,'hold','admin')
        admission.set_maintenance(False,1,'','admin')
        self.assertEqual(self.reconcile(),0)
        self.assertEqual([r['status'] for r in queue.snapshot()],['expired'])

    def test_invalid_policy_and_queue_saturation(self):
        for form in [dict(missed_policy='latest'),dict(missed_limit=8),dict(failure_warn=5),
                     dict(cooldown_minutes=0),dict(failure_pause=1),dict(launch_timeout_seconds=-1)]:
            with self.assertRaises(ValueError):
                self.configure(**form)
        self.configure(idempotent=True, missed_policy='daily')
        with patch.object(queue,'_full',return_value=True):
            self.assertEqual(self.reconcile(),0)
        self.assertEqual([r['kind'] for r in queue.snapshot()],['missed'])

    def test_slow_checkpoint_cannot_delay_process_deadline_or_misclassify_fast_exit(self):
        marker = self.root / 'late-output'
        self.script.write_text(f'import time\nfrom pathlib import Path\ntime.sleep(.8)\nPath({str(marker)!r}).touch()')
        original = execution.update_run
        def slow(*args, **kwargs):
            if kwargs.get('status') == 'running':
                time.sleep(1.2)
            return original(*args, **kwargs)
        with patch.object(execution,'update_run',slow):
            self.assertEqual(execution.execute_py(self.script,self.pid,timeout_seconds=.5),-9)
            self.assertFalse(marker.exists())
            self.script.write_text('print("fast")')
            self.assertEqual(execution.execute_py(self.script,self.pid,timeout_seconds=.8),0)

    def test_launch_expiry_has_no_process_or_retry(self):
        self.configure(launch_timeout_seconds=1)
        run_id = operations.create_run(self.pid)
        operations.update_run(run_id,created_at=str(self.first))
        with patch.object(execution.subprocess,'Popen') as popen:
            execution.execute_py(self.script,self.pid,run_id=run_id)
            popen.assert_not_called()
        record = operations.read_run(run_id)
        self.assertEqual((record['exit_cause'],record['status']),('launch_timeout','missed'))
        self.assertFalse(record['retry_pending'])

    def test_unconfirmed_termination_holds_only_that_task_until_recheck(self):
        self.script.write_text('import time\ntime.sleep(20)')
        with patch.object(process_guard,'stopped',return_value=False):
            self.assertEqual(execution.execute_py(self.script,self.pid,timeout_seconds=.3),-9)
        run, = operations.list_runs(self.pid)
        self.addCleanup(runnings.confirm_cleanup,run['run_id'])
        self.assertTrue(run['cleanup_pending'])
        self.assertIsNone(runnings.claim(self.pid,10))
        self.assertFalse(runnings.is_running(self.pid))
        runnings.confirm_cleanup(run['run_id'])
        operations.maintenance(recover=True)
        self.assertIn(run['run_id'],runnings.cleanup_tasks())
        operations.maintenance()
        self.assertNotIn(run['run_id'],runnings.cleanup_tasks())
        self.assertFalse(operations.read_run(run['run_id'])['cleanup_pending'])

    def stats(self):
        with GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_job_stats(pid,task_name,failed_times,email_receiver) VALUES(?,?,0,?)',
                           params=(self.pid,'report','test@example.invalid'))

    def test_default_warns_and_escalates_without_blocking(self):
        self.stats()
        self.script.write_text('import missing_resilience_module')
        with (patch.object(notifications,'get_runtime_env',return_value='production'),
              patch.object(attention,'discover_task_specs',return_value=[self.spec])):
            for i in range(6):
                dispatch_control._next_start=0
                execution.execute_py(self.script,self.pid)
                if i in (2,4):
                    levels = [r['severity'] for r in attention.snapshot()['issues'] if 'severity' in r]
                    self.assertEqual(levels,['warning' if i==2 else 'critical'])
        with GaussDB() as db:
            alerts = db.execute_query_sql('SELECT payload FROM wfs_notifications ORDER BY created_at')
        self.assertEqual(len(alerts),3)
        self.assertEqual(sum(json.loads(r[0])['critical'] for r in alerts),1)
        self.assertEqual(failure_guard.automatic_limit(self.pid,policy.load('task',self.pid),4),4)

    def test_cooldown_then_one_probe_then_success_restores_capacity(self):
        self.stats()
        settings=self.configure(failure_pause=True, failure_warn=1, failure_high=2, failure_limit=2)
        self.script.write_text('import missing_resilience_module')
        for _ in range(2):
            dispatch_control._next_start=0
            execution.execute_py(self.script,self.pid)
        with self.assertRaises(admission.PlanCancelled):
            failure_guard.automatic_limit(self.pid,settings,4)
        with patch.object(task_loader, 'get_task_spec',return_value=self.spec):
            queue.enqueue_scheduled(self.job,business_now())
            queue.dispatch()
            self.assertEqual(queue.snapshot()[0]['status'],'cancelled')
            with (patch.object(failure_guard,'business_now',return_value=self.now+dt.timedelta(hours=1)),
                  patch.object(core.scheduler,'add_job') as add):
                context=dict(source='scheduled',schedule_revision=7,scheduled_args=self.job.args,scheduled_limits={})
                core.call_task_once(self.pid,context=context)
                job=add.call_args.kwargs
                self.addCleanup(core.abort_manual_submission,job['id'])
                with self.assertRaises(admission.CapacityUnavailable):
                    core.call_task_once(self.pid,context=context)
                self.script.write_text('print("ok")')
                self.assertEqual(job['func'](*job['args'], **job['kwargs']),0)
        self.assertEqual(failure_guard.automatic_limit(self.pid,settings,4),4)
