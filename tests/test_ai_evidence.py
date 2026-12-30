import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.bootstrap import ai_evidence as ai
from app.bootstrap.ai_prompts import messages


ADMIN = {'role': 'admin', 'username': 'admin'}
VIEWER = {'role': 'viewer', 'username': 'reader'}
RUN = 'f' * 32


class EvidenceTests(unittest.TestCase):
    def test_shared_log_excerpt_matches_byte_offset_and_omits_credentials(self):
        content = ('启动任务\n' * 12 + 'dsn=postgresql://user:secret@server/db\n'
                   'Traceback (most recent call last):\n  File "main.py", line 17\n'
                   'TimeoutError: connection timed out\n')
        page = dict(record={'status': 'failed', 'reason': 'password=xsecret', 'arguments': 'private-input',
                            'log_truncated': True}, log_size=81920, start_offset=640,
                    log_unavailable=False, content=content)
        with patch('app.bootstrap.operations.read_log', return_value=page):
            sources = ai.build_evidence('failure', {'run_id': RUN}, VIEWER)
        serialized = json.dumps(sources, ensure_ascii=False)
        self.assertIn('TimeoutError', serialized)
        self.assertIn('后续输出已丢弃', serialized)
        for secret in ('user:secret', 'xsecret', 'private-input'):
            self.assertNotIn(secret, serialized)
        excerpts = [r for r in sources if 'offset' in r]
        self.assertTrue(excerpts)
        self.assertIn(content.encode()[excerpts[0]['offset']-640:].decode().splitlines()[0], excerpts[0]['text'])

    def test_failure_selection_maps_only_rendered_complete_lines_to_utf8_ranges(self):
        first = '半行\r\n开始执行🙂\r\n'
        location = '  File "main.py", line 8'
        error = 'RuntimeError: 演示异常'
        content = f'{first}{location}\r\n{error}\r\npassword=fake-secret\r\n'
        start = 137
        page = dict(record={'status': 'failed'}, log_size=start + len(content.encode()),
                    start_offset=start, next_offset=start + len(content.encode()), log_unavailable=False, content=content)
        with patch('app.bootstrap.operations.read_log', return_value=page):
            evidence = ai.build_evidence('failure', {'run_id': RUN}, VIEWER)
        prompt = messages('failure', {'run_id': RUN}, evidence)[1]['content']
        self.assertNotIn('fake-secret', prompt)
        self.assertNotIn('log_candidates', prompt)

        answer, highlights = ai.failure_response('已定位。\n〔重点日志：[L4]，L3、L4,L999,L5,L1〕', evidence)
        self.assertEqual(answer, '已定位。')
        location_start = start + len(first.encode())
        error_start = location_start + len((location + '\r\n').encode())
        self.assertEqual(highlights, [{'start': location_start, 'end': location_start + len(location.encode())},
                                      {'start': error_start, 'end': error_start + len(error.encode())}])

    def test_failure_selection_cannot_mark_clipped_or_invalid_log_text(self):
        for content in ('RuntimeError: ' + 'x' * 1400 + '\n', 'RuntimeError: \ufffd\n'):
            with self.subTest(content_length=len(content)), patch('app.bootstrap.operations.read_log', return_value=dict(
                    record={'status': 'failed'}, log_size=len(content.encode()), start_offset=0,
                    log_unavailable=False, content=content)):
                evidence = ai.build_evidence('failure', {'run_id': RUN}, VIEWER)
                self.assertEqual(ai.failure_response('正文\n〔重点日志: L1〕', evidence), ('正文', []))
                self.assertEqual(ai.failure_response('正文\n〔重点日志: L1', evidence), ('正文', []))
                self.assertEqual(ai.failure_response('普通诊断正文', evidence), ('普通诊断正文', []))

    def test_access_matches_description_and_release_pages_before_reading_files(self):
        for kind in ('description', 'release', 'optimization'):
            with self.assertRaises(ai.EvidenceError) as err:
                ai.build_evidence(kind, {'pid': 'task', 'version': RUN}, VIEWER)
            self.assertEqual(err.exception.status, 403)
        with patch('app.bootstrap.task_access.for_task', return_value=['view_code']):
            identity = {'role': 'maintainer', 'username': 'author'}
            with self.assertRaises(ai.EvidenceError):
                ai.authorize('description', {'pid': 'task'}, identity)
            ai.authorize('optimization', {'pid': 'task'}, identity)
            with self.assertRaises(ai.EvidenceError):
                ai.authorize('release', {'pid': 'task', 'version': RUN}, identity)
        with self.assertRaises(ai.EvidenceError):
            ai.authorize('docs', {'question': 'NewDB'}, VIEWER)

    def test_description_reads_operations_without_literal_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            task = root / 'jobs' / 'example'
            task.mkdir(parents=True)
            (task / 'main.py').write_text('def job():\n    print("private-literal")\njob()\n', encoding='utf-8')
            spec = dict(pid='flow-test', main_file='main.py', task_dir=task)
            with patch('app.bootstrap.task_source.TASK_DIR', root), \
                    patch('app.bootstrap.task_loader.discover_task_specs', return_value=[spec]):
                rows = ai.build_evidence('description', {'pid': spec['pid']}, ADMIN)
        self.assertTrue(any(r['label'] == 'main.py' and 'print' in r['text'] for r in rows))
        self.assertNotIn('private-literal', repr(rows))

    def test_description_uses_safe_readme_and_nested_local_modules_without_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            task = root / 'group' / 'task'
            (task / 'pkg').mkdir(parents=True)
            (task / 'main.py').write_text('from pkg import helper\nraise AssertionError("never-execute")\n')
            (task / 'pkg/__init__.py').write_text('')
            (task / 'pkg/helper.py').write_text('def summarize():\n    """Aggregate daily sales."""\n    pass\n')
            (task / 'README.md').write_text('Daily store report\npassword=sample-private-value')
            spec = dict(pid='sales', task_name='sales', main_file='main.py', task_dir=task)
            with patch('app.bootstrap.task_source.TASK_DIR', root), \
                    patch('app.bootstrap.task_loader.discover_task_specs', return_value=[spec]):
                rows = ai.build_evidence('description', {'pid': 'sales'}, ADMIN)
            content = repr(rows)
            self.assertIn('Daily store report', content)
            self.assertIn('Aggregate daily sales', content)
            self.assertNotIn('sample-private-value', content)
            self.assertNotIn('never-execute', content)

    def test_release_only_uses_selected_changes_no_private_files(self):
        def release(pid, version):
            return dict(version=version, main_file='main.py', manifest=[
                {'path': n, 'sha256': version, 'size': 75} for n in ('main.py', 'secrets.py', '.env')])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for version, code in [('a' * 32, 'write_old()'), (RUN, 'write_new()')]:
                (root / version / 'code').mkdir(parents=True)
                (root / version / 'code/main.py').write_text(code + '\npassword = "do-not-send"', encoding='utf-8')
            with patch('app.bootstrap.version_registry.task', return_value={'active_version': 'a' * 32}), \
                    patch('app.bootstrap.version_registry.release', side_effect=release), \
                    patch('app.bootstrap.release_files.release_dir', side_effect=lambda pid, v: root / v):
                rows = ai.build_evidence('release', {'pid': 'task', 'version': RUN}, ADMIN)
        self.assertIn('write_new', rows[1]['text'])
        self.assertEqual(rows[1]['path'], 'main.py')
        for omitted in ('secrets.py', '.env', 'do-not-send'):
            self.assertNotIn(omitted, repr(rows))

    def test_optimization_reports_source_location_without_literal_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            task = root / 'jobs' / 'example'
            task.mkdir(parents=True)
            (task / 'main.py').write_text('for row in rows:\n    cursor.execute("private-sql")\n')
            spec = dict(pid='demo', main_file='main.py', task_dir=task, task_release='v1')
            with patch('app.bootstrap.task_source.TASK_DIR', root), \
                    patch('app.bootstrap.task_loader.discover_task_specs', return_value=[spec]):
                rows = ai.build_evidence('optimization', {'pid': 'demo'}, ADMIN)
                self.assertEqual(rows[0]['source_version'], ai.quick_lookup_evidence('optimization', {'pid':'demo'})[0]['source_version'])
        match = next(r for r in rows[1:] if r['start_line'] <= 2 <= r['end_line'])
        self.assertEqual(match['file'], 'main.py')
        self.assertIn('cursor.execute', match['lines'][2 - match['start_line']])
        self.assertNotIn('private-sql', repr(rows))

    def test_scoped_optimization_lists_and_reads_only_the_exact_selected_source(self):
        from app.bootstrap import ai_optimization
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            task = root / 'jobs' / 'scoped'
            (task / 'lib').mkdir(parents=True)
            (task / 'main.py').write_text('run_other()\n', encoding='utf-8')
            (task / 'lib/Helper.py').write_text('process_batch()\n', encoding='utf-8')
            (task / 'lib/secret.py').write_text('hidden_config()\n', encoding='utf-8')
            (task / 'resource.json').write_text('{}\n', encoding='utf-8')
            spec = dict(pid='scoped', main_file='main.py', task_dir=task, task_release='v1')
            form = {'pid': 'scoped', 'file': 'lib/Helper.py'}
            with patch('app.bootstrap.task_source.TASK_DIR', root), \
                    patch('app.bootstrap.task_loader.discover_task_specs', return_value=[spec]), \
                    patch.object(ai_optimization, 'read_source', wraps=ai_optimization.read_source) as read:
                self.assertEqual(ai.optimization_files({'pid': 'scoped'}, ADMIN),
                                 {'files': ['main.py', 'lib/Helper.py'], 'truncated': False})
                self.assertEqual(ai.quick_lookup_evidence('optimization', form), [{'source_version': ['v1', 'main.py']}])
                read.assert_not_called()
                evidence = ai.build_evidence('optimization', form, ADMIN)
                read.assert_called_once_with(spec, 'lib/Helper.py')
                for path, status in [('lib/helper.py', 404), ('missing.py', 404), ('../main.py', 400),
                                     ('/main.py', 400), ('lib/secret.py', 400), ('resource.json', 400)]:
                    with self.subTest(path=path), self.assertRaises(ai.EvidenceError) as error:
                        ai.build_evidence('optimization', {**form, 'file': path}, ADMIN)
                    self.assertEqual(error.exception.status, status)
                with self.assertRaises(ai.EvidenceError) as error:
                    ai.optimization_files({'pid': 'scoped'}, VIEWER)
                self.assertEqual(error.exception.status, 403)
        self.assertEqual(evidence[0]['file'], 'lib/Helper.py')
        self.assertEqual(evidence[0]['coverage']['files_total'], 1)
        self.assertEqual(evidence[0]['coverage']['files_reviewed'], 1)
        self.assertEqual([block['file'] for block in evidence[1:]], ['lib/Helper.py'])

    def test_matrix_respects_category_and_uses_only_recorded_signatures(self):
        def task(group, pid, run_id):
            r = dict(time='12:00', run_id=run_id, status='failed', query_end='2026-11-29 12:00:00')
            return dict(group=group, name=pid, pid=pid, records=[r])
        snapshot = dict(tasks=[task('A', 'visible', RUN), task('B', 'another', 'a' * 32)])
        with patch('app.bootstrap.recent_execution_matrix.cached_snapshot', return_value=snapshot), \
                patch.object(ai, '_recent_signatures', return_value={RUN: '缺少 Python 模块'}) as reasons:
            rows = ai.build_evidence('matrix', {'limit': 10, 'category': 'A'}, VIEWER)
        reasons.assert_called_once_with([RUN])
        self.assertEqual(rows[1]['run_id'], RUN)
        self.assertIn('缺少 Python 模块', rows[1]['label'])
        self.assertNotIn('another', repr(rows))

    def test_docs_retrieval_limits_and_bounded_prompt(self):
        rows = ai.build_evidence('docs', {'question': '业务数据库 NewDB 如何授权？'}, ADMIN)
        self.assertTrue(any(r['path'] in ('docs/database-usage.md', 'docs/business-database-connections.md') for r in rows))
        with self.assertRaises(ai.EvidenceError):
            ai.authorize('docs', {'question': 'x' * 501}, ADMIN)
        with self.assertRaises(ai.EvidenceError):
            ai._docs({'question': 'qxxxxuncorrelated'})
        rows = ai._bound([ai._source('重复列', '汉字' * 6000) for _ in range(30)])
        text = ''.join(r[k] for r in rows for k in ('label', 'text'))
        self.assertLessEqual(len(text), 4000)
        self.assertLessEqual(len(text.encode()), 9000)
        self.assertIn('省略', text)
