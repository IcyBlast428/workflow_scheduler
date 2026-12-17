import json
import unittest
from unittest.mock import patch

from app.bootstrap import ai_code_review as reviews
from app.bootstrap import ai_provider


def block(path='main.py', batch=0, first=10, hidden=()):
    lines = ['for row in rows:', '    cursor.execute(sql, row)', '    checked += 1']
    return dict(batch=batch, file=path, start_line=first, end_line=first + 2, lines=lines,
                hidden_lines=list(hidden), sha256='a' * 64)


def finding(**changes):
    return dict(dict(block=1, start_line=11, end_line=11, anchor='cursor.execute', priority='high',
                     title='合并逐行写入', detail='每行都需要一次数据库往返。', suggestion='使用分批写入并比较相同批次的耗时。'),
                **changes)


META = dict(source_version=['release-1', 'main.py'],
            coverage=dict(files_total=3, files_reviewed=2, files_partial=0, files_skipped=1,
                          files_excluded=0, partial=True, files=[]))


class CodeReviewTests(unittest.TestCase):
    def test_inkling_quick_review_is_optional_and_limited_to_review_requests(self):
        profile = dict(model='Inkling-2', disable_thinking=False, timeout=600)
        with patch.object(ai_provider, 'complete_stream', return_value='{"findings":[]}') as call, \
                patch.object(ai_provider, 'inkling_review_token', return_value=123) as token:
            for enabled in (True, False):
                reviews.review(dict(profile, inkling_fast_review=enabled), [META, block()], lambda *args: None)
                config, prompt, _ = call.call_args.args
                self.assertEqual(config['timeout'], 120)
                self.assertEqual(prompt[0]['content'], reviews._COMPACT_PROMPT if enabled else reviews._PROMPT)
                body = ai_provider._body(config, prompt, True)
                self.assertEqual('thinking_budget_tokens' in body, enabled)
                self.assertEqual(body.get('logit_bias'), {'123': -100} if enabled else None)
            token.assert_called_once()
        self.assertFalse(profile['disable_thinking'])

    def setUp(self):
        self.enterContext(patch.object(ai_provider, 'review_window', return_value=(8192, 'reported')))
        self.enterContext(patch.object(reviews, 'MAX_SOURCE_BYTES_PER_CALL', 180))

    def test_reviews_numbered_batches_serially_and_only_returns_confirmed_locations(self):
        calls = []
        progress = []

        def complete(_profile, messages, on_text, *, max_tokens):
            self.assertEqual(max_tokens, 1800)
            payload = json.loads(messages[1]['content'])
            self.assertEqual(len(payload['blocks']), 1)
            src = payload['blocks'][0]
            self.assertIn('11:     cursor.execute(sql, row)', src['code'])
            self.assertNotIn('14:', src['code'])
            calls.append(src['file'])
            on_text('model transport fragment')
            note = finding(priority='high' if src['file'] == 'lib/new.py' else 'low')
            return '```json\n' + json.dumps({'findings': [note, note]}) + '\n```'

        with patch.object(ai_provider, 'complete_stream', side_effect=complete):
            evidence = [META, block(), block('lib/new.py', batch=1)]
            answer, report = reviews.review({'review_output_tokens': 1800}, evidence,
                                            lambda *args: progress.append(args))
        self.assertEqual(calls, ['main.py', 'lib/new.py'])
        self.assertEqual([args[:2] for args in progress], [(0, 2), (1, 2), (2, 2)])
        preview = progress[1][2]
        self.assertEqual([f['path'] for f in preview['findings']], ['main.py'])
        self.assertNotIn('coverage', preview)
        self.assertEqual([n['path'] for n in report['findings']], ['lib/new.py', 'main.py'])
        self.assertEqual(report['budget']['output_tokens'], 1800)
        self.assertEqual(report['release'], 'release-1')
        self.assertEqual(report['entry'], 'main.py')
        self.assertEqual(report['findings'][0]['sha256'], 'a' * 64)
        self.assertTrue(report['coverage']['partial'])
        self.assertNotIn('cursor.execute', str(report))
        self.assertNotIn('model transport fragment', answer)
        self.assertNotIn('anchor', str(report))

    def test_budget_includes_escaped_source_unicode_prompt_entry_and_output(self):
        entry = '目录/' * 5 + 'main.py'
        text = ['打印("行\\t")' * 8 for _ in range(20)]
        sample = dict(block(), file=entry, lines=text, end_line=29)
        overhead = sum(len(m['content'].encode()) for m in reviews._messages([], entry))
        output_tokens = 2400
        window = overhead + reviews.CHAT_RESERVE + output_tokens + 980
        with patch.object(reviews, 'MAX_SOURCE_BYTES_PER_CALL', 16384), \
                patch.object(ai_provider, 'review_window', return_value=(window, 'configured')):
            batches, _, budget, prompt = reviews._plan({'review_output_tokens': output_tokens}, [META, sample], entry)
            self.assertGreater(len(batches), 1)
            self.assertEqual(budget['source_budget_bytes'], 980)
            self.assertEqual(prompt, reviews._PROMPT)
            self.assertEqual([n for group in batches for b in group for n in range(b['start_line'], b['end_line']+1)],
                             list(range(10, 30)))
            for group in batches:
                cost = sum(len(m['content'].encode()) for m in reviews._messages(group, entry, prompt))
                self.assertLessEqual(cost + reviews.CHAT_RESERVE + output_tokens, window)
        with patch.object(ai_provider, 'review_window', return_value=(1024, 'reported')), \
                patch.object(ai_provider, 'complete_stream') as inference, self.assertRaises(ai_provider.ProviderError):
            reviews.review({}, [META, sample], lambda *args: None)
        inference.assert_not_called()

    def test_default_budget_leaves_room_for_source_in_fallback_window(self):
        with patch.object(ai_provider, 'review_window', return_value=(4096, 'fallback')), \
                patch.object(reviews, 'MAX_SOURCE_BYTES_PER_CALL', 16384):
            batches, _, budget, prompt = reviews._plan({}, [META, block()], 'main.py')
        self.assertEqual(budget['output_tokens'], 1600)
        self.assertGreater(budget['source_budget_bytes'], 700)
        self.assertEqual(prompt, reviews._COMPACT_PROMPT)
        self.assertEqual(batches[0][0]['lines'], block()['lines'])

    def test_batch_ceiling_adjusts_per_file_coverage_and_bounds_cpu_timeout(self):
        with patch.object(reviews, 'MAX_BATCHES', 1), \
                patch.object(ai_provider, 'complete_stream', return_value='{"findings":[]}') as inference:
            _, report = reviews.review({'timeout':300}, [META, block(), block('other.py')], lambda *args: None)
        self.assertEqual(inference.call_args.args[0]['timeout'], reviews.CPU_TIMEOUT)
        counts = report['coverage']
        self.assertEqual((counts['files_reviewed'], counts['files_partial'], counts['files_skipped']), (1, 0, 2))

    def test_invalid_anchors_ranges_and_shapes_never_become_markers(self):
        invalid = [finding(block=4), finding(start_line=9), finding(start_line=True),
                   finding(end_line=14), finding(end_line=12), finding(anchor='wrong_call'),
                   finding(anchor='c'), finding(anchor='cu'), finding(anchor='()'),
                   finding(priority={}), finding(title=''), finding(detail=['text'])]
        with patch.object(ai_provider, 'complete_stream', return_value=json.dumps({'findings': invalid[:6]})):
            with self.assertRaisesRegex(ai_provider.ProviderError, '匹配'):
                reviews.review({}, [META, block(hidden=[12])], lambda *_: None)
        with patch.object(ai_provider, 'complete_stream',
                          return_value=json.dumps({'findings': [finding(), *invalid[6:]]})):
            summary, report = reviews.review({}, [META, block()], lambda *_: None)
        self.assertEqual(len(report['findings']), 1)
        self.assertIn('6 条未能核对', summary)

    def test_loop_range_can_anchor_to_the_exact_operation_inside_it(self):
        with patch.object(ai_provider, 'complete_stream', return_value=json.dumps({
                'findings': [finding(start_line=10, end_line=11, anchor='cursor.execute')]})):
            _, report = reviews.review({}, [META, block()], lambda *_: None)
        self.assertEqual((report['findings'][0]['start_line'], report['findings'][0]['end_line']), (10, 11))

    def test_malformed_output_and_disconnect_cannot_return_completed_review(self):
        for malformed in ('{"findings":[', '[]', '{}', 'response: {"findings":[]}'):
            with self.subTest(malformed=malformed), patch.object(ai_provider, 'complete_stream', return_value=malformed):
                with self.assertRaises(ai_provider.ProviderError):
                    reviews.review({}, [META, block()], lambda *_: None)
        progress = []
        with patch.object(ai_provider, 'complete_stream',
                          side_effect=['{"findings":[]}', ai_provider.ProviderError('连接中断')]):
            with self.assertRaisesRegex(ai_provider.ProviderError, '连接中断'):
                reviews.review({}, [META, block(), block('next.py', 1)], lambda n, t: progress.append((n, t)))
        self.assertEqual(progress, [(0, 2), (1, 2)])

    def test_truncation_explains_the_review_budget_and_available_scope(self):
        for scope, offer_file in (({}, True), ({'file': 'main.py'}, False)):
            with self.subTest(scope=scope), \
                    patch.object(ai_provider, 'complete_stream', side_effect=ai_provider.OutputLimitError(1600)), \
                    self.assertRaisesRegex(ai_provider.ProviderError, '代码审阅输出上限（1600 tokens）') as error:
                reviews.review({}, [dict(META, **scope), block()], lambda *_: None)
            self.assertEqual('选择单个文件' in str(error.exception), offer_file)

    def test_valid_clean_decision_and_no_source_are_distinct(self):
        with patch.object(ai_provider, 'complete_stream', return_value='{"findings":[]}') as client:
            clean, report = reviews.review({}, [dict(META, file='main.py'), block()], lambda *_: None)
            empty, _ = reviews.review({}, [META], lambda *_: None)
        self.assertIn('未发现', clean)
        self.assertIn('没有可供审阅', empty)
        self.assertEqual(report['findings'], [])
        self.assertEqual(report['file'], 'main.py')
        self.assertEqual(client.call_count, 1)

    def test_bounded_findings_prioritize_verified_notes_and_legacy_entry(self):
        notes = [finding(title='一', priority='low'), finding(title='二', priority='medium'),
                 finding(title='三', priority='high')]
        evidence = [dict(META, source_version=None, entry='legacy.py')]
        evidence.extend(block(f'file_{i}.py', batch=i) for i in range(8))
        with patch.object(ai_provider, 'complete_stream', return_value=json.dumps({'findings': notes})):
            summary, report = reviews.review({}, evidence, lambda *_: None)
        self.assertEqual(report['entry'], 'legacy.py')
        self.assertEqual(report['release'], '')
        self.assertEqual(len(report['findings']), 12)
        self.assertEqual([f['priority'] for f in report['findings']], ['high'] * 8 + ['medium'] * 4)
        self.assertIn('12 条建议因数量上限', summary)
