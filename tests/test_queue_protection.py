"""Queue admission, ordering, resource gates and outbox transitions in an isolated schema."""
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
import unittest

import test_local_integration
from app.bootstrap import (admission, core, dispatch_control as control, execution_requests as queue,
                           running_state, operational_policy as policy, operations, queue_monitor, schedule_spool)
from app.bootstrap.database import GaussDB
from app.bootstrap.timebase import business_now


class QueueProtectionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(operations,'_directory',self.root / 'executions'))
        self.enterContext(patch.object(control,'_next_start',0))
        self.now = business_now()
        self.job = SimpleNamespace(args=['main.py','sync','sync'], kwargs={'limits':{'_schedule_revision':1}},
                                   misfire_grace_time=600)

    def configure(self, **kw):
        return policy.save('dispatch','',dict(policy.load('dispatch'),**kw),'admin')

    def task(self, pid='sync', **kw):
        return policy.save('task',pid,dict(policy.load('task',pid),**kw),'admin')

    def test_defaults_and_invalid_settings(self):
        task = policy.load('task','sync')
        self.assertEqual((task['queue_priority'],task['merge_pending'],task['long_task']),(0,False,False))
        dispatch = policy.load('dispatch')
        self.assertEqual((dispatch['disk_min_mb'],dispatch['max_long_active']),(0,0))
        for values in (dict(long_task=1),dict(queue_priority=True),dict(queue_priority=2),dict(merge_pending='true')):
            with self.assertRaises(ValueError):
                self.task(**values)
        for values in (dict(max_long_active=21),dict(disk_min_mb=-1),dict(backlog_percent=101),dict(backlog_wait_seconds=False)):
            with self.assertRaises(ValueError):
                self.configure(**values)

    def test_priority_before_limit_and_aged_fifo(self):
        self.configure(max_active=1)
        self.task('critical',queue_priority=1)
        self.task('low',queue_priority=-1)
        now=str(self.now)
        with admission.store() as db:
            db.executemany("INSERT INTO work_requests(id,pid,kind,status,created_at,due_at,payload) VALUES(?,?,'manual','pending',?,?,?)",
                           [(f'regular_{i:016}','regular',now,now,'{"actor":"admin"}') for i in range(110)])
        queue.enqueue('critical','manual',{},'admin')
        low=queue.enqueue('low','manual',{},'admin')
        self.assertEqual(queue.queue_status(pid='critical')['items'][0]['queue_priority'],1)
        with patch.object(core,'call_task_once',return_value='run') as start:
            queue.dispatch()
            self.assertEqual(start.call_args.args[0],'critical')
            with admission.store() as db:
                db.execute('UPDATE work_requests SET due_at=? WHERE id=?',(str(self.now-dt.timedelta(seconds=61)), low))
            queue.enqueue('critical','manual',{},'admin')
            queue.dispatch()
            self.assertEqual(start.call_args.args[0],'low')
        self.task('critical',queue_priority=0)
        self.assertTrue(all(r['queue_priority']==0 for r in queue.queue_status(pid='critical')['items']))

    def test_long_cap_leaves_short_jobs_and_existing_reservations_alone(self):
        self.configure(max_active=4,max_long_active=2)
        self.task('heavy',long_task=True,queue_priority=1)
        state=running_state.RunningState()
        first=state.claim('active',2,long_task=True)
        second=state.claim('active',2,long_task=True)
        self.configure(max_long_active=1)
        self.assertIsNone(state.claim('heavy',long_task=True))
        self.assertEqual(state.long_count(),2)
        queue.enqueue('heavy','manual',{},'admin')
        queue.enqueue('fast','manual',{},'admin')
        with patch.object(running_state,'runnings',state),patch.object(core,'call_task_once',return_value='run') as start:
            queue.dispatch()
            self.assertEqual([c.args[0] for c in start.call_args_list],['fast'])
            waiting=queue.queue_status(status='pending')
            self.assertIn('长任务',waiting['items'][0]['message'])
            self.assertEqual(waiting['long_active'],2)
            state.remove(first)
            state.remove(second)
            queue.dispatch()
            self.assertEqual(start.call_args.args[0],'heavy')
        self.assertEqual(state.long_count(),0)

    def test_merge_out_of_order_and_concurrent_when_already_full(self):
        self.configure(max_pending=1,max_pending_per_task=1)
        self.task(merge_pending=True)
        # Keep all firings within one business date, independent of local test time.
        now=self.now.replace(hour=12)
        with patch.object(queue,'business_now',return_value=now):
            with ThreadPoolExecutor(max_workers=4) as pool:
                keys=list(pool.map(lambda age:queue.enqueue_scheduled(self.job,now-dt.timedelta(seconds=age)),
                                   [5,1,3,1,4,9,2]))
        rows=queue.snapshot()
        self.assertEqual(len(rows),6)
        self.assertEqual([r['id'] for r in rows if r['status']=='pending'],[keys[1]])
        self.assertEqual(queue.queue_status(status='merged')['total'],5)
        with patch.object(core,'call_task_once',return_value='run') as start,patch.object(queue,'business_now',return_value=now):
            queue.dispatch()
            queue.dispatch()
            start.assert_called_once()
            self.assertEqual(start.call_args.kwargs['context']['request_id'],keys[1])

    def test_merge_never_replaces_other_versions_manual_or_uncertain_requests(self):
        self.task(merge_pending=True)
        queue.enqueue('sync','manual',{},'admin')
        original=queue.enqueue_scheduled(self.job,self.now-dt.timedelta(seconds=8))
        with admission.store() as db:
            db.execute("UPDATE work_requests SET status='unknown' WHERE id=?",(original,))
        queue.enqueue_scheduled(self.job,self.now-dt.timedelta(seconds=7))
        self.job.kwargs['limits']['_schedule_revision']=2
        queue.enqueue_scheduled(self.job,self.now-dt.timedelta(seconds=6))
        self.task(merge_pending=True,parameters={'country':'CN'})
        queue.enqueue_scheduled(self.job,self.now-dt.timedelta(seconds=5))
        self.task(merge_pending=False)
        queue.enqueue_scheduled(self.job,self.now)
        self.assertCountEqual([r['status'] for r in queue.snapshot()],['pending']*5+['unknown'])

    def test_merge_rolls_back_with_failed_insert_then_recovers_once(self):
        from app.bootstrap.auxiliary_store import Store
        self.configure(max_pending=1)
        self.task(merge_pending=True)
        now = self.now.replace(hour=12)
        execute = Store.execute
        def fail_insert(store, sql, params=()):
            if sql.startswith('INSERT INTO work_requests'):
                raise OSError('lost database')
            return execute(store,sql,params)
        with patch.object(queue,'business_now',return_value=now):
            old = queue.enqueue_scheduled(self.job,now-dt.timedelta(seconds=3))
            with patch.object(Store,'execute',fail_insert), self.assertLogs(schedule_spool._log):
                new = queue.enqueue_scheduled(self.job,now)
            self.assertEqual([(r['id'],r['status']) for r in queue.snapshot()],[(old,'pending')])
            schedule_spool.recover(queue._persist_scheduled)
            schedule_spool.recover(queue._persist_scheduled)
            self.assertEqual({r['id']:r['status'] for r in queue.snapshot()},{old:'merged',new:'pending'})

    def test_disable_merge_before_dispatch_preserves_both_staggered_firings(self):
        self.task(merge_pending=True)
        now = self.now.replace(hour=12)
        with patch.object(queue,'business_now',return_value=now):
            for i in (1,2):
                queue.enqueue_scheduled(self.job,now+dt.timedelta(seconds=i))
        self.task(merge_pending=False)
        with (patch.object(queue,'business_now',return_value=now+dt.timedelta(seconds=5)),
              patch.object(core,'call_task_once',return_value='run') as start):
            queue.dispatch()
            self.assertEqual(start.call_count,2)

    def test_staggered_merge_waits_until_due(self):
        self.task(merge_pending=True,stagger_seconds=300)
        now=self.now.replace(hour=12)
        with patch.object(queue,'business_now',return_value=now):
            for i in (0,1):
                queue.enqueue_scheduled(self.job,now+dt.timedelta(seconds=i))
        self.assertEqual(queue.queue_status()['counts']['pending'],2)
        with (patch.object(queue,'business_now',return_value=now+dt.timedelta(seconds=305)),
              patch.object(core,'call_task_once',return_value='run') as start):
            queue.dispatch()
            start.assert_called_once()
        self.assertCountEqual([r['status'] for r in queue.snapshot()],['accepted','merged'])

    def test_disk_gate_hysteresis_and_independent_cpu_gate(self):
        for name in ('_disk_free_mb','_disk_blocked','_disk_limit','_disk_good','_disk_at','_sample_at','_blocked','_error'):
            self.enterContext(patch.object(control,name,getattr(control,name)))
        self.configure(disk_min_mb=500)
        queue.enqueue('fast','manual',{},'admin')
        with patch.object(control.shutil,'disk_usage',return_value=SimpleNamespace(free=400*1024**2)):
            control.sample_disk(500)
        self.assertIn('数据盘',control.reason())
        self.assertFalse(control.reserve_launch())
        with patch.object(core,'call_task_once') as start:
            queue.dispatch()
            start.assert_not_called()
        self.assertEqual(queue.snapshot()[0]['status'],'pending')
        with patch.object(control.shutil,'disk_usage',return_value=SimpleNamespace(free=501*1024**2)):
            control.sample_disk(500)
            control.sample_disk(500)
            self.assertFalse(control.reserve_launch())
            control.sample_disk(500)
        self.assertEqual(control.reason(),'')
        with patch.object(control,'_disk_at',0):
            self.assertFalse(control.reserve_launch())
        self.configure(load_protection=True)
        control._blocked, control._sample_at, control._error=True,control.time.monotonic(),''
        self.assertFalse(control.reserve_launch())
        self.configure(load_protection=False,disk_min_mb=0)
        with patch.object(control.shutil,'disk_usage',side_effect=OSError()):
            control.sample_disk(0)
        self.assertTrue(control.reserve_launch())

    def test_sustained_alert_and_recovery_survive_monitor_restart_without_duplicate_delivery(self):
        settings=self.configure(max_pending=2,backlog_percent=50)
        key=queue.enqueue('slow','manual',{},'admin')
        monitor=queue_monitor.Monitor()
        def alerts():
            with GaussDB() as db:
                return db.execute_query_sql('SELECT kind,incident,status FROM wfs_notifications ORDER BY created_at,kind')
        with (patch.dict(os.environ,{'WFS_QUEUE_ALERT_EMAIL_RECEIVER':'测试组','WFS_QUEUE_ALERT_SMS_RECEIVER':''}),
              patch.object(queue_monitor,'get_runtime_env',return_value='production')):
            for _ in range(2):
                monitor.sample(settings)
            self.assertFalse(alerts())
            monitor.sample(settings)
            self.assertTrue(monitor.snapshot()['incident'])
            monitor=queue_monitor.Monitor()
            for _ in range(4):
                monitor.sample(settings)
            self.assertEqual(len(alerts()),1)
            queue.cancel(key)
            for _ in range(4):
                monitor.sample(settings)
            opened,closed=alerts()
            self.assertEqual(opened,('backlog',closed[1],'pending'))
            self.assertEqual(closed[0],'backlog_recovery')
            self.assertFalse(monitor.snapshot()['incident'])

    def test_growth_peak_stale_samples_and_wait_threshold(self):
        settings=self.configure(backlog_percent=0,backlog_wait_seconds=20)
        monitor=queue_monitor.Monitor()
        with patch.object(queue_monitor,'time') as clock:
            for second in range(0,301,10):
                clock.monotonic.return_value=second
                if second==290:
                    key=queue.enqueue('slow','manual',{},'admin')
                    with admission.store() as db:
                        db.execute('UPDATE work_requests SET created_at=? WHERE id=?',
                                   (str(self.now-dt.timedelta(seconds=60)),key))
                monitor.sample(settings)
            self.assertEqual(monitor.snapshot()['growth_5m'],1)
            self.assertEqual(monitor.snapshot()['peak'],1)
            self.assertIn('最长等待',queue.queue_status()['backlog']['warning'])
            clock.monotonic.return_value=340
            self.assertFalse(monitor.snapshot()['live'])
