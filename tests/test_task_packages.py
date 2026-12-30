"""Package lifecycle with isolated storage, real venvs and bounded ZIP attacks."""
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

import test_local_integration  # establishes isolated authentication defaults
from app import create_app
from app.bootstrap import task_packages as packages, task_loader, core
from app.bootstrap.database import GaussDB
from app.bootstrap.schedule_config import save_schedule, load_schedule
from app.bootstrap.task_source import read_source
from app.bootstrap.operations import read_run, read_log
from app.extensions import scheduler


def archive(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as z:
        for name, content in files.items():
            z.writestr(name, content)
    return buffer.getvalue()


def remove_fixture_entry(code):
    """Simulate a missing entry even when the test runs as a non-root service account."""
    original = stat.S_IMODE(code.stat().st_mode)
    code.chmod(original | stat.S_IWUSR)
    try:
        (code / 'main.py').unlink()
    finally:
        code.chmod(original)


class PackageTests(unittest.TestCase):
    def setUp(self):
        from scripts.init_database import table_names
        with GaussDB() as db:
            db.execute_sql('TRUNCATE '+','.join(t for t in table_names() if t!='wfs_schema_version'))

        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.jobs = self.root / 'jobs'
        self.jobs.mkdir()
        self.patches = [patch.dict(os.environ, {'WFS_TASK_RELEASE_DIR': str(self.root / 'packages'),
                                               'WFS_SCHEDULER_CONTROL_URL': ''}),
                        patch.object(task_loader, 'TASK_DIR', self.jobs), patch.object(core, 'TASK_DIR', self.jobs)]
        for item in self.patches:
            item.start()
        task_loader.invalidate_task_cache()
        self.app = create_app()
        self.app.testing = True
        self.client = self.app.test_client()
        result = self.client.post('/api/user/login', json={'username': 'admin', 'password': 'test-password'})
        self.headers = {'X-CSRF-Token': result.json['data']['csrf_token']}

    def tearDown(self):
        for job in scheduler.get_jobs():
            if job.id != 'MAIN_TASK_JOB':
                scheduler.remove_job(job.id)
        for item in reversed(self.patches):
            item.stop()
        task_loader.invalidate_task_cache()
        if os.name == 'nt':
            # The Windows regression deliberately creates paths beyond MAX_PATH.
            import shutil
            temporary_root = self.root.resolve()
            temporary_root.relative_to(Path(tempfile.gettempdir()).resolve())
            def cleanup_error(function, path, error):
                if isinstance(error,PermissionError):
                    os.chmod(path,stat.S_IWRITE | stat.S_IREAD)
                    function(path)
                elif not isinstance(error, FileNotFoundError):
                    raise error
            shutil.rmtree('\\\\?\\' + str(temporary_root), onexc=cleanup_error)
        self.temp.cleanup()

    def new(self, files=None, folder='demo'):
        return packages.stage(archive(files or {'main.py': 'print("v1")\n', 'sql/query.sql': 'select 1;'}),
                              {'task_name': 'Demo', 'group_name': '包管理', 'folder_name': folder}, 'admin')

    def test_release_pages_keep_current_version_addressable_and_break_ties(self):
        original = self.new()
        pid, current = original['pid'], original['version']
        packages._write_task({**packages.task(pid), 'active_version': current})
        for n in range(1, 60):
            packages._write_release({**original, 'version': f'{n:032x}', 'created_at': '2099-01-01 00:00:00'}, insert=True)
        url = '/api/taskinfo/packages'
        first = self.client.get(url, query_string={'pid': pid}).json['data']
        self.assertEqual(first['task']['active_version'], current)
        self.assertEqual(len(first['versions']), 50)
        self.assertEqual(first['next_cursor'], f'{10:032x}')
        # A newer insertion must not shift the second page or duplicate the boundary.
        packages._write_release({**original, 'version': f'{60:032x}', 'created_at': '2099-01-01 00:00:00'}, insert=True)
        second = self.client.get(url, query_string={'pid': pid, 'before': first['next_cursor']}).json['data']
        self.assertIsNone(second['next_cursor'])
        self.assertEqual([v['version'] for v in first['versions'] + second['versions']],
                         [f'{n:032x}' for n in range(59, 0, -1)] + [current])
        self.assertEqual(self.client.get(url, query_string={'pid': pid, 'before': 'invalid'}).status_code, 400)
        self.assertEqual(self.client.get(url, query_string={'pid': pid, 'before': 'f'*32}).status_code, 409)

    def test_preview_separates_requests_from_runs_and_preserves_manual_requirements(self):
        original = self.new({'main.py': 'pass', 'requirements.txt': 'some-pkg>=1\n'})
        pid = original['pid']
        packages._write_release({**original, 'requirements_source': 'manual', 'requirements': ['Some_Pkg==2', 'extra==1']})
        packages._write_task({**packages.task(pid), 'active_version': original['version']})
        new = packages.stage(archive({'main.py':'pass', 'requirements.txt':'some-pkg>=2'}), {'pid': pid}, 'admin')
        with GaussDB() as db:
            for i, status in enumerate(['pending', 'pending', 'dispatching', 'accepted']):
                db.execute_sql('INSERT INTO wfs_state_admission_work_requests(id,pid,kind,status,payload) VALUES(?,?,?,?,?)',
                               params=(str(i), pid, 'scheduled', status, '{}'))
            for i, status in enumerate(['running', 'queued', 'success']):
                db.execute_sql('INSERT INTO wfs_state_journal_journal(run_id,pid,status,created_at,payload) VALUES(?,?,?,?,?)',
                               params=(str(i), pid, status, original['created_at'], '{}'))
        info = packages.preview(pid, new['version'])['preflight']
        self.assertEqual(info['execution_counts'], dict(pending=2, dispatching=1, queued=1, running=1))
        self.assertEqual(info['dependency_origin'], dict(source='file', requirements=['some-pkg>=2']))
        self.assertEqual(info['previous_additions'], ['extra==1'])
        self.assertEqual(packages.release(pid, new['version'])['requirements'], ['some-pkg>=2'])
        self.assertEqual(packages.task(pid)['active_version'], original['version'])
        with patch.object(packages, '_execution_impact', side_effect=AssertionError):
            self.assertIn('diff', packages.preview(pid, new['version'], 'main.py'))

    def ready(self, data):
        packages.prepare(data['pid'], data['version'], data['main_file'])
        # Windows ensurepip and antivirus scans can exceed 30 seconds.
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            result = packages.release(data['pid'], data['version'])
            if result['status'] != 'preparing':
                self.assertEqual(result['status'], 'ready', result['message'])
                return result
            time.sleep(.05)
        self.fail('dependency preparation timed out')

    def activate(self, data, rollback=False):
        return packages.publish(data['pid'], data['version'], packages.task(data['pid'])['revision'], 'admin', rollback)

    def test_direct_database_driver_is_rejected_before_environment_preparation(self):
        with self.assertRaisesRegex(packages.PackageError, 'helper.py:1.*NewDB'):
            self.new({'main.py': 'import helper', 'helper.py': 'import pymysql'})
        valid = self.new({'main.py': 'from app.common.database import NewDB\nprint("not executed")'})
        self.assertTrue(valid['database_access']['passed'])
        self.assertEqual(valid['database_access']['entry'], 'NewDB')

    def test_offline_description_after_publish_remains_editable_across_releases(self):
        from app.bootstrap import ai_archive, ai_jobs, ai_precompute, ai_provider

        v1 = self.ready(self.new({'main.py': 'print("first")', 'README.md': '随包文档'}))
        pid = self.activate(v1)['pid']

        def description():
            detail = self.client.get('/api/taskinfo/detail', query_string={'pid': pid, 'section': 'summary'})
            self.assertEqual(detail.status_code, 200)
            return detail.json['data']['task_description']

        self.assertEqual(description()['source'], 'readme')
        settings = ai_provider.public(ai_provider.saved())
        settings.update(enabled=True, precompute=True)
        ai_provider.save(settings)
        analyses = self.enterContext(patch.object(ai_jobs, 'analyses', ai_jobs.Analyses()))
        text = '任务读取输入并输出处理结果。'

        def infer(_profile, _messages, on_text):
            on_text(text)
            return text

        # 仅替换模型传输；使用实际发布、目录发现、源码分析、推理队列、加密归档、数据库和 HTTP 路由。
        self.enterContext(patch.object(ai_provider, 'complete_stream', side_effect=infer))
        worker = ai_precompute.Precompute()
        worker.tick()
        _, candidate, fingerprint = worker.pending
        self.assertEqual(candidate, (pid, (v1['version'], 'main.py'), 'description'))
        thread = analyses.worker
        if thread:
            thread.join(5)
        self.assertEqual(ai_archive.load(fingerprint)['answer'], text)
        worker.tick()
        thread = analyses.worker
        if thread:
            thread.join(5)
        generated = description()
        self.assertEqual((generated['source'], generated['text'], generated['initial_pending']), ('ai', text, False))
        edited = self.client.post('/api/taskinfo/description', headers=self.headers,
                                  json=dict(pid=pid, code_version=v1['version'], revision=generated['revision'],
                                            text='运维人员补充说明'))
        self.assertEqual(edited.status_code, 200)
        v2 = self.ready(packages.stage(archive({'main.py': 'print("second")', 'README.md': '新版文档'}),
                                       {'pid': pid}, 'admin'))
        self.activate(v2)
        latest = description()
        self.assertEqual((latest['source'], latest['text'], latest['code_version']),
                         ('manual', '运维人员补充说明', v2['version']))
        self.assertFalse(latest['initial_pending'])

    def test_multifile_publish_diff_rollback_delete_restore_and_execution_pin(self):
        v1 = self.ready(self.new({'main.py': 'from helper import value\nprint(value)\n', 'helper.py': 'value="v1"\n', 'sql/query.sql': 'select 1;'}))
        current = self.activate(v1)
        pid = current['pid']
        with patch.object(task_loader, 'list_python_entry_files', side_effect=AssertionError('scanned task directory')):
            spec1 = task_loader.discover_task_specs()[0]
        self.assertEqual(spec1['pid'], pid)
        self.assertEqual(spec1['main_file_options'], ['helper.py', 'main.py'])
        save_schedule(pid, {'schedule_type': 'every_hour', 'main_file': 'main.py', 'enabled': True})
        core.aps_start(task_pid=pid)
        before_config = load_schedule(pid)
        self.assertEqual(packages.overview(pid)['task']['task_name'],before_config['task_name'])
        v2 = self.ready(packages.stage(archive({'main.py': 'from helper import value\nprint(value)\n', 'helper.py': 'value="v2"\n', 'README.md': 'version two'}), {'pid': pid}, 'admin'))
        preview = packages.preview(pid, v2['version'], 'helper.py')
        self.assertEqual({c['kind'] for c in preview['changes']}, {'added','modified','deleted'})
        self.assertIn('+value="v2"', preview['diff'])
        self.activate(v2)
        spec2 = task_loader.discover_task_specs()[0]
        self.assertNotEqual(spec1['main_file_path'], spec2['main_file_path'])
        self.assertEqual(before_config['version'], load_schedule(pid)['version'])
        self.assertIn(v2['version'], scheduler.get_job(pid).args[0])
        # Execution queued before activation retains the complete old module tree.
        self.assertEqual(core.execute_py(spec1['main_file_path'], pid, python_executable=spec1['python_executable']), 0)
        from app.bootstrap.operations import list_runs
        run = list_runs(pid)[0]
        self.assertEqual(run['code_version']['task_release'], v1['version'])
        self.assertIn('v1', read_log(run['run_id'])['content'])
        self.activate(v1, rollback=True)
        self.assertIn(v1['version'], scheduler.get_job(pid).args[0])
        self.assertEqual(before_config['version'], load_schedule(pid)['version'])
        with patch('app.bootstrap.task_source.TASK_DIR', self.jobs):
            self.assertIn('value="v1"', read_source(task_loader.discover_task_specs()[0], 'helper.py')['content'])
        recycled = packages.recycle(pid, packages.task(pid)['revision'], 'admin')
        self.assertIsNone(scheduler.get_job(pid))
        self.assertFalse(task_loader.discover_task_specs())
        with self.assertRaises(ValueError):
            core.call_task_once(pid)
        core.aps_start()
        with GaussDB() as db:
            self.assertTrue(db.execute_query_sql('SELECT pid FROM wfs_job_stats WHERE pid=?', params=(pid,)))
        packages.recycle(pid, recycled['revision'], 'admin', restore=True)
        self.assertFalse(load_schedule(pid)['form']['enabled'])
        self.assertTrue(task_loader.discover_task_specs())
        self.assertIsNone(scheduler.get_job(pid))
        self.assertTrue(read_run(run['run_id']))

    def test_gitlab_delete_with_missing_code_and_statistics_preserves_history(self):
        version = self.ready(self.new())
        current = self.activate(version)
        pid = current['pid']
        save_schedule(pid, {'schedule_type': 'every_hour', 'main_file': 'main.py', 'enabled': True})
        core.aps_start(task_pid=pid)
        with GaussDB() as db:
            previous = db.execute_query_sql('SELECT version FROM wfs_task_config WHERE pid=?', params=(pid,))[0][0]
            db.execute_sql('DELETE FROM wfs_job_stats WHERE pid=?', params=(pid,))
        code = packages.release_dir(pid, version['version']) / 'code'
        remove_fixture_entry(code)
        task_loader.invalidate_task_cache()
        self.assertIn('MAIN_FILE does not exist', task_loader.discover_task_specs()[0]['error'])
        candidate = {'kind': 'delete', 'pid': pid, 'revision': current['revision'], 'sha': 'a'*40}
        with patch('app.bootstrap.gitlab_tasks._candidate', return_value=candidate), \
             patch('app.bootstrap.gitlab_updates.configuration', return_value={}), \
             patch('app.bootstrap.gitlab_updates.Client'), patch('app.bootstrap.gitlab_tasks._target'):
            response = self.client.post('/api/taskinfo/packages/gitlab',
                json={'action': 'delete', 'id': 'confirmed-remote-deletion'}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertTrue(packages.task(pid)['deleted_at'])
        self.assertIsNone(scheduler.get_job(pid))
        self.assertFalse(task_loader.discover_task_specs())
        self.assertTrue((code/'sql/query.sql').is_file())
        self.assertEqual(packages.release(pid, version['version'])['version'], version['version'])
        with GaussDB() as db:
            row = db.execute_query_sql('SELECT enabled,version,schedule_json FROM wfs_task_config WHERE pid=?', params=(pid,))[0]
            self.assertEqual(row[0], 'false')
            self.assertEqual(row[1], previous + 1)
            self.assertFalse(json.loads(row[2])['enabled'])
            self.assertTrue(db.execute_query_sql('SELECT version FROM wfs_config_versions WHERE pid=? AND version=?', params=(pid, row[1])))

    def test_recycle_without_saved_schedule_does_not_create_one(self):
        staged = self.new()
        pid = staged['pid']
        packages.recycle(pid, packages.task(pid)['revision'], 'admin')
        self.assertTrue(packages.task(pid)['deleted_at'])
        with GaussDB() as db:
            self.assertFalse(db.execute_query_sql('SELECT pid FROM wfs_task_config WHERE pid=?', params=(pid,)))

    def test_reject_unsafe_packages_without_registry_side_effects(self):
        bad = [archive({'../escaped.py': 'print(1)'}), archive({'/tmp/escaped.py': 'print(1)'}),
               archive({'Main.py':'print(1)','main.py':'print(2)'}), archive({'main.py':'invalid syntax ?'}),
               archive({'main.py':'print(1)','requirements.txt':'-e https://example.com'}),
               archive({'main.py':'print(1)','.env':'SECRET=hidden'}), archive({'con.py':'print(1)'})]
        buff = io.BytesIO()
        with zipfile.ZipFile(buff, 'w') as z:
            info = zipfile.ZipInfo('main.py'); info.create_system = 3; info.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(info, '/etc/passwd')
        bad.append(buff.getvalue())
        for blob in bad:
            with self.subTest(blob=blob[:8]), self.assertRaises(packages.PackageError):
                packages.stage(blob, {'task_name':'Bad','group_name':'examples','folder_name':'bad'}, 'admin')
        with patch.dict(os.environ, {'WFS_PACKAGE_EXPANDED_MB':'0'}), self.assertRaises(packages.PackageError):
            self.new()
        self.assertEqual(packages.registry(), {})
        self.assertFalse((self.root/'escaped.py').exists())

    def test_nested_entry_is_preserved_when_updating_a_package(self):
        files = {'src/main.py': 'print("nested")\n', 'src/helper.py': 'value=1\n'}
        first = packages.stage(archive(files), {'task_name': 'Nested', 'group_name': 'examples',
                                'folder_name': 'nested', 'main_file': 'src/main.py'}, 'admin')
        self.assertEqual(first['main_file'], 'src/main.py')
        self.assertEqual({item['path'] for item in first['manifest']}, set(files))
        self.activate(self.ready(first))
        second = packages.stage(archive(files), {'pid': first['pid']}, 'admin')
        self.assertEqual(second['main_file'], 'src/main.py')
        wrapped = self.new({'export/main.py': 'print("wrapped")\n', 'export/helper.py': 'value=1\n'})
        self.assertEqual(wrapped['main_file'], 'main.py')

    def test_conflicts_scheduler_failure_and_restart_recovery(self):
        v1 = self.ready(self.new())
        self.activate(v1)
        pid = v1['pid']
        save_schedule(pid, {'schedule_type':'every_hour','main_file':'main.py','enabled':True})
        core.aps_start(task_pid=pid)
        v2 = self.ready(packages.stage(archive({'main.py':'print("v2")'}), {'pid':pid}, 'admin'))
        v3 = self.ready(packages.stage(archive({'main.py':'print("v3")'}), {'pid':pid}, 'admin'))
        original = core.aps_start
        calls = []
        def fail_once(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError('injected scheduler rejection')
            return original(*args, **kwargs)
        with patch.object(core, 'aps_start', fail_once), self.assertRaises(packages.PackageError):
            self.activate(v2)
        self.assertEqual(packages.task(pid)['active_version'], v1['version'])
        self.assertIn(v1['version'], scheduler.get_job(pid).args[0])
        # The failed candidate can be retried while the current code is unchanged.
        self.activate(v2)
        # Another candidate based on v1 cannot silently replace the new v2.
        with self.assertRaises(packages.PackageError) as conflict:
            self.activate(v3)
        self.assertEqual(conflict.exception.status,409)
        previous = packages.task(pid)
        pending = {**previous, 'active_version':v2['version'], 'pending':{'previous':previous,'version':v2['version']}}
        packages._write_task(pending, previous['revision'])
        packages.recover()
        self.assertEqual(packages.task(pid)['active_version'],v2['version'])
        self.assertNotIn('pending',packages.task(pid))


    def test_directory_scan_stays_disabled_and_import_is_an_unknown_action(self):
        with patch.object(task_loader, 'iter_task_directories', side_effect=AssertionError('Runtime directory scan')):
            task_loader.invalidate_task_cache()
            self.assertEqual(task_loader.discover_task_specs(), [])
        response = self.client.post('/api/taskinfo/packages/action', headers=self.headers,
                                    json={'action': 'import', 'pid': 'old_task'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json['message'], '无效操作。')
        self.assertEqual(packages.registry(), {})


    def test_offline_dependency_failure_cannot_publish(self):
        data = self.new({'main.py':'print(1)','requirements.txt':'nonexistent_wfs_package==1.0.0'})
        packages.prepare(data['pid'],data['version'])
        # Match ready(): Windows ensurepip/antivirus may take more than 30 seconds.
        deadline = time.monotonic()+90
        while packages.release(data['pid'],data['version'])['status'] == 'preparing' and time.monotonic()<deadline:
            time.sleep(.05)
        self.assertEqual(packages.release(data['pid'],data['version'])['status'],'failed')
        with self.assertRaises(packages.PackageError):
            self.activate(data)
        self.assertFalse(task_loader.discover_task_specs())

    def test_retry_clears_interrupted_installation_metadata(self):
        data = self.new({'main.py': 'print("stdlib")'})
        root = packages.release_dir(data['pid'], data['version'])
        data.update(status='failed', dependency_bundle_sha256='stale', shared_sdk_package='old',
                    installed_dependencies=[{'name': 'stale', 'version': '1'}], python='old/bin/python')
        packages._write_release(data)
        for filename in ('dependency-bundle.json', 'dependencies.lock.txt', 'dependencies.requested.txt'):
            (root / filename).write_text('old failed attempt', encoding='utf-8')
        ready = self.ready(data)
        self.assertNotIn('dependency_bundle_sha256', ready)
        self.assertNotIn('installed_dependencies', ready)
        self.assertNotIn('shared_sdk_package', ready)
        self.assertFalse((root / 'dependency-bundle.json').exists())
        self.assertEqual(json.loads((root / '.release.json').read_text())['dependency_bundle_sha256'], 'stdlib')

    def test_legacy_empty_environment_rebuilds_with_auto_dependencies_and_git_identity(self):
        data = self.new({'main.py': 'import requests\nimport pandas'})
        data.update(status='applied', requirements=[], task_name='原邮件任务',
                    git_source=dict(project_key='project', path='app/jobs/mailPush/mail', sha='a' * 40,
                                    fingerprint='original', group_name='mailPush', folder_name='mail'))
        data.pop('requirements_source')
        data.pop('dependency_report')
        packages._write_release(data)
        record = packages.task(data['pid'])
        record = packages._write_task({**record, 'active_version': data['version']}, expected=record['revision'])
        rebuilt = packages.rebuild(data['pid'], data['version'], record['revision'], 'admin')
        self.assertEqual(rebuilt['requirements'], ['pandas', 'requests'])
        self.assertEqual(rebuilt['requirements_source'], 'auto')
        self.assertEqual(rebuilt['git_source'], data['git_source'])
        self.assertEqual(rebuilt['task_name'], '原邮件任务')
        self.assertEqual(rebuilt['checksum'], data['checksum'])
        self.assertEqual(packages.task(data['pid'])['active_version'], data['version'])
        self.assertEqual(packages.release(data['pid'], data['version']), data)

    def test_bundled_offline_wheel_is_installed_in_version_environment(self):
        wheel_files = {
            'package_demo/__init__.py': 'value="OFFLINE_WHEEL_OK"\n',
            'package_demo-1.0.0.dist-info/METADATA': 'Metadata-Version: 2.1\nName: package-demo\nVersion: 1.0.0\n',
            'package_demo-1.0.0.dist-info/WHEEL': 'Wheel-Version: 1.0\nGenerator: acceptance\nRoot-Is-Purelib: true\nTag: py3-none-any\n',
        }
        record = 'package_demo-1.0.0.dist-info/RECORD'
        wheel_files[record] = ''.join(name + ',,\n' for name in [*wheel_files,record])
        data = self.ready(self.new({'main.py':'from package_demo import value\nprint(value)\n',
                                    'requirements.txt':'package-demo==1.0.0\n',
                                    'wheels/package_demo-1.0.0-py3-none-any.whl':archive(wheel_files)}))
        self.activate(data)
        spec = task_loader.discover_task_specs()[0]
        self.assertEqual(core.execute_py(spec['main_file_path'],spec['pid'],python_executable=spec['python_executable']),0)
        from app.bootstrap.operations import list_runs
        self.assertIn('OFFLINE_WHEEL_OK', read_log(list_runs(spec['pid'])[0]['run_id'])['content'])

    @unittest.skipUnless(os.name == 'nt', 'Windows extended paths')
    def test_windows_deep_release_path_can_prepare_and_execute(self):
        deep = self.root / ('nested-' + 'x'*90) / 'packages'
        with patch.dict(os.environ, {'WFS_TASK_RELEASE_DIR':str(deep)}):
            data = self.ready(self.new())
            self.assertTrue(str(packages.storage_root()).startswith('\\\\?\\'))
            self.activate(data)
            spec = task_loader.discover_task_specs()[0]
            self.assertEqual(core.execute_py(spec['main_file_path'], spec['pid'],
                                            python_executable=spec['python_executable']), 0)

    def test_removed_upload_preserves_csrf_permissions_download_and_proxy(self):
        base = '/api/taskinfo/packages'
        response = self.client.post(base+'/upload', data={'package':(io.BytesIO(archive({'main.py':'print(1)'})),'demo.zip')})
        self.assertEqual(response.status_code,403)
        response = self.client.post(base+'/upload', headers=self.headers, data={'package':(io.BytesIO(archive({'main.py':'print(1)'})),'demo.zip'),
                                    'task_name':'Demo','group_name':'examples','folder_name':'api'})
        self.assertEqual(response.status_code,404,response.json)
        self.assertEqual(response.json['message'], 'api not found')
        data = self.new(folder='api')
        download = self.client.get(base+'/download',query_string={'pid':data['pid'],'version':data['version']})
        self.assertEqual(download.status_code,200)
        self.assertIn('main.py',zipfile.ZipFile(io.BytesIO(download.data)).namelist())
        from app.bootstrap.permissions import allowed
        self.assertFalse(allowed(base+'/upload','POST','operator'))
        self.assertFalse(allowed(base+'/action','POST','viewer'))
        self.assertFalse(allowed(base,'GET','viewer'))
        with patch('app.api.task.views._scheduler_control_enabled',return_value=True), patch('app.api.task_packages.requests.request') as proxy:
            proxy.return_value.headers = {'Content-Type':'application/json'}
            proxy.return_value.json.return_value = {'code':20000,'data':{}}
            proxy.return_value.status_code = 200
            response = self.client.post(base+'/gitlab',headers=self.headers,json={'action':'stage','id':'candidate'})
            self.assertEqual(response.status_code,200)
            self.assertEqual(proxy.call_args.kwargs['json'], {'action':'stage','id':'candidate'})
            self.assertEqual(proxy.call_args.kwargs['headers']['X-CSRF-Token'],self.headers['X-CSRF-Token'])


if __name__ == '__main__':
    unittest.main()
