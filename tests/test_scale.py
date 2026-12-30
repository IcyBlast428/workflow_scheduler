"""Recovery, complete statistics, notification ambiguity and stable task identity."""
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch
from types import SimpleNamespace
import test_local_integration as shared
from app import create_app
from app.bootstrap import operations as ops, journal, run_summary, notifications
from app.bootstrap.database import GaussDB
from app.bootstrap.execution_state import state_status, SKIPPED, MISSED
from app.bootstrap.history import RUN_COLUMNS
from app.bootstrap.task_loader import load_task_spec
from app.api.task import views



class ScaleTests(unittest.TestCase):
    def setUp(self):
        self.pid='scale-'+uuid.uuid4().hex

    def tearDown(self):
        with GaussDB() as db:
            for table in ('wfs_run_history','wfs_run_summary','wfs_run_totals','wfs_notifications','wfs_alert_incidents','wfs_job_stats'):
                db.execute_sql(f'DELETE FROM {table} WHERE pid=?',params=(self.pid,))

    def test_journal_lookup_does_not_scan_history_and_locks_are_bounded(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(ops,'_directory',Path(directory)):
            run=ops.create_run(self.pid)
            self.assertFalse(ops.run_path(run).exists())
            with patch.object(Path,'glob',side_effect=AssertionError('full scan')):
                self.assertEqual(ops.list_runs(self.pid)[0]['run_id'],run)
                self.assertEqual(ops.read_run(run)['pid'],self.pid)
            self.assertEqual(len(ops._locks),256)


    def test_recovery_and_hourly_summary_exactly_once(self):
        identifier=ops.create_run(self.pid)
        record=ops.update_run(identifier,status='timed_out',state=-9,end_time=ops.now())
        ops.save_history(record);ops.save_history(ops.read_run(identifier))
        with GaussDB() as db:
            rows=db.execute_query_sql('SELECT status,executions FROM wfs_run_summary WHERE pid=?',params=(self.pid,))
            self.assertEqual(rows,[('timed_out',1)])
            self.assertEqual(db.execute_query_sql('SELECT failures FROM wfs_run_totals WHERE pid=?',params=(self.pid,))[0][0],1)

    def test_dashboard_failure_rank_counts_more_than_1000_records_before_and_after_backfill(self):
        stamp=dt.datetime.now().replace(minute=0,second=0,microsecond=0)
        with GaussDB() as db:
            db.begin_transaction()
            for i in range(1205):
                db.execute_sql(f'INSERT INTO wfs_run_history({RUN_COLUMNS}) VALUES(?,?,?,?,?,?,?,?,?,?)',params=(uuid.uuid4().hex,self.pid,self.pid,'','test','task',1,'',stamp,stamp))
            db.set_commit()
        def recent_statistics(source):
            with patch.object(GaussDB, 'execute_query_sql', autospec=True,
                              side_effect=GaussDB.execute_query_sql) as query:
                result = views._recent_run_stats()
            self.assertEqual(next(item['count'] for item in result['failure_rank'] if item['id'] == self.pid), 1205)
            self.assertEqual(len(result['recent_runs']), 8)
            self.assertTrue(all(item['id'] == self.pid for item in result['recent_runs']))
            grouped_reads = [call.args[1] for call in query.call_args_list if 'GROUP BY' in call.args[1]]
            self.assertEqual(len(grouped_reads), 1, 'Only the displayed failure ranking needs an aggregate read')
            self.assertIn(source, grouped_reads[0])
        recent_statistics('wfs_run_history')
        run_summary.backfill(5000);run_summary.backfill(5000)
        recent_statistics('wfs_run_summary')
        with GaussDB() as db:
            self.assertEqual(db.execute_query_sql('SELECT failures FROM wfs_run_totals WHERE pid=?',params=(self.pid,))[0][0],1205)

    def test_status_vocabulary_and_skip_history(self):
        self.assertEqual([state_status(value) for value in (0,-9,-15,-1,SKIPPED,MISSED,None)],['success','timed_out','cancelled','interrupted','skipped','missed','unknown'])
        run=ops.create_run(self.pid)
        ops.save_history(ops.update_run(run,status='skipped',state=SKIPPED,end_time=ops.now()))
        self.assertTrue(ops.read_run(run)['history_saved'])
        with GaussDB() as db:
            self.assertFalse(db.execute_query_sql('SELECT failures FROM wfs_run_totals WHERE pid=?',params=(self.pid,)))

    def test_slow_gateway_releases_the_only_database_connection_before_sending(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from app.bootstrap import platform_config, platform_pool
        limits = dict(platform_config.active(), web_pool_size=1, scheduler_pool_size=1,
                      web_max_overflow=0, scheduler_max_overflow=0, pool_timeout=0.5)
        platform_pool.dispose()
        self.addCleanup(platform_pool.dispose)
        self.enterContext(patch.object(platform_config, 'active', return_value=limits))
        self._notice()
        sending, finish = threading.Event(), threading.Event()

        def slow(*args):
            sending.set()
            return finish.wait(timeout=10)

        with patch.object(notifications, '_resolve', return_value=['test@example.invalid']), \
                patch.object(notifications, '_send', side_effect=slow) as send, ThreadPoolExecutor(1) as workers:
            batch = workers.submit(notifications.process_batch)
            try:
                self.assertTrue(sending.wait(timeout=5))
                # Simulate an unrelated reader while the external transport is blocked.
                with GaussDB() as db:
                    self.assertEqual(db.execute_query_sql('SELECT status,attempts FROM wfs_notifications WHERE id=?',
                                                          params=(self.pid,))[0][0], 'sending')
                self.assertFalse(notifications._claim(self.pid, 0))
            finally:
                finish.set()
            batch.result(timeout=5)
            send.assert_called_once()
        self.assertEqual(self._notice_state(), ('sent', 1))
        self.assertTrue(all(pool['limit'] == 1 and not pool['timeouts'] for pool in platform_pool._payload()['pools']))

    def _notice(self):
        with GaussDB() as db:
            db.execute_sql("INSERT INTO wfs_notifications(id,pid,channel,status,attempts,created_at,due_at,payload,message,kind,incident) "
                           "VALUES(?,?,'email','pending',0,?,?,?,'','failure','test')",
                           params=(self.pid, self.pid, ops.now(), ops.now(), json.dumps({'receiver':'test'})))

    def _notice_state(self):
        with GaussDB() as db:
            return tuple(db.execute_query_sql('SELECT status,attempts FROM wfs_notifications WHERE id=?', params=(self.pid,))[0])

    def test_recipient_retry_and_lost_gateway_receipt_have_different_recovery(self):
        self._notice()
        with patch.object(notifications, '_resolve', side_effect=ValueError('no recipient')), \
                patch.object(notifications, '_send') as send:
            notifications.process_batch()
            send.assert_not_called()
        self.assertEqual(self._notice_state(), ('pending', 1))
        with GaussDB() as db:
            db.execute_sql('UPDATE wfs_notifications SET due_at=? WHERE id=?', params=(ops.now(), self.pid))
        with patch.object(notifications, '_resolve', return_value=['test@example.invalid']), \
                patch.object(notifications, '_send', return_value=True) as send:
            with patch.object(notifications, '_record_result', side_effect=OSError('lost receipt')):
                with self.assertRaises(OSError):
                    notifications.process_batch()
            self.assertEqual(self._notice_state(), ('sending', 2))
            notifications.process_batch(recover=True)
            notifications._record_result(self.pid, 2, 'sent', 'late')
            self.assertEqual(self._notice_state(), ('unknown', 2))
            send.assert_called_once()

    def test_alert_cooldown_recovery_and_timeout_never_resends(self):
        with GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_job_stats(pid,task_name,email_receiver) VALUES(?,?,?)',params=(self.pid,self.pid,'test'))
            with patch.object(notifications,'get_runtime_env',return_value='production'):
                for state in (1,1,0):
                    record={'run_id':uuid.uuid4().hex,'pid':self.pid,'task_name':self.pid,'end_time':ops.now(),'state':state}
                    db.begin_transaction();notifications.enqueue_result(db,record,'test');db.set_commit()
            self.assertEqual(db.execute_query_sql('SELECT COUNT(*) FROM wfs_notifications WHERE pid=?',params=(self.pid,))[0][0],2)
        with patch.object(notifications,'_resolve',return_value=['test@example.invalid']),patch.object(notifications,'_send',side_effect=TimeoutError('ambiguous')) as sender:
            notifications.process_batch();notifications.process_batch(recover=True)
            self.assertEqual(sender.call_count,2)
        with GaussDB() as db:
            self.assertEqual({row[0] for row in db.execute_query_sql('SELECT status FROM wfs_notifications WHERE pid=?',params=(self.pid,))},{'unknown'})


    def test_exact_planned_time_is_passed_to_job_runner(self):
        from app.bootstrap.scheduled_executor import run_with_times
        from apscheduler.events import EVENT_JOB_EXECUTED,EVENT_JOB_MISSED
        results=[]
        def execute_py(**kwargs): results.append(kwargs)
        now=dt.datetime.now(dt.timezone.utc)
        job=SimpleNamespace(func=execute_py,args=[],kwargs={},id=self.pid,_jobstore_alias='default',misfire_grace_time=5)
        events=run_with_times(job,[now-dt.timedelta(seconds=20),now],'test')
        self.assertEqual([event.code for event in events],[EVENT_JOB_MISSED,EVENT_JOB_EXECUTED])
        from app.bootstrap.timebase import business_time
        self.assertEqual(results[0]['scheduled_time'],business_time(now).isoformat(' '))

    def test_matrix_delta_reconciles_updates_removals_and_new_dates(self):
        from app.bootstrap import execution_matrix as matrix,snapshot_cache
        day=dt.date.today().isoformat()
        first={'date':day,'records':[{'key':'a','count':1},{'key':'b','count':1}],'active':[],'pending':[]}
        second={**first,'records':[{'key':'b','count':2},{'key':'c','count':1}]}
        with patch.object(matrix,'snapshot',return_value=first),patch.object(snapshot_cache,'cached',side_effect=lambda key,seconds,factory,**kwargs:factory()):
            initial=matrix.cached_snapshot(day)
        with patch.object(matrix,'snapshot',return_value=second),patch.object(snapshot_cache,'cached',side_effect=lambda key,seconds,factory,**kwargs:factory()):
            delta=matrix.cached_snapshot(day,initial['cursor'])
        self.assertTrue(delta['incremental']);self.assertEqual(delta['removed'],['a'])
        self.assertEqual(delta['records'],second['records'])

    def test_batch_preview_version_conflict_and_viewer_denial(self):
        from app.bootstrap.schedule_config import save_schedule
        pid='testJob__test_job1'
        save_schedule(pid,{'schedule_type':'every_hour','main_file':'main.py','enabled':False})
        client=create_app().test_client()
        login=client.post('/api/user/login',json={'username':'admin','password':'test-password'})
        headers={'X-CSRF-Token':login.json['data']['csrf_token']}
        self.assertEqual(client.post('/api/taskinfo/batch',json=['invalid'],headers=headers).status_code,400)
        preview=client.post('/api/taskinfo/batch',json={'ids':[pid],'action':'pause','preview':True},headers=headers)
        self.assertEqual(preview.status_code,200,preview.json)
        version=preview.json['data']['preview'][0]['version']
        save_schedule(pid,{'schedule_type':'every_hour','main_file':'main.py','enabled':False})
        conflict=client.post('/api/taskinfo/batch',json={'ids':[pid],'action':'pause','versions':{pid:version}},headers=headers)
        self.assertEqual(conflict.status_code,409)
        from app.bootstrap.permissions import allowed
        self.assertFalse(allowed('/api/taskinfo/batch','POST','viewer'))
        self.assertFalse(allowed('/api/taskinfo/batch','POST','operator'))

    def test_batch_start_and_pause_apply_to_scheduler_and_report_success(self):
        from app.bootstrap.schedule_config import save_schedule, load_schedule
        from app.bootstrap.global_vars import ignores
        from app.extensions import scheduler
        pid = 'testJob__test_job1'
        save_schedule(pid, {'schedule_type':'every_hour', 'main_file':'main.py', 'enabled':False})
        client = create_app().test_client()
        login = client.post('/api/user/login', json={'username':'admin', 'password':'test-password'})
        headers = {'X-CSRF-Token': login.json['data']['csrf_token']}
        try:
            for action in ('start', 'pause'):
                preview = client.post('/api/taskinfo/batch', json={'ids':[pid], 'action':action, 'preview':True}, headers=headers)
                version = preview.json['data']['preview'][0]['version']
                result = client.post('/api/taskinfo/batch', json={'ids':[pid], 'action':action, 'versions':{pid:version}}, headers=headers)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json['data']['results'], [{'pid':pid, 'ok':True}])
                self.assertEqual(bool(scheduler.get_job(pid)), action == 'start')
                saved = load_schedule(pid)
                self.assertEqual(saved['form']['enabled'], action == 'start')
                self.assertEqual(saved['application']['status'], 'applied')
        finally:
            if scheduler.get_job(pid):
                scheduler.remove_job(pid)
            ignores.remove(pid)
