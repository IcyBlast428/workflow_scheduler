from contextlib import ExitStack
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from flask import Flask, g
from app.api import operations
from app.api.task import views
from app.bootstrap import execution_requests, task_packages, task_schema


class ReviewFollowupTests(unittest.TestCase):
    def test_historical_entry_and_parameters_survive_current_policy_changes(self):
        entry_bytes = b"print('previous release')\n"
        version = 'a' * 32
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'code').mkdir()
            entry = root / 'code' / 'alternate.py'
            entry.write_bytes(entry_bytes)
            (root / 'python').touch()
            record = {
                'pid': 'report', 'source': 'trial', 'status': 'success',
                'start_time': '2026-11-20 09:00:00',
                'business_date': '2026-11-19', 'parameters': {'region': 'HK'},
                'test_connections': {'orders': 'orders_test'},
                'code_version': {'task_release': version, 'entry': entry.name,
                                 'entry_sha256': hashlib.sha256(entry_bytes).hexdigest()},
            }
            with ExitStack() as stack:
                stack.enter_context(patch('app.bootstrap.operations.read_run', return_value=record))
                stack.enter_context(patch.object(task_packages, 'task', return_value={}))
                stack.enter_context(patch.object(task_packages, 'release_dir', return_value=root))
                stack.enter_context(patch.object(task_packages, 'release', return_value={
                    'status': 'applied', 'main_file': 'main.py', 'python': 'python'}))
                stack.enter_context(patch('app.bootstrap.connection_settings.business_profile',
                                          return_value={'enabled': True}))
                policy = stack.enter_context(patch.object(execution_requests, 'load', return_value={
                    'idempotent': True, 'parameters': {'region': 'NEW'},
                    'test_connections': {'orders': 'other_test'},
                }))
                context = execution_requests.replay_context('b' * 32)
                self.assertEqual(context['parameters'], {'region': 'HK'})
                self.assertEqual(context['business_date'], '2026-11-19')
                self.assertEqual(context['test_connections'], {'orders': 'orders_test'})
                self.assertEqual(context['original_source'], 'trial')
                self.assertEqual(context['entry'], 'alternate.py')
                policy.return_value = {'idempotent': False}
                with self.assertRaisesRegex(ValueError, '安全重复'):
                    execution_requests.replay_context('b' * 32)
                policy.return_value = {'idempotent': True}
                entry.write_bytes(b"print('changed')\n")
                with self.assertRaisesRegex(ValueError, '校验'):
                    execution_requests.replay_context('b' * 32)
                del record['test_connections']
                with self.assertRaisesRegex(ValueError, '连接映射'):
                    execution_requests.replay_context('b' * 32)

    def test_zip_download_preserves_digest_and_rejects_modified_members(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'code').mkdir()
            path = root / 'code' / 'main.py'
            contents = b'print(1)\n'
            path.write_bytes(contents)
            manifest = [{'path': path.name, 'sha256': hashlib.sha256(contents).hexdigest()}]
            with patch.object(task_packages, 'release', return_value={'manifest': manifest}), \
                    patch.object(task_packages, 'release_dir', return_value=root):
                with task_packages.download('task', 'b' * 32) as result, zipfile.ZipFile(result) as archive:
                    self.assertEqual(archive.read(path.name), contents)
                path.write_bytes(b'print(2)\n')
                with self.assertRaises(task_packages.PackageError) as error:
                    task_packages.download('task', 'b' * 32)
                self.assertEqual(error.exception.status, 409)

    def test_list_reads_page_metadata_only_after_static_and_live_filters(self):
        specs = [{'pid': 'job-' + str(i), 'group_name': 'wanted', 'task_name': 'daily'} for i in range(1000)]
        specs.append({'pid': 'other', 'group_name': 'other', 'task_name': 'daily'})
        live = {'tasks': [{'id': spec['pid'], 'state': 'true', 'pending': True} for spec in specs]}
        expected = tuple('job-' + str(i) for i in range(10, 20))
        app = Flask(__name__)
        with app.test_request_context('/?status=active&taskgroup=wanted&currentPage=2'), \
                patch.object(views, '_shared_runtime', return_value=live), \
                patch.object(views, 'discover_task_specs', return_value=specs), \
                patch.object(views, '_load_job_stats', return_value={}) as stats, \
                patch.object(task_schema, 'tags_all', return_value={}) as tags, \
                patch.object(views, 'GaussDB') as db:
            db.return_value.__enter__.return_value.execute_query_sql.return_value = []
            result = views.State().get()['data']
            self.assertEqual(result['total'], 1000)
            self.assertEqual(tuple(row['id'] for row in result['items']), expected)
            stats.assert_called_once_with(pids=expected)
            tags.assert_called_once_with(expected)

    def test_invalid_task_summary_does_not_resolve_runnable_schedule(self):
        app = Flask(__name__)
        spec = {'pid': 'broken', 'task_name': 'Broken', 'error': 'entry missing'}
        with app.test_request_context('/?pid=broken&section=summary'), \
                patch.object(operations, '_forward'), \
                patch.object(operations, 'discover_task_specs', return_value=[spec]), \
                patch.object(operations, 'read_source', return_value={'kind': 'text', 'content': 'README'}), \
                patch.object(operations, 'list_runs', return_value=[]) as runs, \
                patch.object(operations, 'describe_schedule', return_value={}), \
                patch.object(operations, 'load_schedule') as runnable, \
                patch.object(operations, 'GaussDB') as db:
            operations._forward.return_value = None
            db.return_value.__enter__.return_value.execute_query_sql.return_value = []
            g.identity = {'role': 'admin'}
            result = operations.task_detail()['data']
            self.assertEqual(result['configuration_error'], 'entry missing')
            self.assertNotIn('versions', result)
            self.assertNotIn('audit', result)
            runs.assert_called_once_with('broken', limit=8)
            runnable.assert_not_called()
