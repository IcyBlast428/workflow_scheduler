import threading
import time
import unittest
import os
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from app.bootstrap.ai_jobs import Analyses, BusyError, ModelCooldown, OUTAGE_COOLDOWN_SECONDS, QUEUE_WAIT_SECONDS
from app.bootstrap import ai_metrics, ai_provider


PROFILE = dict(id='test', model='small-cpu', revision=1)
DOC = [dict(id='E1', label='项目文档', text='调度器接受任务发布请求。')]


class AnalysisQueueTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'WFS_DATA_DIR': directory, 'WFS_SECRET_KEY': 'test-archive'}))

    def test_deduplicates_and_serializes_then_rejects_changed_destination(self):
        jobs = Analyses()
        entered, release = threading.Event(), threading.Event()

        def generate(profile, msgs, on_text):
            on_text('说明')
            entered.set()
            if not release.wait(4):
                raise AssertionError('timed out waiting for test')
            return '任务说明'

        with patch.object(ai_provider, 'active_profile', return_value=PROFILE) as active, \
                patch.object(ai_provider, 'complete_stream', side_effect=generate) as complete:
            first = jobs.submit('description', {'pid': 'a'}, DOC, PROFILE, 'reader')
            self.assertTrue(entered.wait(4))
            thread = jobs.worker
            reused = jobs.submit('description', {'pid': 'a'}, DOC, PROFILE, 'maintainer')
            self.assertEqual(reused['id'], first['id'])
            self.assertEqual(reused['answer'], '说明')
            self.assertIsNone(jobs.get(first['id'], 'stranger'))
            second = jobs.submit('description', {'pid': 'b'}, DOC, PROFILE, 'reader')
            self.assertEqual(second['position'], 1)
            with self.assertRaises(BusyError):
                jobs.submit('description', {'pid': 'c'}, DOC, PROFILE, 'reader')
            active.return_value = {**PROFILE, 'revision': 2}
            release.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(jobs.get(first['id'], 'maintainer')[2]['answer'], '任务说明')
            self.assertEqual(jobs.get(second['id'], 'reader')[2]['status'], 'failed')
            self.assertEqual(complete.call_count, 1)
            restored = Analyses().submit('description', {'pid': 'a'}, DOC, PROFILE, 'other', lookup_only=True)
            self.assertEqual(restored['id'], first['id'])
            self.assertGreater(restored['saved_at'], 0)
            self.assertNotIn('evidence', restored)
            timing = restored['timing']
            self.assertGreaterEqual(timing['total_ms'], timing['queue_ms'])
            self.assertEqual(ai_metrics.summary()['groups'], [dict(profile='test', model='small-cpu',
                kind='description', completed=1, failed=1, queue_ms=timing['queue_ms'],
                total_ms=timing['total_ms'], coverage_pct=None)])

    def test_bounded_metrics_weight_files_and_separate_models_and_kinds(self):
        profiles = [('local', '35B', 1), ('remote', '27B', 2)]
        with patch.object(ai_metrics, 'SAMPLE_LIMIT', 4):
            for profile, kind, counts in [
                    (profiles[0], 'docs', (0, 0)), (profiles[0], 'optimization', (1, 1)),
                    (profiles[0], 'optimization', (2, 3)), (profiles[1], 'optimization', (1, 5)),
                    (profiles[1], 'docs', (0, 0))]:
                ai_metrics.record(profile, kind, True, dict(queue_ms=10, total_ms=500),
                                  dict(files_reviewed=counts[0], files_total=counts[1]))
            groups = ai_metrics.summary()['groups']
            self.assertEqual([(r['model'], r['kind'], r['coverage_pct']) for r in groups],
                             [('35B','optimization',75), ('27B','docs',None), ('27B','optimization',20)])

    def test_unfinished_stream_is_never_archived(self):
        def disconnect(profile, msgs, on_text):
            on_text('不完整')
            raise ai_provider.ProviderError('连接中断')
        jobs = Analyses()
        with patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
             patch.object(ai_provider, 'complete_stream', side_effect=disconnect):
            job = jobs.submit('description', {'pid':'a'}, DOC, PROFILE, 'reader')
            for _ in range(100):
                if jobs.idle():
                    break
                time.sleep(.01)
            _, _, failed = jobs.get(job['id'], 'reader')
            self.assertEqual((failed['status'], failed['answer']), ('failed', '不完整'))
            self.assertEqual(Analyses().submit('description', {'pid':'a'}, DOC, PROFILE, 'reader',
                                               lookup_only=True)['status'], 'missing')

    def test_completed_failure_returns_and_archives_verified_log_ranges(self):
        jobs = Analyses()
        evidence = [{'label': '日志', 'text': '[L1] RuntimeError',
                     'log_candidates': {'[L1] RuntimeError': ('L1', 5, 17)}}]
        form = {'run_id': 'f' * 32}
        with patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
                patch.object(ai_provider, 'complete_stream', return_value='诊断正文。\n〔重点日志: L1,L8〕'):
            submitted = jobs.submit('failure', form, evidence, PROFILE, 'reader')
            for _ in range(100):
                if jobs.idle():
                    break
                time.sleep(.01)
            live = jobs.get(submitted['id'], 'reader')[2]
            cached = Analyses().submit('failure', form, evidence, PROFILE, 'other', lookup_only=True)
        for result in (live, cached):
            self.assertEqual((result['status'], result['answer']), ('done', '诊断正文。'))
            self.assertEqual(result['highlights'], [{'start': 5, 'end': 17}])
            self.assertNotIn('log_candidates', result)

    def test_diagnosis_publishes_visible_text_before_log_selection_finishes(self):
        jobs = Analyses()
        sent, resume = threading.Event(), threading.Event()
        profile = {**PROFILE, 'model':'Qwen3.8-27B', 'disable_thinking':False, 'failure_prompt':'只谈位置。'}
        def stream(p, msgs, append, **kwargs):
            self.assertTrue(p['disable_thinking'])
            self.assertIn('只谈位置。', msgs[0]['content'])
            self.assertIn('只读', msgs[0]['content'])
            append('第一行。\n〔重')
            append('点日志: L')
            sent.set()
            resume.wait(4)
            append('1〕')
            return '第一行。\n〔重点日志: L1〕'
        with patch.object(ai_provider, 'active_profile', return_value=profile), \
                patch.object(ai_provider, 'complete_stream', side_effect=stream):
            submitted = jobs.submit('failure', {'run_id':'b'*32}, DOC, profile, 'reader')
            try:
                self.assertTrue(sent.wait(4))
                current = jobs.get(submitted['id'], 'reader')[2]
                self.assertEqual(current['status'], 'running')
                self.assertEqual(current['answer'].strip(), '第一行。')
                self.assertTrue(current['diagnosis']['direct'])
                self.assertFalse(profile['disable_thinking'])
                thread = jobs.worker
            finally:
                resume.set()
            thread.join(5)
            result = jobs.get(submitted['id'], 'reader')[2]
            self.assertEqual(result['answer'], '第一行。')
            self.assertIn('first_text_ms', result['timing'])

    def test_incomplete_failure_keeps_diagnosis_without_selection_metadata(self):
        jobs = Analyses()
        form = {'run_id': 'f' * 32}

        def interrupted(profile, prompt, append, **kwargs):
            append('部分诊断。\n〔重')
            append('点日志: L1')
            raise ai_provider.ProviderError('模型中断。')

        with patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
                patch.object(ai_provider, 'complete_stream', side_effect=interrupted):
            submitted = jobs.submit('failure', form, DOC, PROFILE, 'reader')
            for _ in range(100):
                if jobs.idle():
                    break
                time.sleep(.01)
            result = jobs.get(submitted['id'], 'reader')[2]
            cached = Analyses().submit('failure', form, DOC, PROFILE, 'reader', lookup_only=True)
        self.assertEqual((result['status'], result['answer']), ('failed', '部分诊断。'))
        self.assertNotIn('highlights', result)
        self.assertEqual(cached['status'], 'missing')

    def test_generation_tests_wait_for_analyses_and_never_reuse_results(self):
        jobs = Analyses()
        entered, release = threading.Event(), threading.Event()
        order = []

        def analysis(*args):
            order.append('analysis')
            entered.set()
            self.assertTrue(release.wait(4))
            return '任务说明'

        def generation(selected):
            self.assertEqual(selected, PROFILE)
            order.append('generation')
            return {'ok': True, 'finish_reason': 'stop'}

        with patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
             patch.object(ai_provider, 'saved_profile', return_value=PROFILE) as config, \
             patch.object(ai_provider, 'complete_stream', side_effect=analysis), \
             patch.object(ai_provider, 'generation_test', side_effect=generation):
            jobs.submit('description', {'pid': 'demo'}, DOC, PROFILE, 'reader')
            self.assertTrue(entered.wait(4))
            first = jobs.submit('generation_test', {}, [], PROFILE, 'admin')
            self.assertEqual(first['status'], 'queued')
            thread = jobs.worker
            release.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(order, ['analysis', 'generation'])
            _, _, result = jobs.get(first['id'], 'admin')
            self.assertEqual(result['generation'], {'ok': True, 'finish_reason': 'stop'})
            self.assertNotIn('saved_at', result)
            self.assertIsNone(jobs.get(first['id'], 'reader'))
            config.assert_called_once_with(PROFILE['id'], {'revision': PROFILE['revision']})
            second = jobs.submit('generation_test', {}, [], PROFILE, 'admin')
            self.assertNotEqual(first['id'], second['id'])
            thread = jobs.worker
            if thread:
                thread.join(5)
            self.assertEqual(order, ['analysis', 'generation', 'generation'])
            self.assertEqual([row['kind'] for row in ai_metrics.summary()['groups']], ['description'])

    def test_outage_rejects_new_jobs_and_deduplicates_manual_recovery(self):
        jobs = Analyses(clock=lambda: 1000)
        entered, release = threading.Event(), threading.Event()
        profile = {**PROFILE, 'base_url': 'http://model.local/v1'}

        def probe(selected):
            entered.set()
            self.assertTrue(release.wait(4))
            return {'ok': True, 'finish_reason': 'stop'}

        with patch.object(ai_provider, 'active_profile', return_value=profile), \
             patch.object(ai_provider, 'saved_profile', return_value=profile), \
             patch.object(ai_provider, 'complete_stream', side_effect=ai_provider.ProviderUnavailable('离线')) as infer, \
             patch.object(ai_provider, 'generation_test', side_effect=probe) as generation:
            failed = jobs.submit('description', {'pid': 'a'}, DOC, profile, 'admin')
            for _ in range(100):
                if jobs.idle():
                    break
                time.sleep(.01)
            self.assertEqual(jobs.get(failed['id'], 'admin')[2]['status'], 'failed')
            self.assertEqual(jobs.model_status(profile), {'status': 'unavailable', 'retry_after': OUTAGE_COOLDOWN_SECONDS})
            other = {**profile, 'base_url': 'http://other.local/v1'}
            self.assertEqual(jobs.model_status(other), {'status': 'ready'})
            with self.assertRaises(ModelCooldown):
                jobs.submit('description', {'pid': 'b'}, DOC, profile, 'admin')
            infer.assert_called_once()
            recovery = jobs.submit('generation_test', {}, [], profile, 'admin')
            self.assertTrue(entered.wait(4))
            duplicate = jobs.submit('generation_test', {}, [], profile, 'admin')
            self.assertEqual(duplicate['id'], recovery['id'])
            thread = jobs.worker
            release.set()
            thread.join(5)
            self.assertEqual(jobs.get(recovery['id'], 'admin')[2]['status'], 'done')
            self.assertEqual(jobs.model_status(profile), {'status': 'ready'})
            generation.assert_called_once_with(profile)

    def test_queued_analysis_expires_without_inference(self):
        now = [1000]
        jobs = Analyses(clock=lambda: now[0])
        entered, release = threading.Event(), threading.Event()

        def generate(*args):
            entered.set()
            self.assertTrue(release.wait(4))
            return '任务说明'

        with patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
             patch.object(ai_provider, 'complete_stream', side_effect=generate) as infer:
            jobs.submit('description', {'pid': 'a'}, DOC, PROFILE, 'user')
            self.assertTrue(entered.wait(4))
            queued = jobs.submit('description', {'pid': 'b'}, DOC, PROFILE, 'user')
            thread = jobs.worker
            now[0] += QUEUE_WAIT_SECONDS
            try:
                expired = jobs.get(queued['id'], 'user')[2]
                self.assertEqual(expired['status'], 'failed')
                self.assertIn('排队已超时', expired['message'])
            finally:
                release.set()
                thread.join(5)
            infer.assert_called_once()

    def test_failed_recovery_probe_keeps_existing_outage_without_retries(self):
        now = [1000]
        jobs = Analyses(clock=lambda: now[0])
        outcomes = [{'ok': False, 'finish_reason': 'length', 'message': '达到输出上限'}, {'ok': True}]

        def wait(job_id):
            for _ in range(100):
                if jobs.idle():
                    break
                time.sleep(.01)
            return jobs.get(job_id, 'admin')[2]

        with patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
             patch.object(ai_provider, 'saved_profile', return_value=PROFILE), \
             patch.object(ai_provider, 'complete_stream', side_effect=ai_provider.ProviderUnavailable('离线')), \
             patch.object(ai_provider, 'generation_test', side_effect=outcomes) as probe:
            failed = jobs.submit('description', {'pid': 'a'}, DOC, PROFILE, 'admin')
            self.assertEqual(wait(failed['id'])['status'], 'failed')
            first = jobs.submit('generation_test', {}, [], PROFILE, 'admin')
            self.assertEqual(wait(first['id'])['status'], 'failed')
            self.assertEqual(jobs.model_status(PROFILE)['status'], 'unavailable')
            now[0] += OUTAGE_COOLDOWN_SECONDS
            self.assertEqual(jobs.model_status(PROFILE), {'status': 'unavailable'})
            with self.assertRaises(ModelCooldown):
                jobs.submit('generation_test', {}, [], PROFILE, background=True)
            with self.assertRaises(ModelCooldown):
                jobs.submit('description', {'pid': 'a'}, DOC, PROFILE, 'admin')
            self.assertEqual(probe.call_count, 1)
            second = jobs.submit('generation_test', {}, [], PROFILE, 'admin')
            self.assertEqual(wait(second['id'])['status'], 'done')
            self.assertEqual(jobs.model_status(PROFILE), {'status': 'ready'})

    def test_review_deadline_is_shared_by_all_batches_without_opening_circuit(self):
        from app.bootstrap import ai_code_review
        from app.bootstrap.ai_jobs import REVIEW_DEADLINE_SECONDS

        jobs = Analyses()
        clock = Mock(wraps=time)
        clock.monotonic.return_value = 1000
        def review(profile, evidence, progress):
            self.assertEqual(profile['_review_deadline'], 1000 + REVIEW_DEADLINE_SECONDS)
            progress(0, 2)
            clock.monotonic.return_value = profile['_review_deadline']
            progress(1, 2, {'findings': [{'title': '已检查'}]})
            self.fail('second batch must not be started')

        with patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
             patch('app.bootstrap.ai_jobs.time', clock), \
             patch.object(ai_code_review, 'review', side_effect=review):
            item = jobs.submit('optimization', {'pid': 'a'}, [{'coverage': {}}], PROFILE, 'user')
            for _ in range(100):
                if jobs.idle():
                    break
                time.sleep(.01)
            outcome = jobs.get(item['id'], 'user')[2]
            self.assertEqual(outcome['status'], 'failed')
            self.assertIn('审阅超过总时限', outcome['message'])
            self.assertEqual(outcome['review']['findings'], [{'title': '已检查'}])
            self.assertEqual(jobs.model_status(PROFILE), {'status': 'ready'})

    def test_review_fingerprints_separate_files_and_output_budgets(self):
        from app.bootstrap.ai_jobs import analysis_fingerprint
        stamp = [{'source_version': ['release-1', 'main.py']}]
        all_files = {'pid': 'demo'}
        exact_file = {'pid': 'demo', 'file': 'main.py'}
        def fingerprint(form, cap):
            return analysis_fingerprint('optimization', form, stamp, {**PROFILE, 'review_output_tokens': cap})
        self.assertNotEqual(fingerprint(all_files, 1600), fingerprint(exact_file, 1600))
        self.assertNotEqual(fingerprint(exact_file, 1600), fingerprint(exact_file, 2000))

    def test_directory_review_yields_between_batches_and_only_archives_review(self):
        from app.bootstrap import ai_archive, ai_code_review
        from app.bootstrap.ai_jobs import analysis_fingerprint
        jobs = Analyses()
        stamp = [{'source_version': ['release-1', 'main.py']}]
        blocks = [{**stamp[0], 'coverage': {}}, {'lines': ['private-test-source']}]
        report = {'release': 'release-1', 'entry': 'main.py', 'findings': [], 'coverage': {}}
        entered, proceed = threading.Event(), threading.Event()
        order = []

        def directory_review(profile, evidence, progress):
            self.assertEqual(evidence, blocks)
            progress(0, 2)
            order.append('batch 1')
            entered.set()
            self.assertTrue(proceed.wait(4))
            progress(1, 2)
            order.append('batch 2')
            progress(2, 2)
            return '已检查代码', report

        with patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
                patch('app.bootstrap.ai_evidence.optimization_sources', return_value=blocks) as collect, \
                patch.object(ai_code_review, 'review', side_effect=directory_review), \
                patch.object(ai_provider, 'complete_stream', side_effect=lambda *args, **kwargs: order.append('diagnosis') or '诊断'):
            form = {'pid': 'demo'}
            item = jobs.submit('optimization', form, stamp, PROFILE, background=True)
            self.assertTrue(entered.wait(4))
            thread = jobs.worker
            running = jobs.internal_result(item['id'])
            self.assertEqual(running['progress'], {'completed': 0, 'total': 2})
            self.assertNotIn('private-test-source', repr(running))
            jobs.submit('failure', {'run_id': 'f'*32}, DOC, PROFILE, 'reader')
            proceed.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(order, ['batch 1', 'diagnosis', 'batch 2'])
            restored = Analyses().submit('optimization', form, stamp, PROFILE, 'reader', lookup_only=True)
            self.assertEqual(restored['review'], report)
            collect.assert_called_once_with(form, stamp[0]['source_version'])
            row = ai_archive.load(analysis_fingerprint('optimization', form, stamp, PROFILE))
            self.assertNotIn('private-test-source', repr(row))
            self.assertNotIn('evidence', row)

    def test_changed_release_fails_before_opening_directory(self):
        from app.bootstrap import ai_code_review
        jobs = Analyses()
        stamp = [{'source_version': ['old', 'main.py']}]
        with patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
                patch('app.bootstrap.ai_evidence._task_spec', return_value={'task_release':'new', 'main_file':'other.py'}), \
                patch('app.bootstrap.ai_optimization.sources') as sources, patch.object(ai_code_review, 'review') as review:
            result = jobs.submit('optimization', {'pid':'demo'}, stamp, PROFILE, 'reader')
            for _ in range(100):
                if jobs.idle():
                    break
                time.sleep(.01)
            failed = jobs.get(result['id'], 'reader')[2]
            self.assertEqual(failed['status'], 'failed')
            self.assertIn('版本', failed['message'])
            sources.assert_not_called()
            review.assert_not_called()


class AnalysisRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app import create_app
        cls.app = create_app()
        cls.app.testing = True

    def setUp(self):
        self.client = self.app.test_client()
        auth = self.client.post('/api/user/login', json={'username': 'admin', 'password': 'test-password'})
        self.headers = {'X-CSRF-Token': auth.json['data']['csrf_token']}

    def test_failure_status_verification_is_scoped_and_cached_by_model_revision(self):
        profile = {**PROFILE, 'base_url': 'http://127.0.0.1:17345/v1'}
        status = '/api/ai/status'
        verify = {'verify': '1'}
        with patch('app.api.ai.analyses', Analyses()), \
                patch.object(ai_provider, 'active_profile', return_value=profile) as configured, \
                patch.object(ai_provider, 'model_reachable', side_effect=[False, True]) as reachable:
            self.assertEqual(self.client.get(status).json['data'], {'status': 'ready'})
            reachable.assert_not_called()
            for _ in range(2):
                self.assertEqual(self.client.get(status, query_string=verify).json['data'],
                                 {'status': 'unavailable', 'retry_after': 8})
            reachable.assert_called_once_with(profile)
            configured.return_value = {**profile, 'revision': profile['revision'] + 1}
            self.assertEqual(self.client.get(status, query_string=verify).json['data'], {'status': 'ready'})
            self.assertEqual(reachable.call_count, 2)

    def test_opening_task_waits_for_published_report_without_triggering_analysis(self):
        with patch.object(ai_provider, 'active_profile', return_value={**PROFILE, 'precompute':True}), \
                patch('app.api.ai.ai_evidence.build_evidence', side_effect=AssertionError('parsed source on cache probe')), \
                patch.object(ai_provider, 'complete_stream', side_effect=AssertionError('started model on cache probe')):
            response = self.client.post('/api/ai/result', json={'kind':'optimization', 'pid':'testJob__test_job1'},
                                        headers=self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json['data'], {'status':'missing', 'retry_after':30})

    def test_generation_test_uses_a_saved_profile_and_exposes_truncation_stats(self):
        endpoint = '/api/admin/ai-config/generation-test'
        params = {'profile_id': PROFILE['id'], 'revision': PROFILE['revision']}
        self.assertEqual(self.client.post(endpoint, json=params).status_code, 403)
        self.assertEqual(self.client.post(endpoint, headers=self.headers,
                                          json={**params, 'prompt': 'custom prompt'}).status_code, 400)
        self.assertEqual(self.client.post('/api/ai/jobs', headers=self.headers,
                                          json={'kind': 'generation_test'}).status_code, 400)
        generation = {'ok': False, 'finish_reason': 'length', 'completion_tokens': 600,
                      'reasoning_tokens': 600, 'message': '模型回答达到输出上限。'}
        jobs = Analyses()
        with patch('app.api.ai_config.analyses', jobs), patch('app.api.ai.analyses', jobs), \
             patch.object(ai_provider, 'saved_profile', return_value=PROFILE), \
             patch.object(ai_provider, 'generation_test', return_value=generation) as complete:
            response = self.client.post(endpoint, headers=self.headers, json=params)
            self.assertEqual(response.status_code, 202, response.json)
            job_id = response.json['data']['id']
            for _ in range(50):
                result = self.client.get('/api/ai/job', query_string={'id': job_id}).json['data']
                if result['status'] == 'failed':
                    break
                time.sleep(.02)
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['generation'], generation)
            self.assertNotIn('answer', result)
            complete.assert_called_once_with(PROFILE)

    def test_deep_analysis_only_accepts_manual_inkling_failures(self):
        body = dict(kind='failure', run_id='a'*32, reanalyze=True, deep=True)
        with patch.object(ai_provider, 'active_profile', return_value=PROFILE) as active, \
                patch('app.api.ai.ai_evidence.build_evidence', return_value=[]), \
                patch('app.api.ai.analyses.submit', return_value={'status':'queued'}) as submit:
            for data in (body, dict(body, deep=1), dict(body, reanalyze=False), dict(body, _deep=True)):
                self.assertEqual(self.client.post('/api/ai/jobs', headers=self.headers, json=data).status_code, 400)
            submit.assert_not_called()
            active.return_value = dict(PROFILE, model='Inkling-2')
            self.assertEqual(self.client.post('/api/ai/jobs', headers=self.headers, json=body).status_code, 202)
            self.assertTrue(submit.call_args.args[1]['_deep'])

    def test_optional_offline_and_recovery(self):
        body = dict(kind='docs', question='如何通过 NewDB 访问业务数据库？')
        self.assertEqual(self.client.post('/api/ai/jobs', json=body).status_code, 403)
        self.assertEqual(self.client.post('/api/ai/jobs', headers=self.headers, json=body).status_code, 503)
        jobs = Analyses()
        with patch('app.api.ai.analyses', jobs), patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
                patch.object(ai_provider, 'complete_stream', side_effect=[ai_provider.ProviderError('模型未响应'), '参见项目文档']):
            for expected in ('failed', 'done'):
                response = self.client.post('/api/ai/jobs', headers=self.headers, json=body)
                self.assertEqual(response.status_code, 202, response.json)
                params = {'id': response.json['data']['id']}
                for _ in range(50):
                    result = self.client.get('/api/ai/job', query_string=params).json['data']
                    if result['status'] in ('failed', 'done'):
                        break
                    time.sleep(.02)
                self.assertEqual(result['status'], expected)
                if expected == 'done':
                    self.assertNotIn('evidence', result)
            cached = self.client.post('/api/ai/jobs', headers=self.headers, json=body)
            self.assertEqual(cached.status_code, 200)
            self.assertEqual(cached.json['data']['id'], params['id'])
        self.assertEqual(self.client.get('/api/user/health').status_code, 200)

    def test_disabled_model_keeps_matching_completed_report(self):
        body = {'kind': 'docs', 'question': '如何保留人工维护的任务说明？'}
        jobs = Analyses()
        enabled = True

        def profile(*, allow_disabled=False):
            return PROFILE if enabled or allow_disabled else None

        with TemporaryDirectory() as directory, patch.dict(os.environ, WFS_DATA_DIR=directory), \
             patch('app.api.ai.analyses', jobs), patch.object(ai_provider, 'active_profile', side_effect=profile), \
             patch.object(ai_provider, 'complete_stream', return_value='已有说明') as complete:
            started = self.client.post('/api/ai/jobs', headers=self.headers, json=body)
            self.assertEqual(started.status_code, 202)
            for _ in range(100):
                if jobs.idle():
                    break
                time.sleep(.01)
            enabled = False
            self.assertEqual(self.client.get('/api/ai/status').json['data'], {'status': 'disabled'})
            cached = self.client.post('/api/ai/result', headers=self.headers, json=body)
            self.assertEqual(cached.json['data']['id'], started.json['data']['id'])
            self.assertEqual(cached.json['data']['answer'], '已有说明')
            self.assertEqual(self.client.post('/api/ai/jobs', headers=self.headers, json=body).status_code, 503)
            complete.assert_called_once()
