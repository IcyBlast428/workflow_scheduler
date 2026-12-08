"""Failure evidence is optional, bounded, and available without a model."""
import unittest
from unittest.mock import patch

from app.bootstrap import failure_evidence as evidence


RUN = 'a' * 32
REFERENCE = 'b' * 32
VERSION = {'task_release': 'v1', 'entry': 'main.py'}


def page(status='failed', reason='', content='', **extra):
    result = {'record': {'run_id': RUN, 'pid': 'test-task', 'status': status, 'reason': reason,
                         'source': 'manual', 'start_time': '2026-12-08 16:00:00', 'code_version': VERSION},
              'content': content, 'log_unavailable': False, 'start_offset': 0, 'has_more': False}
    result.update(extra)
    return result


class FailureEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('app.bootstrap.snapshot_cache.cached', side_effect=lambda key, ttl, factory: factory()))

    def test_success_and_live_records_do_not_read_extra_evidence(self):
        with patch('app.bootstrap.operations.list_runs', side_effect=AssertionError('unexpected lookup')):
            self.assertIsNone(evidence.failure_evidence(page('success'), 'tail'))
            self.assertIsNone(evidence.failure_evidence(page('running'), 'tail'))

    def test_status_overrides_log_guesses_and_redacts_sensitive_text(self):
        source = page('timed_out', 'Task exceeded TIMEOUT_SECONDS=5.\npassword=keep-me-private',
                      'Bearer fake-private-token\nPermissionError: connection to https://user:pass@example.net')
        with patch('app.bootstrap.operations.list_runs', return_value=[]), \
                patch('app.bootstrap.operations.read_log', side_effect=AssertionError('tail already loaded')):
            result = evidence.failure_evidence(source, 'tail')
        self.assertEqual(result['category'], '超时或资源终止')
        self.assertIn('TIMEOUT_SECONDS=5', result['reason'])
        self.assertIn('PermissionError', result['log_clue'])
        for value in ('keep-me-private', 'fake-private-token', 'user:pass'):
            self.assertNotIn(value, repr(result))

    def test_log_clue_is_selected_from_tail_even_when_browsing_earlier_page(self):
        tail = page(reason='Process exited with code 1.', content='ModuleNotFoundError: No module named toml\n')
        old = page(reason='Process exited with code 1.', content='PermissionError: old error\n', has_more=True)
        with patch('app.bootstrap.operations.list_runs', return_value=[]), \
                patch('app.bootstrap.operations.read_log', return_value=tail) as read:
            result = evidence.failure_evidence(old, '0')
        read.assert_called_once_with(RUN, 'tail')
        self.assertEqual(result['category'], '依赖错误线索')
        self.assertIn('ModuleNotFoundError', result['log_clue'])

    def test_jump_uses_utf8_byte_offset_of_the_latest_surviving_clue(self):
        prefix = '执行开始\nModuleNotFoundError: first clue\npassword=masked-value\n'
        log = page(content=prefix + 'PermissionError: latest clue\n', start_offset=113)
        with patch('app.bootstrap.operations.list_runs', return_value=[]):
            result = evidence.failure_evidence(log, 'tail')
        self.assertEqual(result['log_clue'], 'PermissionError: latest clue')
        self.assertEqual(result['log_offset'], 113 + len(prefix.encode('utf-8')))
        self.assertNotIn('masked-value', repr(result))

    def test_only_a_completed_prior_success_on_the_same_version_and_entry_is_linked(self):
        old = {'run_id': REFERENCE, 'pid': 'test-task', 'status': 'success', 'source': 'scheduled',
               'code_version': VERSION, 'end_time': '2026-12-08 10:00:00'}
        candidates = [
            {**old, 'run_id': 'c' * 32, 'end_time': '2026-12-08 18:00:00'},
            {**old, 'run_id': 'c' * 32, 'end_time': '2026-12-08 15:30:00', 'source': 'trial'},
            {**old, 'run_id': 'c' * 32, 'end_time': '2026-12-08 15:30:00', 'code_version': {**VERSION, 'entry': 'other.py'}},
            {**old, 'run_id': 'c' * 32, 'end_time': '2026-12-08 15:40:00', 'code_version': {**VERSION, 'task_release': 'v2'}},
            {**old, 'run_id': 'c' * 32, 'end_time': '2026-12-08 15:30:00', 'pid': 'other-task'},
            {**old, 'run_id': 'c' * 32, 'end_time': '2026-12-08 09:00:00'},
            old,
        ]
        with patch('app.bootstrap.operations.list_runs', return_value=candidates) as read:
            result = evidence.failure_evidence(page(), 'tail')
        read.assert_called_once_with('test-task', limit=40)
        self.assertEqual(result['previous_success'], {'run_id': REFERENCE, 'end_time': '2026-12-08 10:00:00'})
        self.assertEqual(result['changes'], {'run_id': 'c' * 32, 'end_time': '2026-12-08 15:40:00', 'config_known': False,
                                            'items': [{'label': '代码版本', 'before': 'v2', 'after': 'v1'}]})

    def test_alternate_revision_comparison_requires_two_recorded_values(self):
        prior = {'run_id': REFERENCE, 'pid': 'test-task', 'status': 'success', 'source': 'manual',
                 'code_version': VERSION, 'end_time': '2026-12-08 10:00:00', 'schedule_revision': 3}
        current = page()
        current['record']['schedule_revision'] = 5
        with patch('app.bootstrap.operations.list_runs', return_value=[None, {**prior, 'code_version': 0}, prior]):
            result = evidence.failure_evidence(current, 'tail')
        self.assertEqual(result['previous_success']['run_id'], REFERENCE)
        self.assertTrue(result['changes']['config_known'])
        self.assertEqual(result['changes']['items'], [{'label': '调度配置版本', 'before': '3', 'after': '5'}])

    def test_invalid_legacy_version_omits_comparison_but_keeps_failure(self):
        source = page('interrupted', '执行未完成')
        source['record']['code_version'] = False
        with patch('app.bootstrap.operations.list_runs', return_value=[None, {'end_time': 'malformed'}]):
            result = evidence.failure_evidence(source, 'tail')
        self.assertEqual(result['category'], '执行中断')
        self.assertIsNone(result['previous_success'])
        self.assertNotIn('changes', result)

    def test_unavailable_history_and_log_keep_recorded_evidence(self):
        with patch('app.bootstrap.operations.list_runs', side_effect=OSError('history temporarily unavailable')):
            result = evidence.failure_evidence(page('missed', '窗口已过', log_unavailable=True), 'tail')
        self.assertEqual(result['category'], '错过调度窗口')
        self.assertEqual(result['reason'], '窗口已过')
        self.assertFalse(result['log_available'])
        self.assertIsNone(result['previous_success'])


class FailureEvidenceRouteTests(unittest.TestCase):
    def test_failure_card_and_original_log_on_the_authorized_execution_route(self):
        from app import create_app
        from app.bootstrap.operations import create_run, run_path, update_run

        app = create_app()
        app.testing = True
        client = app.test_client()
        run_id = create_run('failure-evidence-fixture')
        original = b'original line\nModuleNotFoundError: No module named example\n'
        update_run(run_id, status='failed', reason='Process exited with code 1.')
        run_path(run_id, 'log').write_bytes(original)

        params = {'run_id': run_id, 'offset': 'tail'}
        self.assertEqual(client.get('/api/taskinfo/run', query_string=params).status_code, 401)
        client.post('/api/user/login', json={'username': 'admin', 'password': 'test-password'})
        response = client.get('/api/taskinfo/run', query_string=params)
        self.assertEqual(response.status_code, 200)
        result = response.json['data']
        self.assertEqual(result['failure_evidence']['category'], '依赖错误线索')
        self.assertEqual(result['content'], original.decode())
        with patch('app.bootstrap.failure_evidence.failure_evidence', side_effect=ValueError('bad legacy evidence')):
            response = client.get('/api/taskinfo/run', query_string=params)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['data']['content'], original.decode())
        self.assertEqual(client.get('/api/taskinfo/run-download', query_string={'run_id': run_id}).status_code, 404)
