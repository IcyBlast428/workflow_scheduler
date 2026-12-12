"""Failure history and queued alert payloads on the disposable local database."""
import datetime as dt
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_local_integration as shared
from app import create_app
from app.bootstrap import execution, notifications, operations, storage_policy
from app.bootstrap.database import GaussDB
from app.bootstrap.history import archive_batch
from app.bootstrap.timebase import business_now


class FailureLogTailTests(unittest.TestCase):
    pid = 'log-tail-fixture'

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(operations, '_directory', self.root / 'executions'))
        storage_policy.invalidate_policy()
        self.addCleanup(storage_policy.invalidate_policy)
        with GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_job_stats(pid,task_name,sms_receiver,email_receiver) VALUES(?,?,?,?)',
                           params=(self.pid, 'fixture', 'fake-sms', 'test@example.invalid'))
        # Exercise the real database outbox without starting the sender or contacting a gateway.
        self.enterContext(patch.object(notifications, 'get_runtime_env', return_value='production'))
        self.enterContext(patch.object(notifications, 'process_batch', side_effect=AssertionError('no delivery')))

    def finished(self, **fields):
        run_id = operations.create_run(self.pid)
        changes = dict(status='failed', state=1, end_time=operations.now(), reason='任务失败')
        record = operations.update_run(run_id, **{**changes, **fields})
        return record, operations.run_path(run_id, 'log')

    def excerpts(self, run_id):
        self.assertTrue(operations.read_run(run_id)['history_saved'])
        with GaussDB() as db:
            history = db.execute_query_sql('SELECT tasklog FROM wfs_run_history WHERE id=?', params=(run_id,))
            alerts = db.execute_query_sql('SELECT channel,payload FROM wfs_notifications WHERE pid=?',
                                          params=(self.pid,))
        self.assertEqual(len(history), 1)
        self.assertEqual(len(alerts), 2)
        return history[0][0], {channel: json.loads(payload) for channel, payload in alerts}

    def previews(self, record):
        client = create_app().test_client()
        params = {'run_id': record['run_id'], 'offset': 'tail'}
        self.assertEqual(client.get('/api/taskinfo/run', query_string=params).status_code, 401)
        login = client.post('/api/user/login', json={'username': 'admin', 'password': 'test-password'})
        headers = {'X-CSRF-Token': login.json['data']['csrf_token']}
        history = client.post('/api/taskinfo/taskLogDetail', headers=headers, query_string={
            'id': record['run_id'], 'end_time': record['end_time'], 'pid': record['pid']})
        detail = client.get('/api/taskinfo/run', query_string=params)
        self.assertEqual(history.status_code, 200)
        self.assertEqual(detail.status_code, 200)
        return history.json['data'], detail.json['data']

    def test_capped_file_does_not_hide_the_redacted_error_clue_or_replace_history(self):
        record, path = self.finished(log_truncated=True, reason='Process exited with code 1.')
        original = 'PermissionError: older entry\n'
        path.write_bytes(original.encode())
        tail = b'ModuleNotFoundError: final failure\nPermissionError: password=private-value\n'
        operations.save_history(record, failure_tail=tail)
        preview, detail = self.previews(record)
        self.assertIn('ModuleNotFoundError: final failure', preview)
        self.assertNotIn('older entry', preview)
        self.assertEqual(detail['content'], original)
        evidence = detail['failure_evidence']
        self.assertEqual(evidence['category'], '依赖错误线索')
        self.assertEqual(evidence['log_clue'], 'ModuleNotFoundError: final failure')
        self.assertNotIn('private-value', repr(evidence))
        self.assertIsNone(evidence['log_offset'])
        self.assertTrue(evidence['log_available'])

    def test_failed_file_write_can_use_archived_timeout_clue_without_a_file_offset(self):
        ended = business_now() - dt.timedelta(days=120)
        record, _ = self.finished(log_error=True, status='timed_out', state=-9, reason='Task exceeded TIMEOUT_SECONDS=2.',
                                  start_time=str(ended - dt.timedelta(seconds=2)), end_time=str(ended))
        operations.save_history(record, failure_tail=b'ReadTimeout: final timeout\n')
        self.assertEqual(archive_batch(business_now() - dt.timedelta(days=90)), 1)
        preview, detail = self.previews(record)
        self.assertIn('ReadTimeout: final timeout', preview)
        self.assertTrue(detail['log_unavailable'])
        evidence = detail['failure_evidence']
        self.assertEqual(evidence['category'], '超时或资源终止')
        self.assertEqual(evidence['log_clue'], 'ReadTimeout: final timeout')
        self.assertFalse(evidence['log_available'])
        self.assertIsNone(evidence['log_offset'])

    def test_complete_file_preview_keeps_the_real_tail_and_jump_offset(self):
        record, path = self.finished()
        original = b'HEAD\n' + b'X' * 80000 + b'\n'
        path.write_bytes(original + b'FileNotFoundError: final line\n')
        operations.save_history(record)
        with patch('app.bootstrap.failure_evidence._history_clue') as lookup:
            preview, detail = self.previews(record)
        lookup.assert_not_called()
        self.assertTrue(preview.startswith('[仅显示日志末尾。]\n'))
        self.assertTrue(preview.endswith('FileNotFoundError: final line\n'))
        self.assertEqual(len(detail['content'].encode()), 64 * 1024)
        self.assertEqual(detail['failure_evidence']['log_offset'], len(original))

    def test_optional_summary_error_falls_back_to_the_original_log(self):
        record, path = self.finished(log_error=True)
        path.write_bytes(b'PermissionError: retained line\n')
        operations.save_history(record, failure_tail=b'ImportError: newer line\n')
        with patch('app.bootstrap.failure_evidence._history_clue', side_effect=RuntimeError('offline')):
            preview, detail = self.previews(record)
        self.assertIn('ImportError: newer line', preview)
        self.assertEqual(detail['failure_evidence']['log_clue'], 'PermissionError: retained line')
        self.assertEqual(detail['failure_evidence']['log_offset'], 0)

    def test_error_file_tail_survives_history_email_and_sms_limits(self):
        record, path = self.finished()
        original = ('HEAD' + 'x' * 150000 + '\n最终错误: E203').encode()
        path.write_bytes(original)
        operations.save_history(record)
        history, alerts = self.excerpts(record['run_id'])
        self.assertLess(len(history.encode()), 16 * 1024 + 200)
        self.assertEqual(len(alerts['email']['output']), 64000)
        with patch('app.common.sms.send_sms', return_value=True) as send:
            notifications._send('sms', ['test'], self.pid, alerts['sms'], 'failure')
        sms = send.call_args.args[1].split('\n', 1)[1]
        self.assertEqual(len(sms), 200)
        for text in (history, alerts['email']['output'], sms):
            self.assertTrue(text.startswith(record['reason']))
            self.assertIn('最终错误: E203', text)
            self.assertIn('incomplete', text)
            self.assertNotIn('HEAD', text)
        self.assertEqual(path.read_bytes(), original)

    def test_timeout_beyond_file_capacity_keeps_the_live_tail_only_in_excerpts(self):
        script = self.root / 'timeout.py'
        script.write_text("import time\nprint('开头' * 30000)\nprint('超时前最后一行', flush=True)\n"
                          "time.sleep(30)\n", encoding='utf-8')
        with patch.dict(os.environ, WFS_RUN_LOG_MAX_BYTES='1024'):
            self.assertEqual(execution.execute_py(script, self.pid, timeout_seconds=2), -9)
        record, = operations.list_runs(self.pid)
        self.assertTrue(record['log_truncated'])
        self.assertNotIn('超时前最后一行', repr(record))
        log = operations.run_path(record['run_id'], 'log').read_bytes()
        self.assertEqual(len(log), 1024)
        self.assertNotIn('超时前最后一行'.encode(), log)
        history, alerts = self.excerpts(record['run_id'])
        for text in (history, alerts['email']['output']):
            self.assertIn('TIMEOUT_SECONDS=2', text)
            self.assertIn('超时前最后一行', text)
            self.assertIn('incomplete', text)
            self.assertNotIn('\ufffd', text)

    def test_pipe_drains_to_bounded_tail_when_log_destination_fails(self):
        data = b'X' * 200000 + b'final error'
        pipe = io.BytesIO(data)
        flags = {'truncated': False, 'error': False}
        tail = bytearray()
        with patch.object(execution, 'run_path', side_effect=OSError('read only')), \
                self.assertLogs(execution.logger, level='ERROR'):
            execution._drain_output(pipe, tail, 'fixture', flags)
        self.assertTrue(pipe.closed)
        self.assertTrue(flags['error'])
        self.assertEqual(bytes(tail), data[-(operations.OUTPUT_LIMIT + 1):])

    def test_unreadable_file_does_not_block_failure_accounting(self):
        record, path = self.finished()
        path.mkdir()
        with self.assertLogs(operations.logger, level='WARNING'):
            operations.save_history(record)
        history, alerts = self.excerpts(record['run_id'])
        for text in (history, alerts['email']['output']):
            self.assertIn(record['reason'], text)
            self.assertIn('incomplete', text)

    def test_database_retry_seeks_the_retained_tail_and_remains_idempotent(self):
        record, path = self.finished(log_truncated=True)
        path.write_bytes(('HEAD' + '甲乙' * 20000 + '\x00最后保留的行').encode() + b'\xe6\xb1')
        with patch.object(operations, 'GaussDB', side_effect=RuntimeError('offline')), \
                self.assertLogs(operations.logger, level='ERROR'):
            operations.save_history(record, failure_tail=b'not persisted')
        self.assertFalse(operations.read_run(record['run_id'])['history_saved'])
        with patch('app.bootstrap.storage_capacity.schedule'):
            operations.maintenance()
        operations.save_history(record)
        history, alerts = self.excerpts(record['run_id'])
        for text in (history, alerts['email']['output']):
            self.assertIn('最后保留的行', text)
            self.assertIn('incomplete', text)
            self.assertNotIn('\ufffd', text)
            self.assertNotIn('not persisted', text)
            self.assertNotIn('HEAD', text)

    def test_successful_run_keeps_the_opening_context(self):
        record, path = self.finished(status='success', state=0, reason='')
        path.write_bytes(('HEAD' + '汉字' * 35000 + 'TAIL').encode())
        with patch.object(notifications, 'enqueue_result') as enqueue:
            operations.save_history(record)
        context = enqueue.call_args.args[2]
        self.assertIn('HEAD', context)
        self.assertNotIn('TAIL', context)
        self.assertNotIn('\ufffd', context)
        self.assertGreater(len(context.encode()), 60000)
