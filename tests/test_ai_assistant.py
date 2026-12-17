import json
import time
import unittest
from unittest.mock import patch

from app.bootstrap import ai_assistant as bot, ai_provider, ai_precompute, ai_run_context as runs
from app.bootstrap.ai_jobs import Analyses

ADMIN = dict(username='admin', role='admin')
PROFILE = dict(id='model', model='Inkling-2', revision=1, disable_thinking=False, precompute=True)
SPEC = dict(pid='orders', task_name='订单汇总', main_file='main.py', managed=True, task_release='a'*32)
OTHER = dict(SPEC, pid='stock', task_name='仓库库存')
PATH = '/api/ai/assistant'


class AssistantTests(unittest.TestCase):
    def setUp(self):
        from app import create_app
        self.app = create_app()
        self.app.testing = True
        self.client = self.app.test_client()
        auth = self.client.post('/api/user/login',json={'username':'admin','password':'test-password'})
        self.headers = {'X-CSRF-Token':auth.json['data']['csrf_token']}
        self.specs = [SPEC.copy(), OTHER.copy()]
        self.enterContext(patch.object(bot.task_loader,'discover_task_specs',return_value=self.specs))
        self.enterContext(patch.object(bot.task_loader,'get_task_spec',side_effect=lambda pid:next(
            (s for s in self.specs if s['pid']==pid),None)))
        self.enterContext(patch('app.bootstrap.ai_task_source.description_sources',return_value=[
            dict(label='任务',text='订单计算\npassword=secret-value'), dict(label='函数',text='order_total')]))
        self.enterContext(patch.object(ai_provider,'host_busy',return_value=False))
        self.active = self.enterContext(patch.object(ai_provider,'active_profile',return_value=PROFILE))
        self.jobs = Analyses()
        self.enterContext(patch('app.api.ai.analyses',self.jobs))
        self.enterContext(patch('app.bootstrap.ai_jobs.analyses',self.jobs))
        self.send = self.enterContext(patch.object(ai_provider,'complete_stream',return_value='订单合计结果'))

    def request(self, **body):
        started = self.client.post(PATH, headers=self.headers, json=body)
        self.assertEqual(started.status_code,202,started.json)
        for _ in range(200):
            if self.jobs.idle():
                break
            time.sleep(.01)
        job = self.client.get('/api/ai/job',query_string={'id':started.json['data']['id']}).json['data']
        self.assertEqual(job['status'],'done',job)
        return job

    def test_multiturn_retrieval_persistence_and_isolation(self):
        self.request(action='learn',pid='orders')
        self.assertTrue(self.send.call_args.args[0]['disable_thinking'])
        self.assertNotIn('secret-value',str(self.send.call_args))
        first = self.request(action='ask',question='订单汇总做什么？')
        self.assertEqual([s['pid'] for s in first['sources']],['orders'])
        self.request(action='ask',question='还有呢？',chat_id=first['chat_id'],turn=1)
        self.assertIn('订单汇总做什么',str(self.send.call_args))
        with bot.gauss_store('publishing') as db:
            self.assertNotIn('订单合计结果'.encode(),db.execute('SELECT payload FROM settings WHERE name=?',
                (bot._history_key('admin'),)).fetchone()[0])
        self.active.return_value = None
        page = self.client.get(PATH).json['data']
        self.assertEqual(len(page['chats'][0]['turns']),2)
        self.assertEqual(len([t for t in page['tasks'] if t.get('summary')]),1)
        self.assertFalse(bot.history(dict(ADMIN,username='other'),bot.visible(ADMIN)))
        self.assertFalse(bot.history(ADMIN,{'stock':OTHER}))
        self.assertEqual(self.client.post(PATH,json={'action':'ask','question':'继续'},headers=self.headers).status_code,400)
        self.client.post(PATH,json={'action':'delete','chat_id':first['chat_id']},headers=self.headers)
        self.assertFalse(self.client.get(PATH).json['data']['chats'])

    def test_task_directory_and_followup_with_ambiguous_keyword(self):
        self.specs.append(dict(SPEC, pid='report', task_name='多文件参数报表'))
        directory = self.request(action='ask', question='有哪些任务？')
        self.assertEqual({s['pid'] for s in directory['sources']}, {'orders', 'stock', 'report'})
        self.assertIn('3 个', str(self.send.call_args))
        first = self.request(action='ask', question='仓库库存读取什么格式的数据？')
        followup = self.request(action='ask', question='它的入口文件叫什么？', chat_id=first['chat_id'], turn=1)
        self.assertEqual(followup['question'], '它的入口文件叫什么？')
        self.assertEqual([s['pid'] for s in followup['sources']], ['stock'])
        self.assertIn('main.py', str(self.send.call_args))

    def seed(self, number, status='success', pid='orders', day='2026-12-14'):
        at = f'{day} 12:00:{number:02d}'
        record = dict(run_id=f'{number:032x}', pid=pid, status=status, start_time=at,
                      end_time=at+'.500', parameters={'internal':'private-argument'})
        with runs.GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_executions(run_id,pid,status,created_at,payload) VALUES(?,?,?,?,?)',
                           params=(record['run_id'], pid, status, at, json.dumps(record)))
        return record

    def test_latest_failure_log_after_recovery_and_pinned_followup(self):
        failed = self.seed(1, 'failed')
        recovered = self.seed(2)
        self.seed(3, 'failed', 'stock')
        self.seed(4, 'running')
        text = 'password=private-pw\nKeyError: amount\n'
        page = dict(record=failed, start_offset=0, log_unavailable=False, content=text, log_size=len(text))
        with patch.object(runs.operations, 'read_log', return_value=page) as reader:
            job = self.request(action='ask', question='订单汇总最近一次失败是为什么？', run_id='3'*32)
            reader.assert_called_once_with(failed['run_id'], 'tail')
            snap = job['runs'][0]
            self.assertEqual(snap['focus'], failed['run_id'])
            self.assertEqual(snap['items'][0]['id'], recovered['run_id'])
            self.assertIn('50.0%', snap['summary'])
            self.assertIn('0.500', snap['summary'])
            prompt = str(self.send.call_args)
            self.assertIn('KeyError: amount', prompt)
            self.assertIn('此后有成功执行', prompt)
            self.assertNotIn('private-', prompt)
            self.assertNotIn('KeyError', str(job))
            self.seed(5, 'failed')
            again = self.request(action='ask', question='这次具体怎么修复？', chat_id=job['chat_id'], turn=1)
            self.assertEqual(again['runs'][0]['focus'], failed['run_id'])
            self.assertEqual(reader.call_count, 2)
            reader.assert_called_with(failed['run_id'], 'tail')
            page['record'] = dict(failed, pid='stock')
            self.request(action='ask', question='订单汇总最近失败原因？')
            self.assertNotIn('KeyError', str(self.send.call_args))
        turn = self.client.get(PATH).json['data']['chats'][0]['turns'][0]
        self.assertIn('runs',turn)
        self.assertNotIn('private-', str(turn))

    def test_date_limits_no_logs_and_success_log(self):
        self.seed(1, 'timed_out', day='2026-12-13')
        ok = self.seed(2)
        with patch.object(runs.operations, 'read_log') as reader:
            job = self.request(action='ask', pids=['orders'], question='2026-12-14 为什么失败？')
            self.assertFalse(job['runs'][0]['focus'])
            self.assertIn('没有匹配', str(self.send.call_args))
            empty = self.request(action='ask', pids=['orders'], question='2026-12-12 跑了几次？')
            self.assertEqual(empty['runs'][0]['items'], [])
            self.request(action='ask', pids=['orders'], question='最近 1 次执行的平均耗时？')
            reader.assert_not_called()
            reader.return_value = dict(content='password=private-pw\nexport finished', start_offset=0, record=ok)
            self.request(action='ask', pids=['orders'], question='最近执行的日志是什么？')
            self.assertIn('export finished', str(self.send.call_args))
            self.assertNotIn('private-pw', str(self.send.call_args))
            reader.side_effect = OSError()
            self.request(action='ask', pids=['orders'], question='2026-12-13 超时原因？')
            self.assertIn('不可用', str(self.send.call_args))
        for query in ('最近 101 次', '2026-02-30', '近 91 天'):
            with self.assertRaises(bot.Error):
                runs.plan(query, [])

    def test_history_only_extends_default_window_when_looking_for_failure(self):
        failed = self.seed(1, 'failed')
        for n in range(2, 14):
            self.seed(n)
        snap = runs._history('orders', runs.plan('最近为什么失败？', []))
        self.assertTrue(snap['outside'])
        self.assertIn('100.0%', snap['summary'])
        self.assertEqual(snap['focus'], failed['run_id'])
        limited = runs._history('orders', runs.plan('最近10次为什么失败？', []))
        self.assertFalse(limited['focus'])
        self.assertEqual(len(limited['items']), 5)
        self.assertFalse(runs.plan('最近失败几次？', [])['log'])
        # Lower just the payload sample limit to exercise the high-frequency path.
        period = runs.plan('2026-12-14 为什么失败？', [])
        period['limit'] = 5
        snapshot = runs._history('orders', period)
        self.assertEqual(snapshot['focus'], failed['run_id'])
        self.assertFalse(snapshot['outside'])
        self.assertIn('已结束 13 次', snapshot['summary'])
        self.assertIn('最近 5 次中平均耗时', snapshot['summary'])

    def test_recheck_release_and_grants(self):
        self.request(action='learn',pid='orders')
        result = self.request(action='ask',pids=['orders','stock'],question='它们有什么关系？')
        self.assertEqual(len(result['sources']),2)
        self.specs[0]['task_release']='b'*32
        self.assertFalse(bot.memories(bot.visible(ADMIN)))
        self.assertEqual(self.client.get('/api/ai/job',query_string={'id':result['id']}).status_code,409)
        self.assertEqual(self.client.post(PATH,headers=self.headers,json=dict(action='ask',question='继续',
            chat_id=result['chat_id'],turn=1)).status_code,409)
        with patch.object(bot.task_access,'for_task',return_value=[]):
            self.assertFalse(self.client.get(PATH).json['data']['chats'])
            self.assertEqual(self.client.post(PATH,headers=self.headers,json=dict(action='ask',question='继续',
                pids=['stock'])).status_code,403)
        self.assertEqual(self.client.post(PATH,json=dict(action='learn',pid='orders')).status_code,403)

    def test_learning_precedes_reviews_and_skips_current_version(self):
        worker=ai_precompute.Precompute()
        with patch.object(ai_precompute,'discover_task_specs',return_value=self.specs):
            worker._scan(time.monotonic())
            self.assertEqual(worker.candidates[0][2],'knowledge')
            self.request(action='learn',pid='orders')
            worker._scan(time.monotonic())
            self.assertEqual([pid for pid,_,kind in worker.candidates if kind=='knowledge'],['stock'])
            self.specs[0]['main_file']='v2.py'
            worker._scan(time.monotonic())
            self.assertIn(('orders',('a'*32,'v2.py'),'knowledge'),worker.candidates)
