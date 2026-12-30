"""Burst admission, durable recovery, bounded waiting, and real launch spacing."""
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import test_local_integration
from app.bootstrap import admission,execution_requests as queue,operational_policy as policy,dispatch_control as control,core
from app.bootstrap.running_state import RunningState
from app.bootstrap.timebase import business_now

class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.env=patch.dict(os.environ,{'WFS_DATA_DIR':str(self.root)})
        self.env.start()
        self.reset=patch.object(control,'_next_start',0);self.reset.start()
    def tearDown(self):
        self.reset.stop();self.env.stop();self.temp.cleanup()
    def configure(self,**values):
        return policy.save('dispatch','',{**policy.load('dispatch'),**values},'admin')
    def job(self,pid='task',grace=600):
        return SimpleNamespace(id=pid,func=core.execute_py,args=[str(self.root/'main.py'),pid,pid,'',0,'group','folder','',1],
                               kwargs={'limits':{'_schedule_revision':3}},misfire_grace_time=grace)
    def saturated(self, names, version=None):
        from app.bootstrap import running_state, task_loader, task_packages
        if version:
            self.enterContext(patch.dict(os.environ, {'WFS_TASK_RELEASE_DIR': str(self.root / 'packages')}))
        state = RunningState()
        self.enterContext(patch.object(running_state, 'runnings', state))
        self.enterContext(patch.object(core, 'runnings', state))
        self.configure(max_active=3)
        policy.save('groups', '', {**policy.load('groups'), 'quotas': {'group': 1}}, 'admin')
        hold = state.claim('keeper', 1, 'group')
        self.assertIsNotNone(hold)
        specs = {pid: dict(pid=pid, group_name='group', schedule_enabled=True,
                           config_record={'version': 3}) for pid in names}
        self.enterContext(patch.object(task_loader, 'get_task_spec', side_effect=lambda pid: dict(specs[pid])))
        planned = business_now() - dt.timedelta(seconds=2)
        keys = {}
        for i, pid in enumerate(names):
            job = self.job(pid)
            if version and i:
                entry = task_packages.release_dir(pid, version) / 'code' / 'main.py'
                entry.parent.mkdir(parents=True)
                entry.touch()
                job.args[0] = str(entry)
            if pid == 'free':
                job.args[5] = 'other'
            keys[pid] = queue.enqueue_scheduled(job, planned + dt.timedelta(milliseconds=i))
        return state, hold, specs, keys

    def test_saturated_group_defers_in_order_without_receipts_and_resumes_normally(self):
        names = ['first', 'second', 'third', 'fourth', 'free']
        state, hold, _, keys = self.saturated(names)
        expiry = {r['id']: r['expires_at'] for r in queue.snapshot()}
        real = core.call_task_once
        attempts = []

        def start(pid, **kwargs):
            attempts.append(pid)
            if pid == 'free':
                return 'other-run'
            return real(pid, **kwargs)

        with patch.object(core, 'call_task_once', side_effect=start):
            queue.dispatch(sweep=False)
        self.assertEqual(attempts, ['first', 'free'])
        rows = {row['pid']: row for row in queue.snapshot()}
        self.assertEqual(rows['free']['status'], 'accepted')
        waits = [rows[pid] for pid in names[:-1]]
        self.assertEqual([r['due_at'] for r in waits], sorted({r['due_at'] for r in waits}))
        for row in waits:
            self.assertEqual(row['status'], 'pending')
            self.assertEqual(row['expires_at'], expiry[row['id']])
            self.assertIn('分组 group 的并发名额已满，等待名额', row['message'])
        with admission.store() as db:
            self.assertEqual(db.execute('SELECT key FROM receipts').fetchall(), [(keys['free'],)])
        state.remove(hold)
        future = business_now() + dt.timedelta(seconds=2)
        with (patch.object(queue, 'business_now', return_value=future),
              patch.object(core, 'call_task_once', side_effect=lambda pid, **kwargs: 'run-' + pid) as resumed):
            queue.dispatch(sweep=False)
            queue.dispatch(sweep=False)
        self.assertEqual([call.args[0] for call in resumed.call_args_list], names[:-1])
        self.assertEqual({r['status'] for r in queue.snapshot()}, {'accepted'})

    def test_group_wait_does_not_hide_disabled_changed_live_or_retired_receipts(self):
        from app.bootstrap import receipt_retention
        _, _, specs, keys = self.saturated(['first', 'paused', 'changed', 'again', 'old', 'normal'])
        specs['paused']['schedule_enabled'] = False
        specs['changed']['config_record']['version'] = 4
        with admission.store() as db:
            db.execute('BEGIN')
            db.execute('INSERT INTO receipts VALUES(?,?,?,?,?,?,?)',
                       ('scheduler', keys['again'], 'again', 'accepted', 'prior', None, str(business_now())))
            digest = receipt_retention._digest('scheduler', keys['old'])
            receipt_retention._merge(db, digest.hex()[:2], {digest})
        with patch.object(core, 'create_run') as start:
            queue.dispatch(sweep=False)
            start.assert_not_called()
        rows = {r['pid']: r for r in queue.snapshot()}
        self.assertEqual([rows[pid]['status'] for pid in keys],
                         ['pending', 'cancelled', 'cancelled', 'accepted', 'unknown', 'pending'])
        self.assertEqual(rows['again']['run_id'], 'prior')
        self.assertEqual(rows['old']['message'], receipt_retention.EXPIRED_MESSAGE)

    def test_group_wait_rechecks_capacity_after_pinned_release_validation(self):
        version = 'a' * 32
        state, hold, _, keys = self.saturated(['one', 'two', 'three'], version)
        def release_slot(pairs):
            state.remove(hold)
            return {pair: dict(status='applied', version=version, main_file='main.py', python='python',
                               manifest=[{'path': 'main.py'}])
                    for pair in pairs}
        real = core.call_task_once
        def start(pid, **kwargs):
            return real(pid, **kwargs) if pid == 'one' else 'run-' + pid
        with (patch('app.bootstrap.version_registry.release_records', side_effect=release_slot) as releases,
              patch.object(core, 'call_task_once', side_effect=start)):
            queue.dispatch(sweep=False)
        releases.assert_called_once_with([('two', version), ('three', version)])
        self.assertEqual({r['pid']: r['status'] for r in queue.snapshot()},
                         {'one': 'pending', 'two': 'accepted', 'three': 'accepted'})

    def test_group_wait_validates_pinned_releases_and_does_not_hide_a_bad_version(self):
        version = 'b' * 32
        _, _, _, keys = self.saturated(['first', 'second', 'third', 'bad'], version)
        releases = {(pid, version): dict(version=version, main_file='main.py', python='python',
                                         manifest=[{'path': 'main.py'}],
                                         status='failed' if pid == 'bad' else 'applied')
                    for pid in ('second', 'third', 'bad')}
        with (patch('app.bootstrap.version_registry.release_records', return_value=releases),
              patch('app.bootstrap.version_registry.release', side_effect=lambda pid, ver: releases[pid, ver]),
              patch.object(queue, '_claim', wraps=queue._claim) as claims):
            queue.dispatch(sweep=False)
        self.assertEqual([call.args[2] for call in claims.call_args_list], ['first', 'bad'])
        rows = {r['pid']: r for r in queue.snapshot()}
        self.assertEqual(rows['bad']['status'], 'unknown')
        self.assertIn('尚未检查通过', rows['bad']['message'])
        self.assertEqual([rows[pid]['status'] for pid in list(keys)[:3]], ['pending'] * 3)

    def test_group_wait_leaves_merge_and_failure_checks_on_normal_path(self):
        for pid, option in [('merge', 'merge_pending'), ('guarded', 'failure_pause'), ('long', 'long_task')]:
            policy.save('task', pid, {**policy.load('task', pid), option: True}, 'admin')
        names = ['first', 'guarded', 'long', 'merge', 'last']
        self.saturated(names)
        with patch.object(queue, '_claim', wraps=queue._claim) as claims:
            queue.dispatch(sweep=False)
        self.assertEqual([call.args[2] for call in claims.call_args_list], names)
        self.assertEqual({row['status'] for row in queue.snapshot()}, {'pending'})

    def test_group_wait_rolls_back_on_failure_without_an_ambiguous_claim(self):
        from app.bootstrap.auxiliary_store import Store
        self.saturated(['first', 'second', 'third'])
        execute = Store._run

        def interrupted(store, sql, params=()):
            result = execute(store, sql, params)
            if 'SET due_at=CASE' in sql:
                raise RuntimeError('batch interrupted')
            return result
        with (patch.object(queue, '_dispatch_failed', False), patch.object(Store, '_run', interrupted),
              self.assertRaisesRegex(RuntimeError, 'batch interrupted')):
            queue.dispatch(sweep=False)
        rows = {row['pid']: row for row in queue.snapshot()}
        self.assertEqual({r['status'] for r in rows.values()}, {'pending'})
        self.assertTrue(all(rows[p]['due_at'] < rows[p]['created_at'] for p in ('second', 'third')))
        with admission.store() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM receipts').fetchone()[0], 0)

    def test_retention_prunes_terminal_requests_once_per_minute_and_protects_unknown(self):
        old = str(business_now() - dt.timedelta(days=8))
        def insert(key, status):
            with admission.store() as db:
                db.execute("INSERT INTO work_requests(id,pid,kind,status,payload,created_at,due_at) VALUES(?,?,'manual',?,'{}',?,?)",
                           (key, 'task', status, old, old))
        insert('old-reviewed', 'reviewed')
        insert('old-unknown', 'unknown')
        with patch.object(queue, '_next_queue_prune', 0):
            queue.dispatch()
            insert('next-minute', 'accepted')
            queue.dispatch()
            self.assertEqual({row['id'] for row in queue.snapshot('task')}, {'old-unknown', 'next-minute'})
            queue._next_queue_prune = 0
            queue.dispatch()
            self.assertEqual([row['id'] for row in queue.snapshot('task')], ['old-unknown'])

    def test_simultaneous_firings_are_bounded_durable_and_deduplicated(self):
        self.configure(max_pending=30)
        planned=business_now()
        from app.bootstrap.scheduled_executor import ScheduledExecutor
        executor=ScheduledExecutor(max_workers=1)
        try:
            for n in range(100):executor.submit_job(self.job(str(n)),[planned])
            for n in range(100):executor.submit_job(self.job(str(n)),[planned])
        finally:executor.shutdown()
        snapshot=queue.snapshot();self.assertEqual(len(snapshot),100)
        self.assertEqual(sum(r['status']=='pending' for r in snapshot),30)
        self.assertEqual(sum(r['status']=='rejected' for r in snapshot),70)
        self.assertEqual(queue.queue_status()['counts']['pending'],30)
    def test_per_task_bound_and_manual_bound_are_enforced(self):
        self.configure(max_pending_per_task=2)
        for n in range(3):queue.enqueue_scheduled(self.job(),business_now()+dt.timedelta(seconds=n))
        self.assertEqual(sum(r['status']=='pending' for r in queue.snapshot()),2)
        with self.assertRaises(ValueError):queue.enqueue('task','manual',{},'admin')

    def test_capacity_counts_only_unique_automatic_firings_and_actual_expirations(self):
        from app.bootstrap import runtime_metrics
        collector = runtime_metrics.Collector(self.root / 'capacity')
        now = business_now()
        with patch.object(runtime_metrics, '_current', return_value=collector):
            key = queue.enqueue_scheduled(self.job(), now)
            self.assertEqual(queue.enqueue_scheduled(self.job(), now), key)
            queue.enqueue_scheduled(self.job('late', grace=10), now-dt.timedelta(seconds=20))
            queue.enqueue('manual', 'manual', {}, 'admin')
            with admission.store() as db:
                db.execute("UPDATE work_requests SET expires_at='2000-01-01' WHERE status='pending'")
            legacy = queue.enqueue('old', 'manual', {}, 'admin')
            with admission.store() as db:
                db.execute("UPDATE work_requests SET expires_at='' WHERE id=?", (legacy,))
            admission.set_maintenance(True, 0, 'hold', 'admin')
            queue.dispatch()
            queue.dispatch()
            result = runtime_metrics.capacity_snapshot()
            self.assertEqual(queue.snapshot('old')[0]['status'], 'pending')
        self.assertEqual(result['totals'], dict(planned=2, started=0, expired=2))
        self.assertIsNone(result['delay_p95_ms'])
    def test_stagger_is_stable_opt_in_and_preserves_planned_time(self):
        planned=business_now();job=self.job()
        key=queue.enqueue_scheduled(job,planned);row=queue.snapshot()[0]
        self.assertEqual(row['due_at'],str(planned))
        policy.save('task','task',{**policy.load('task','task'),'stagger_seconds':60},'admin')
        first=planned+dt.timedelta(minutes=1);queue.enqueue_scheduled(job,first)
        second=first+dt.timedelta(minutes=1);queue.enqueue_scheduled(job,second)
        rows=[r for r in queue.snapshot() if r['id']!=key]
        offsets=[(dt.datetime.fromisoformat(r['due_at'])-dt.datetime.fromisoformat(json.loads(r['context'])['scheduled_time'])).total_seconds() for r in rows]
        self.assertEqual(offsets[0],offsets[1]);self.assertTrue(0<=offsets[0]<=60)
        for r in rows:self.assertEqual((dt.datetime.fromisoformat(r['expires_at'])-dt.datetime.fromisoformat(json.loads(r['context'])['scheduled_time'])).total_seconds(),600)
    def test_expiry_runs_during_maintenance_and_never_dispatches(self):
        planned=business_now()-dt.timedelta(seconds=20)
        queue.enqueue_scheduled(self.job(grace=10),planned)
        key=queue.enqueue('pending','manual',{},'admin')
        with admission.store() as db:db.execute("UPDATE work_requests SET expires_at='2000-01-01' WHERE id=?",(key,))
        admission.set_maintenance(True,0,'pause','admin')
        with patch.object(core,'call_task_once') as submit:queue.dispatch();submit.assert_not_called()
        self.assertEqual({r['status'] for r in queue.snapshot()},{'expired'})
        queue.enqueue_scheduled(self.job('during-maintenance'),business_now())
        self.assertEqual(next(r for r in queue.snapshot() if r['pid']=='during-maintenance')['status'],'cancelled')
    def test_recovery_never_replays_ambiguous_dispatch_and_resumes_pending(self):
        one=queue.enqueue('one','manual',{},'admin');queue.enqueue('two','manual',{},'admin')
        with admission.store() as db:db.execute("UPDATE work_requests SET status='dispatching' WHERE id=?",(one,))
        with patch.object(core,'call_task_once',return_value='run-id') as submit:
            queue.dispatch(recover=True);queue.dispatch();self.assertEqual(submit.call_count,1)
            self.assertEqual(submit.call_args.args[0],'two')
        self.assertEqual({r['status'] for r in queue.snapshot()},{'unknown','accepted'})
    def test_blocked_task_does_not_starve_another_task_or_reset_deadline(self):
        queue.enqueue('blocked','manual',{},'admin');queue.enqueue('other','manual',{},'admin')
        expiry=next(r['expires_at'] for r in queue.snapshot() if r['pid']=='blocked')
        def submit(pid,**kwargs):
            if pid=='blocked':raise admission.CapacityUnavailable('等待名额')
            return 'run'
        with patch.object(core,'call_task_once',side_effect=submit):queue.dispatch()
        rows={r['pid']:r for r in queue.snapshot()}
        self.assertEqual(rows['blocked']['status'],'pending');self.assertEqual(rows['other']['status'],'accepted')
        self.assertEqual(rows['blocked']['expires_at'],expiry)
    def test_launch_interval_is_atomic_across_competing_workers(self):
        self.configure(start_interval_ms=1000)
        results=[]
        with patch.object(control.time,'monotonic',return_value=100):
            workers=[threading.Thread(target=lambda:results.append(control.reserve_launch())) for _ in range(20)]
            for worker in workers:worker.start()
            for worker in workers:worker.join()
        self.assertEqual(sum(results),1)
        with patch.object(control.time,'monotonic',return_value=100.999):self.assertFalse(control.reserve_launch())
        with patch.object(control.time,'monotonic',return_value=101):self.assertTrue(control.reserve_launch())
    def test_load_protection_uses_sustained_threshold_and_hysteresis(self):
        self.configure(load_protection=True)
        with patch.object(control,'_high_samples',0),patch.object(control,'_low_samples',0),patch.object(control,'_blocked',False):
            with patch.object(control,'_measure',return_value=(95,50)):
                control.sample();control.sample();self.assertFalse(control._blocked)
                control.sample();self.assertTrue(control._blocked);self.assertFalse(control.reserve_launch())
                incident = control.snapshot()['resource_incident']
                self.assertTrue(incident)
            with patch.object(control,'_measure',return_value=(80,50)):
                for _ in range(3):control.sample()
                self.assertTrue(control._blocked)
            with patch.object(control,'_measure',return_value=(30,50)):
                control.sample();control.sample();self.assertTrue(control._blocked)
                control.sample();self.assertFalse(control._blocked);self.assertTrue(control.reserve_launch())
            with patch.object(control,'_measure',return_value=(95,50)):
                for _ in range(3): control.sample()
                self.assertNotEqual(control.snapshot()['resource_incident'], incident)
            with patch.object(control,'_sample_at',0):self.assertFalse(control.reserve_launch())
    def test_lower_concurrency_drains_without_stopping_existing_runs(self):
        state=RunningState();self.configure(max_active=2)
        a=state.claim('a');b=state.claim('b');self.assertIsNotNone(b)
        self.configure(max_active=1);self.assertIsNone(state.claim('c'));self.assertEqual(state.count(),2)
        state.remove(a);self.assertIsNone(state.claim('c'));state.remove(b);self.assertIsNotNone(state.claim('c'))
    def test_expired_launch_and_cancel_never_consume_a_start(self):
        reservation=object()
        with patch.object(control,'reserve_launch') as launch:
            with self.assertRaises(control.LaunchExpired):control.wait_for_launch(reservation,'2000-01-01')
            launch.assert_not_called()

    def test_queue_filters_before_pagination_and_reports_full_waiting_totals(self):
        from app.bootstrap import task_loader
        created=str(business_now()-dt.timedelta(seconds=125))
        with admission.store() as db:
            for n in range(130):
                db.execute("INSERT INTO work_requests(id,pid,kind,status,payload,created_at,due_at) VALUES(?,?,?,?,?,?,?)",
                           (f'q{n:03}',f'task{n:03}','scheduled','pending' if n<60 else 'expired','{}',created,created))
        with patch.object(task_loader,'discover_task_specs',return_value=[{'pid':'task129','task_name':'日报核对'}]):
            value=queue.queue_status('expired','日报',include_names=True)
            self.assertEqual(value['total'],1);self.assertEqual(value['items'][0]['pid'],'task129')
            self.assertEqual(value['items'][0]['task_name'],'日报核对')
            self.assertEqual(value['counts']['pending'],60);self.assertGreaterEqual(value['oldest_wait_seconds'],125)
            pages=[queue.queue_status('pending',page=n,include_names=True) for n in (1,2,3)]
            ids=[row['id'] for page in pages for row in page['items']]
            self.assertEqual(len(ids),60);self.assertEqual(len(set(ids)),60)
            self.assertEqual(queue.queue_status(query="%' OR 1=1 --",include_names=True)['total'],0)
            self.assertEqual(queue.queue_status('pending',page=99,include_names=True)['page'],3)
        with self.assertRaises(ValueError):queue.queue_status('invalid')
        with self.assertRaises(ValueError):queue.queue_status(page=0)

    def test_recent_queue_filter_pins_creation_window_without_narrowing_status_links(self):
        now = dt.datetime(2026, 12, 20, 0, 0, 0, 123456)
        with admission.store() as db:
            for status in ('expired', 'rejected', 'merged'):
                for index, age in enumerate((48, 24, 1, 0, -1)):
                    at = str(now - dt.timedelta(hours=age))
                    db.execute("INSERT INTO work_requests(id,pid,kind,status,payload,created_at,due_at) "
                               "VALUES(?,?,?,?,?,?,?)",
                               (status + str(index), 'task' + str(index), 'scheduled', status, '{}', at, at))
        with patch.object(queue, 'business_now', return_value=now):
            snapshot = queue.queue_status()
        with patch.object(queue, 'business_now', return_value=now + dt.timedelta(hours=2)):
            for status in ('expired', 'rejected', 'merged'):
                self.assertEqual(snapshot['counts'][status], 3)
                window = snapshot['as_of']
                self.assertEqual(window, str(now))
                recent = queue.queue_status(status, window_end=window)
                self.assertEqual([r['pid'] for r in recent['items']], ['task3', 'task2', 'task1'])
                self.assertEqual(queue.queue_status(status, pid='task1', window_end=window)['total'], 1)
                self.assertEqual(queue.queue_status(status)['total'], 5)
        for status, end in [('pending', str(now)), ('', str(now)), ('expired', '2026-12-01'),
                            ('expired', '0001-01-01 00:00:00'), ('merged', now.isoformat() + 'Z')]:
            with self.assertRaises(ValueError):
                queue.queue_status(status, window_end=end)

    def test_queue_display_orders_oldest_unknown_then_earliest_deadline_before_paging(self):
        from app.bootstrap import task_loader
        now = business_now()
        with admission.store() as db:
            for n in range(29):
                created = str(now - dt.timedelta(minutes=n))
                deadline = str(now + dt.timedelta(minutes=n)) if n else ''
                db.execute("INSERT INTO work_requests(id,pid,kind,status,payload,created_at,due_at,expires_at) "
                           "VALUES(?,?,?,?,?,?,?,?)", (f'q{n}', 'job', 'scheduled',
                           'unknown' if n >= 26 else 'pending', '{}', created, created, deadline))
        with patch.object(task_loader, 'discover_task_specs', return_value=[]):
            pages = [queue.queue_status(page=n, include_names=True) for n in (1, 2)]
        ids = [row['id'] for page in pages for row in page['items']]
        self.assertEqual(ids, ['q28', 'q27', 'q26'] + [f'q{n}' for n in range(1, 26)] + ['q0'])

    def test_full_global_capacity_leaves_waiting_rows_untouched(self):
        from app.bootstrap import running_state
        from app.bootstrap.auxiliary_store import Store
        self.configure(max_active=1)
        state=RunningState()
        with patch.object(running_state,'runnings',state):
            state.claim('busy')
            for n in range(12):queue.enqueue('queued_'+str(n),'manual',{},'admin')
            original=queue.snapshot()
            queries=[];execute=Store._run
            def observed(store,sql,params=()):
                queries.append(sql)
                return execute(store,sql,params)
            with patch.object(Store,'_run',observed),patch.object(core,'call_task_once') as submit:
                queue.dispatch();queue.dispatch()
                submit.assert_not_called()
            self.assertFalse(any("status='dispatching'" in sql for sql in queries))
            self.assertFalse(any('SELECT id,pid,kind,payload' in sql for sql in queries))
            self.assertEqual(queue.snapshot(),original)

    def test_dispatch_batch_respects_initial_available_capacity(self):
        from app.bootstrap import running_state
        self.configure(max_active=3)
        state=RunningState()
        with patch.object(running_state,'runnings',state):
            state.claim('busy')
            for n in range(8):queue.enqueue('queued_'+str(n),'manual',{},'admin')
            with patch.object(core,'call_task_once',return_value='run') as submit:
                queue.dispatch()
                self.assertEqual(submit.call_count,2)
            statuses=[row['status'] for row in queue.snapshot()]
            self.assertEqual(statuses.count('accepted'),2)
            self.assertEqual(statuses.count('pending'),6)

    def test_final_launch_gate_ignores_stale_maintenance_snapshot(self):
        self.assertFalse(admission.maintenance()['enabled'])
        # Simulate an external write that did not emit our invalidation token.
        with admission.store() as db:
            db.replace('settings',('key','payload'),('maintenance',json.dumps({'enabled':True,'revision':1})))
        self.assertFalse(admission.maintenance()['enabled'])
        with patch.object(control,'reserve_launch') as reserve:
            with self.assertRaises(admission.MaintenanceClosed):
                control.wait_for_launch(object(),launch=lambda:self.fail('started during maintenance'))
            reserve.assert_not_called()

    def test_policy_rejects_invalid_limits_and_stale_updates(self):
        for field,value in [('max_active',21),('max_pending',0),('max_wait_seconds',0),('start_interval_ms',0),('load_protection',1)]:
            with self.assertRaises(ValueError):self.configure(**{field:value})
        old=policy.load('dispatch');self.configure(max_active=3)
        with self.assertRaises(RuntimeError):policy.save('dispatch','',old,'admin')

class QueueIntegrationTests(unittest.TestCase):
    def setUp(self):
        import test_operational_workflows as fixture
        self.fixture=fixture.OperationalTests();self.fixture.setUp()
        self.reset=patch.object(control,'_next_start',0);self.reset.start()
    def tearDown(self):self.reset.stop();self.fixture.tearDown()
    def test_queue_api_exposes_scheduler_limits_and_missing_start_samples(self):
        from app.bootstrap import runtime_metrics, snapshot_cache
        collector = runtime_metrics.Collector(self.fixture.root / 'capacity')
        control_policy = {**policy.load('dispatch'), 'max_active':7, 'start_interval_ms':800}
        policy.save('dispatch', '', control_policy, 'admin')
        with (patch.object(snapshot_cache, '_entries', {}),
              patch.object(runtime_metrics, '_current', return_value=collector),
              patch.dict(os.environ, {'WFS_MAX_ACTIVE_RUNS':'3'})):
            control.sample()
            url = '/api/admin/operational/dispatch'
            self.assertNotIn('capacity', self.fixture.client.get(url).json['data'])
            capacity = self.fixture.client.get(url+'?capacity=1').json['data']['capacity']
        self.assertTrue(capacity['live'])
        self.assertEqual(capacity['limits'], dict(max_active=3, start_interval_ms=800, starts_per_minute=75))
        self.assertIsNone(capacity['delay_p95_ms'])
    def scheduled(self):
        from app.extensions import scheduler
        from app.bootstrap.schedule_config import save_schedule
        data=self.fixture.ready(self.fixture.new());self.fixture.activate(data)
        save_schedule(data['pid'],{'schedule_type':'every_hour','main_file':'main.py','enabled':True})
        core.aps_start(task_pid=data['pid'])
        return data,scheduler.get_job(data['pid'])
    def test_scheduled_execution_retains_version_time_parameters_and_source(self):
        from app.bootstrap import operations,task_packages,runtime_metrics
        data,job=self.scheduled();pid=data['pid'];planned=business_now()-dt.timedelta(seconds=2)
        collector = runtime_metrics.Collector(self.fixture.root / 'capacity')
        current = patch.object(runtime_metrics, '_current', return_value=collector)
        current.start()
        self.addCleanup(current.stop)
        queue.enqueue_scheduled(job,planned)
        context=json.loads(queue.snapshot(pid)[0]['context']);self.assertEqual(context['version'],data['version'])
        from test_task_packages import archive
        replacement=self.fixture.ready(task_packages.stage(archive({'main.py':'print("NEW_RELEASE")'}),{'pid':pid},'admin'))
        self.fixture.activate(replacement)
        queue.dispatch();self.fixture.run_pending(pid)
        row=queue.snapshot(pid)[0];record=operations.read_run(row['run_id'])
        self.assertEqual(record['status'],'success',record['reason']);self.assertEqual(record['source'],'scheduled')
        self.assertEqual(record['scheduled_time'],str(planned));self.assertEqual(record['code_version']['task_release'],data['version'])
        self.assertGreaterEqual(record['start_delay_seconds'],2)
        metrics = collector.collect(capacity_only=True)
        self.assertEqual(metrics['totals'], dict(planned=1, started=1, expired=0))
        self.assertEqual(metrics['delay_samples'], 1)
        self.assertAlmostEqual(metrics['delay_p95_ms'], record['start_delay_seconds']*1000, places=1)
    def test_real_burst_executes_all_without_exceeding_capacity_or_start_rate(self):
        from concurrent.futures import ThreadPoolExecutor
        from app.extensions import scheduler
        from app.bootstrap import operations, task_loader
        from app.bootstrap.running_state import runnings
        from app.bootstrap.scheduled_executor import ScheduledExecutor
        policy.save('dispatch','',{**policy.load('dispatch'),'max_active':3,'start_interval_ms':150},'admin')
        script=self.fixture.root/'burst.py';script.write_text('import time\ntime.sleep(0.25)\nprint("BURST_OK")')
        specs=[dict(pid='burst_'+str(n),main_file_path=str(script),task_name='Burst',dir_name='',
                    group_name='burst',folder_name='test',timeout_seconds=10,python_executable='',max_instances=1,
                    schedule_enabled=True,config_record={'version':1},schedule_form={}) for n in range(12)]
        executor=ScheduledExecutor(max_workers=1);futures=[];planned=business_now()
        for spec in specs:
            job=SimpleNamespace(func=core.execute_py,args=[str(script),spec['pid'],'Burst','',10,'burst','test','',1],
                                kwargs={'limits':{'_schedule_revision':1}},misfire_grace_time=60)
            executor.submit_job(job,[planned])
        executor.shutdown()
        task_loader.invalidate_task_cache()
        self.addCleanup(task_loader.invalidate_task_cache)
        try:
            with patch.object(task_loader,'_discover_task_specs',return_value=specs),ThreadPoolExecutor(max_workers=3) as pool:
                # This is a correctness check, not a throughput SLA. Native PostgreSQL
                # connections on Windows may need more than 20 seconds for the burst.
                deadline=time.monotonic()+60
                while time.monotonic()<deadline:
                    queue.dispatch()
                    self.assertLessEqual(runnings.count(),3)
                    for job in scheduler.get_jobs():
                        if job.id.startswith('manual_burst_'):
                            scheduler.remove_job(job.id)
                            futures.append(pool.submit(core.execute_manual,*job.args,**job.kwargs))
                    if len(futures)==12 and all(f.done() for f in futures):break
                    time.sleep(.05)
                self.assertEqual(len(futures),12)
                for future in futures:self.assertEqual(future.result(timeout=5),0)
            records=[operations.read_run(row['run_id']) for row in queue.snapshot()]
            self.assertEqual(len(records),12)
            self.assertTrue(all(row['status']=='success' for row in records))
            times=sorted(dt.datetime.fromisoformat(row['start_time']) for row in records)
            self.assertTrue(all((b-a).total_seconds()>=.13 for a,b in zip(times,times[1:])),times)
            self.assertEqual(runnings.count(),0)
        finally:
            for job in scheduler.get_jobs():
                if job.id.startswith('manual_burst_'):scheduler.remove_job(job.id)

    def test_disabling_schedule_cancels_pending_plan_without_execution(self):
        from app.bootstrap.schedule_config import set_schedule_enabled
        data,job=self.scheduled();queue.enqueue_scheduled(job,business_now())
        set_schedule_enabled(data['pid'],False)
        queue.dispatch();row=queue.snapshot(data['pid'])[0]
        self.assertEqual(row['status'],'cancelled');self.assertFalse(row['run_id'])
        with admission.store() as db:self.assertFalse(db.execute('SELECT 1 FROM receipts').fetchone())

if __name__=='__main__':unittest.main()
