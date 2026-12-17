import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from app.bootstrap import ai_archive, ai_evidence, ai_failure, ai_incidents, ai_precompute, ai_provider, task_packages
from app.bootstrap.execution_trace import frames
from app.bootstrap.ai_backlog import FailureBacklog
from app.bootstrap.ai_jobs import Analyses, analysis_fingerprint
from app.bootstrap.ai_prompts import FAILURE_PROMPT_VERSION, failure_direct, messages

PROFILE = dict(id='local', model='cpu', revision=1, precompute=True, base_url='http://localhost', disable_thinking=True)
ADMIN = dict(role='admin', username='admin')
VIEWER = dict(role='viewer', username='reader')
VERSION = 'a' * 32
RUN = 'b' * 32
FORM = {'run_id': RUN}


class FailureTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, WFS_DATA_DIR=directory, WFS_SECRET_KEY='test',
                                     WFS_TASK_RELEASE_DIR=directory + '/tasks'))
        root = task_packages.release_dir('task', VERSION) / 'code'
        root.mkdir(parents=True)
        self.file = root / 'helper.py'
        self.file.write_text('password = "private"\n# internal\ndb.commit()\nraise ValueError("literal")\n')
        item = dict(path='helper.py', sha256=hashlib.sha256(self.file.read_bytes()).hexdigest(),
                    size=self.file.stat().st_size)
        self.release = self.enterContext(patch.object(task_packages, 'release', return_value={'manifest':[item]}))
        self.record = dict(pid='task', status='failed', code_version=dict(task_release=VERSION, entry='main.py'))
        self.message = f'Traceback (most recent call last):\n  File "{self.file}", line 4\nValueError: bad value\n'

    def rows(self, identity=ADMIN, prefix='', run=RUN):
        text = prefix + self.message
        page = dict(record=self.record, content=text, log_size=len(text.encode()), start_offset=0, log_unavailable=False)
        with patch('app.bootstrap.operations.read_log', return_value=page):
            return ai_evidence.build_evidence('failure', {'run_id':run}, identity)

    def test_exact_historical_source_only_on_worker_with_permissions_and_hash_check(self):
        rows = self.rows()
        self.release.assert_not_called()
        logs, meta = ai_failure.prepare(self.rows(VIEWER))
        self.assertFalse(meta['with_code'])
        self.release.assert_not_called()
        combined, meta = ai_failure.prepare(rows)
        self.release.assert_called_once_with('task', VERSION)
        self.assertTrue(meta['with_code'])
        self.assertIn('数据库', meta['rerun_check'])
        self.assertIn('3: db.commit()', combined[-1]['text'])
        for hidden in ('private', 'internal', 'literal'):
            self.assertNotIn(hidden, json.dumps(combined))
        self.file.write_text('other()')
        self.assertFalse(ai_failure.prepare(rows)[1]['with_code'])
        self.message = 'File "../../helper.py", line 4\nValueError: test'
        with patch('app.bootstrap.task_source.read_source') as read:
            self.assertFalse(ai_failure.prepare(self.rows())[1]['with_code'])
            read.assert_not_called()

    def test_focused_log_follows_task_frame_through_library_and_ignores_cleanup(self):
        self.file.write_text('before = 1\n' * 12 + 'process()\n' + 'after = 1\n' * 12)
        self.release.return_value['manifest'][0]['sha256'] = hashlib.sha256(self.file.read_bytes()).hexdigest()
        self.message = ('startup ERROR\n' + 'boring\n' * 200 +
                        f'Traceback (most recent call last):\n  File "{self.file}", line 13\n    process()\n' +
                        '  File "/lib/external.py", line 3\n    run()\n' * 6 +
                        'x' * 3000 + '\nValueError: bad data\nend\n' + 'cleanup error\n' * 50)
        rows, diagnosis = ai_failure.prepare(self.rows())
        body = messages('failure', FORM, rows)[1]['content']
        self.assertIn('ValueError: bad data', body)
        self.assertNotIn('startup', body)
        self.assertNotIn('cleanup', body)
        self.assertLessEqual(diagnosis['log_lines'], 6)
        self.assertEqual(diagnosis['code_lines'], 7)
        self.assertIn('13: process()', body)
        self.assertNotIn('17: after', body)
        self.record['code_version']['entry'] = 'helper.py'
        self.message = 'no traceback\n'
        self.assertFalse(ai_failure.prepare(self.rows())[1]['with_code'])

    def test_prompt_and_thinking_change_both_failure_cache_keys_only(self):
        profile = {**PROFILE, 'model':'Qwen3.8-27B', 'disable_thinking':False}
        self.assertTrue(failure_direct(profile))
        self.assertFalse(failure_direct({**profile, 'failure_mode':'inherit'}))
        self.assertFalse(failure_direct({**profile, 'model':'other'}))
        rows = self.rows()
        for change in ({'failure_prompt':'指出直接原因'}, {'failure_mode':'inherit'}):
            changed = {**profile, **change}
            self.assertNotEqual(analysis_fingerprint('failure', FORM, rows, profile),
                                analysis_fingerprint('failure', FORM, rows, changed))
            self.assertNotEqual(ai_failure.reuse_key(rows, profile, FAILURE_PROMPT_VERSION),
                                ai_failure.reuse_key(rows, changed, FAILURE_PROMPT_VERSION))
            self.assertEqual(analysis_fingerprint('matrix', {}, rows, profile),
                             analysis_fingerprint('matrix', {}, rows, changed))

    def test_inkling_fast_and_manual_deep_have_separate_reports_and_shared_comparison(self):
        profile = dict(PROFILE, model='org/Inkling-2-Mini-UD-Q4_K_M.gguf', disable_thinking=False,
                       failure_prompt='仅说直接原因', failure_output_tokens=1024)
        self.assertTrue(failure_direct(profile))
        self.assertFalse(failure_direct(dict(profile, model='Inkling-20')))
        self.assertFalse(failure_direct(dict(profile, failure_mode='inherit')))
        jobs, calls = Analyses(), []
        def generate(config, prompt, callback, *, max_tokens):
            calls.append(ai_provider._body(config, prompt, True, max_tokens))
            return '诊断结果\n〔重点日志: L3〕'
        def analyze(**kwargs):
            form = {**FORM, '_deep': True} if kwargs.get('reanalyze') else FORM
            submitted = jobs.submit('failure', form, self.rows(), profile, 'admin', **kwargs)
            for _ in range(200):
                if jobs.idle():
                    break
                time.sleep(.01)
            return jobs.get(submitted['id'], 'admin')[2]
        with patch.object(ai_provider, 'active_profile', return_value=profile), \
             patch.object(ai_provider, 'complete_stream', side_effect=generate):
            fast = analyze()
            deep = analyze(reanalyze=True)
            self.assertEqual(analyze()['id'], fast['id'])
            self.assertEqual(len(calls), 2)
        self.assertEqual(fast['diagnosis']['inkling_mode'], 'fast')
        self.assertEqual(deep['diagnosis']['inkling_mode'], 'deep')
        self.assertEqual(deep['previous']['id'], fast['id'])
        self.assertEqual(fast['highlights'], deep['highlights'])
        self.assertEqual(calls[0]['thinking_budget_tokens'], 0)
        self.assertEqual(calls[0]['reasoning_effort'], 'none')
        self.assertEqual(calls[1]['reasoning_effort'], 'high')
        self.assertNotIn('thinking_budget_tokens', calls[1])
        self.assertNotIn('chat_template_kwargs', calls[0])
        self.assertEqual(calls[0]['max_tokens'], 1024)
        self.assertIn('仅说直接原因', calls[0]['messages'][0]['content'])
        text = calls[0]['messages'][1]['content']
        self.assertNotIn(VERSION, text)
        self.assertIn('helper.py', text)
        self.assertIn('[L3] ValueError', text)
        self.assertIn('3: db.commit()', text)
        self.assertNotIn('private', text)
        self.assertIn(VERSION, calls[1]['messages'][1]['content'])
        self.assertFalse(profile['disable_thinking'])

    def test_trace_is_version_bound_and_independent_of_model_or_install_prefix(self):
        old = f'/mnt/old/task/releases/{VERSION}/code/helper.py'
        text = (f'执行失败🙂\r\n  File "/other/helper.py", line 4\r\n'
                f'  File "{old}", line 3, in start\r\n  File "{old}", line 4, in end\r\n')
        def read(content, identity=ADMIN):
            size = len(content.encode())
            return frames(dict(record=self.record, content=content, start_offset=0, log_size=size, next_offset=size), identity)
        with patch.object(ai_provider, 'active_profile', side_effect=AssertionError('model lookup')):
            self.assertEqual(read(text, VIEWER), [])
            self.release.assert_not_called()
            locations = read(text)
            self.assertEqual([row['line'] for row in locations], [3, 4])
            for row in locations:
                self.assertIn(f'line {row["line"]}', text.encode()[row['start']:row['end']].decode())
                self.assertEqual(row['file'], 'helper.py')
            self.assertEqual(read(text.replace(VERSION, 'd'*32)), [])
            self.assertEqual(read(text.replace('/task/', '/wrong/')), [])
            self.assertEqual(read(text.replace('/code/', '/code/../code/')), [])
            self.assertEqual(read(text.replace('/', chr(92)))[-1]['line'], 4)
            self.file.write_text('modified')
            self.assertEqual(read(text), [])

    def test_truncated_diagnosis_retains_visible_partial_answer_without_caching(self):
        jobs = Analyses()
        profile = {**PROFILE, 'failure_output_tokens':3072}
        def limited(profile, prompt, callback, *, max_tokens):
            self.assertEqual(max_tokens, 3072)
            return ai_provider._json_answer({'choices':[{'finish_reason':'length',
                'message':{'content':'<think>hidden</think>部分正文'}}]}, callback, max_tokens)
        with patch.object(ai_provider, 'active_profile', return_value=profile), \
             patch.object(ai_provider, 'complete_stream', side_effect=limited):
            job = jobs.submit('failure', FORM, self.rows(), profile, 'admin')
            for _ in range(200):
                if jobs.idle():
                    break
                time.sleep(.01)
            result = jobs.get(job['id'], 'admin')[2]
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['answer'], '部分正文')
            self.assertIn('3072', result['message'])
            self.assertEqual(jobs.submit('failure', FORM, self.rows(), profile, lookup_only=True)['status'], 'missing')

    def test_reuse_after_restart_never_copies_log_offsets_or_bypasses_grants(self):
        jobs = Analyses()
        with patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
             patch.object(ai_provider, 'complete_stream', return_value='诊断\n〔重点日志: L3〕') as generate:
            first = jobs.submit('failure', FORM, self.rows(prefix='2026-12-01 00:00:00 '), PROFILE, 'admin')
            for _ in range(200):
                if jobs.idle():
                    break
                time.sleep(.01)
            _, form, done = jobs.get(first['id'], 'admin')
            self.assertEqual(done['status'], 'done', done)
            self.assertTrue(done['highlights'])
            self.assertRegex(generate.call_args.args[1][0]['content'], r'重跑[^。\n]*风险')
            self.assertEqual(generate.call_args.kwargs['max_tokens'], 2048)
            with self.assertRaises(ai_evidence.EvidenceError):
                ai_evidence.authorize('failure', form, VIEWER)
            second = {'run_id': 'c' * 32}
            other = Analyses()
            hit = other.submit('failure', second, self.rows(prefix='2026-12-02 00:00:00 '), PROFILE, 'admin')
            self.assertTrue(hit['diagnosis']['reused'])
            self.assertNotIn('highlights', hit)
            self.assertEqual(other.submit('failure', second, self.rows(VIEWER), PROFILE, 'reader',
                                          lookup_only=True)['status'], 'missing')
            self.assertEqual(generate.call_count, 1)

    def test_reuse_rejects_ambiguous_different_or_expired_errors(self):
        def key():
            return ai_failure.reuse_key(self.rows(), PROFILE, FAILURE_PROMPT_VERSION)
        initial = key()
        self.assertIsNotNone(initial)
        with patch.object(ai_archive, 'load', return_value={'saved_at':time.time()-86401}):
            self.assertIsNone(ai_failure.reusable(initial))
        self.record['code_version']['task_release'] = 'f'*32
        self.assertNotEqual(initial, key())
        self.record['code_version']['task_release'] = VERSION
        self.message += 'another error'
        self.assertNotEqual(initial, key())
        self.record['log_truncated'] = True
        self.assertIsNone(key())
        self.record['log_truncated'] = False
        self.message = 'process exited'
        self.assertIsNone(key())

    def test_reanalysis_skips_all_caches_keeps_one_prior_success_and_deduplicates(self):
        jobs = Analyses()
        rows = self.rows()
        started, finish = threading.Event(), threading.Event()
        def infer(p, messages, append, **kw):
            if generate.call_count == 2:
                started.set()
                finish.wait(4)
            return f'第{generate.call_count}次'
        def submit(**kwargs):
            return jobs.submit('failure', FORM, rows, profile, 'admin', **kwargs)
        def wait(job):
            for _ in range(200):
                if jobs.idle():
                    break
                time.sleep(.01)
            return jobs.get(job['id'], 'admin')[2]
        profile = PROFILE
        with patch.object(ai_provider, 'active_profile', return_value=profile) as active, \
                patch.object(ai_provider, 'complete_stream', side_effect=infer) as generate:
            original = wait(submit())
            self.assertEqual(original['answer'], '第1次')
            second = submit(reanalyze=True)
            try:
                self.assertTrue(started.wait(3))
                self.assertEqual(submit(reanalyze=True)['id'], second['id'])
                self.assertEqual(submit(lookup_only=True)['id'], second['id'])
            finally:
                finish.set()
            fresh = wait(second)
            self.assertEqual(fresh['answer'], '第2次')
            self.assertEqual(fresh['previous']['id'], original['id'])
            self.assertEqual(submit(lookup_only=True)['id'], fresh['id'])
            jobs = Analyses()
            self.assertEqual(submit(lookup_only=True)['previous']['timing'], original['timing'])
            profile = {**PROFILE, 'failure_prompt':'请只给出两个建议', 'revision':2}
            active.return_value = profile
            self.assertEqual(submit(lookup_only=True)['previous']['id'], fresh['id'])
            changed = wait(submit(reanalyze=True))
            self.assertNotEqual(changed['diagnosis']['prompt_id'], fresh['diagnosis']['prompt_id'])
            self.assertEqual(changed['previous']['id'], fresh['id'])
            self.assertNotIn('previous', changed['previous'])
            restricted = jobs.submit('failure', FORM, self.rows(VIEWER), profile, 'reader', lookup_only=True)
            self.assertEqual(set(restricted), {'status','fault_stats'})
            self.assertEqual(restricted['status'], 'missing')
            self.assertEqual(restricted['fault_stats']['analyses'], 3)
            self.assertEqual(restricted['fault_stats']['occurrences'], 1)
            other = jobs.submit('failure', {'run_id':'d'*32}, rows, profile, 'admin', lookup_only=True)
            self.assertTrue(other['diagnosis']['reused'])
            self.assertNotIn('previous', other)
            generate.side_effect = ai_provider.ProviderError('临时错误')
            failed = wait(submit(reanalyze=True))
            self.assertEqual(failed['status'], 'failed')
            self.assertEqual(failed['previous']['id'], changed['id'])
            self.assertEqual(submit(lookup_only=True)['id'], changed['id'])

    def test_offline_pending_work_survives_restart_without_storing_inputs(self):
        key = ('task', RUN, 'failure')
        with patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
             patch.object(ai_provider, 'host_busy', return_value=False) as busy, \
             patch.object(ai_precompute, 'recent_failures', side_effect=[[key], []]) as recent, \
             patch.object(ai_precompute, 'discover_task_specs', return_value=[]), \
             patch('app.bootstrap.ai_jobs.analyses') as jobs:
            jobs.recovery_delay.return_value = 60
            worker = ai_precompute.Precompute()
            with patch.object(ai_evidence, 'build_evidence', return_value=self.rows()):
                self.assertEqual(worker.tick(), 60)
            jobs.submit.assert_not_called()
            self.assertNotIn(RUN.encode(), worker.backlog.path.read_bytes())
            busy.return_value = True
            worker = ai_precompute.Precompute()
            worker.tick()
            self.assertEqual(recent.call_count, 1)
            jobs.submit.assert_not_called()
            busy.return_value = False
            jobs.recovery_delay.return_value = None
            jobs.submit.return_value = {'id':'pending'}
            rows = self.rows()
            with patch.object(ai_evidence, 'build_evidence', return_value=rows):
                worker.tick()
            self.assertEqual(jobs.submit.call_args.args[:2], ('failure', FORM))
            self.assertIn(key, FailureBacklog().entries)
            jobs.internal_result.return_value = {'status':'done'}
            worker.tick()
            self.assertNotIn(key, FailureBacklog().entries)

    def test_fault_key_normalizes_variable_details_but_preserves_cause_and_location(self):
        def group(text, line=4):
            self.message = f'  File "{self.file}", line {line}\n{text}\n'
            return ai_failure.incident_key(self.rows())
        first = group("FileNotFoundError: [Errno 2] '/data/report_202612140801.csv'")
        self.assertIsNotNone(first)
        self.assertEqual(first, group("FileNotFoundError: [Errno 2] '/data/report_202612140802.csv'"))
        self.assertEqual(first, group("FileNotFoundError: [Errno 2] '/data/new.csv'"))
        self.assertNotEqual(first, group("FileNotFoundError: [Errno 2] '/other/new.csv'"))
        self.assertNotEqual(first, group("FileNotFoundError: [Errno 2] '/data/new.csv'", 5))
        self.assertNotEqual(first, group("PermissionError: [Errno 2] '/data/new.csv'"))
        self.assertNotEqual(group("KeyError: 'amount'"), group("KeyError: 'sku'"))
        self.assertNotEqual(group('HTTPError: 403'), group('HTTPError: 404'))
        self.assertEqual(group('ValueError: request_id=abc123 12:30:01'),
                         group('ValueError: request_id=def234 12:31:03'))

    def test_full_day_of_minute_failures_has_one_offline_queue_entry_and_one_generation(self):
        from datetime import timedelta
        from app.bootstrap.timebase import business_now
        keys = [('task', f'{i:032x}', 'failure') for i in reversed(range(1440))]
        now = business_now()
        def page(run, offset):
            when = now - timedelta(minutes=1439-int(run,16))
            text = (f'  File "{self.file}", line 4\n'
                    f"FileNotFoundError: [Errno 2] '/data/report_{when:%Y%m%d%H%M}.csv'\n")
            return dict(record={**self.record, 'run_id':run, 'end_time':str(when)}, content=text,
                        start_offset=0, log_size=len(text.encode()), log_unavailable=False)
        def scan():
            worker = ai_precompute.Precompute()
            for _ in range(30):
                worker._scan_failures(time.monotonic(), PROFILE)
                if worker.scanning is None:
                    break
            return worker
        with patch('app.bootstrap.operations.read_log', side_effect=page), \
                patch.object(ai_precompute, 'recent_failures', return_value=keys), \
                patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
                patch.object(ai_provider, 'complete_stream', return_value='诊断') as generate:
            worker = scan()
            self.assertEqual(list(worker.backlog.entries), [keys[0]])
            self.assertEqual(list(worker.failures), [keys[0]])
            ai_incidents._index = None
            self.assertEqual(list(scan().backlog.entries), [keys[0]])
            jobs = Analyses()
            form = {'run_id':keys[0][1]}
            rows = ai_evidence.build_evidence('failure', form, ADMIN)
            job = jobs.submit('failure', form, rows, PROFILE, 'admin')
            if thread := jobs.worker:
                thread.join(5)
            stats = jobs.get(job['id'],'admin')[2]['fault_stats']
            self.assertEqual((stats['occurrences'], stats['analyses']), (1440, 1))
            self.assertLess(stats['first_at'], stats['last_at'])
            ai_incidents._index = None
            self.assertFalse(scan().backlog.entries)
            form = {'run_id':keys[-1][1]}
            rows = ai_evidence.build_evidence('failure', form, ADMIN)
            reuse = Analyses().submit('failure', form, rows, PROFILE, 'admin')
            self.assertTrue(reuse['diagnosis']['reused'])
            self.assertEqual(reuse['fault_stats'], stats)
            generate.assert_called_once()
            for path in ai_archive._root().glob('fault-*.enc'):
                self.assertNotIn(b'report_', path.read_bytes())

    def test_concurrent_faults_wait_without_enqueuing_or_revealing_original_job(self):
        jobs = Analyses()
        started, release = threading.Event(), threading.Event()
        def infer(*args, **kwargs):
            started.set()
            release.wait(5)
            return '原因\n〔重点日志: L3〕'
        with patch.object(ai_provider, 'active_profile', return_value=PROFILE), \
                patch.object(ai_provider, 'complete_stream', side_effect=infer) as generate:
            original = jobs.submit('failure', FORM, self.rows(), PROFILE, 'first')
            self.assertTrue(started.wait(4))
            run = 'e'*32
            rows = self.rows(run=run)
            try:
                waiting = jobs.submit('failure', {'run_id':run}, rows, PROFILE, 'second')
                self.assertEqual(waiting['status'], 'matching')
                self.assertNotIn('id', waiting)
                self.assertIsNone(jobs.get(original['id'],'second'))
                self.assertEqual(len(jobs.jobs), 1)
                with patch('app.bootstrap.ai_jobs.analyses', jobs), \
                        patch.object(ai_precompute, 'recent_failures', return_value=[('task',run,'failure')]), \
                        patch.object(ai_evidence, 'build_evidence', return_value=rows):
                    worker = ai_precompute.Precompute()
                    worker._scan_failures(time.monotonic(), PROFILE)
                    self.assertFalse(worker.backlog.entries)
                thread = jobs.worker
            finally:
                release.set()
            thread.join(5)
            result = jobs.submit('failure', {'run_id':run}, rows, PROFILE, 'second', lookup_only=True)
            self.assertEqual(result['fault_stats']['occurrences'], 2)
            self.assertEqual(result['fault_stats']['analyses'], 1)
            self.assertNotIn('highlights', result)
            generate.assert_called_once()

    def test_high_sample_yields_before_dispatch_protection_and_leaves_launch_gate_untouched(self):
        from app.bootstrap import dispatch_control as control
        with patch.multiple(control, _sample_at=time.monotonic(), _cpu=94, _memory=45,
                            _protection_enabled=True, _high_samples=1, _blocked=False, _error=''):
            self.assertTrue(ai_provider.host_busy())
            self.assertTrue(ai_provider.host_busy(starting=False))
            self.assertFalse(control.reason({'load_protection': True}, include_interval=False))
            self.assertEqual(control._high_samples, 1)
            control._protection_enabled = False
            self.assertTrue(ai_provider.host_busy())
            self.assertFalse(ai_provider.host_busy(starting=False))

    def test_backlog_expiration_disk_failure_and_persistent_retry(self):
        key = ('task', RUN, 'failure')
        pending = FailureBacklog()
        pending.merge([key])
        pending.finish(key, 60)
        self.assertFalse(FailureBacklog().merge([]))
        with patch('time.time', return_value=time.time()+61):
            self.assertEqual(FailureBacklog().merge([]), [key])
        with patch('time.time', return_value=time.time()+8*86400):
            self.assertFalse(FailureBacklog().entries)
        with patch('os.replace', side_effect=OSError):
            pending.finish(key)
            self.assertFalse(pending.entries)
        pending.path.write_bytes(b'corrupt')
        self.assertFalse(FailureBacklog().entries)
