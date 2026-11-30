"""First publication, read-only defaults and concurrent edits to task documentation."""

from concurrent.futures import ThreadPoolExecutor
import unittest

from werkzeug.security import generate_password_hash

import test_local_integration  # disposable published task fixtures
from app import create_app
from app.bootstrap import task_access, task_description, task_packages
from app.bootstrap.database import GaussDB
from app.bootstrap.schedule_config import load_schedule, save_schedule
from app.bootstrap.task_loader import discover_task_specs


class TaskDescriptionTests(unittest.TestCase):
    pid = 'testJob__test_job1'

    def spec(self):
        return next(item for item in discover_task_specs() if item['pid'] == self.pid)

    def test_new_task_fills_once_and_authored_edits_survive_package_writes(self):
        spec = self.spec()
        version = spec['task_release']
        stale_package = task_packages.task(self.pid)
        self.assertTrue(task_description.needs_initial(spec))
        self.assertFalse(task_description.apply_initial(self.pid, 'stale-release', 'main.py', 'old'))
        self.assertFalse(task_description.apply_initial(self.pid, version, 'old.py', 'old'))
        self.assertTrue(task_description.apply_initial(self.pid, version, 'main.py', 'AI 说明'))
        self.assertFalse(task_description.apply_initial(self.pid, version, 'main.py', '重复生成'))
        generated = task_description.describe(self.spec(), ['publish'])
        self.assertEqual((generated['source'], generated['text']), ('ai', 'AI 说明'))
        task_description.save_manual(self.pid, version, generated['revision'], '人工修订')
        self.assertEqual(task_packages.task(self.pid)['revision'], stale_package['revision'])
        task_packages._write_task(stale_package, expected=stale_package['revision'])
        self.assertEqual(task_description.describe(self.spec(), [])['text'], '人工修订')
        self.assertEqual(load_schedule(self.pid)['form']['version'], 0)

    def test_existing_task_and_legacy_schedule_description(self):
        record = task_packages.task(self.pid)
        record.pop('generate_initial_description')
        task_packages._write_task(record, expected=record['revision'])
        self.assertFalse(task_description.needs_initial(self.spec()))
        self.assertFalse(task_description.apply_initial(self.pid, record['active_version'], 'main.py', '旧任务'))
        form = {'schedule_type': 'every_hour', 'enabled': False, 'main_file': 'main.py'}
        initial = save_schedule(self.pid, {**form, 'description': '以前编写的说明'})
        save_schedule(self.pid, {**form, 'version': initial['version']})
        legacy = task_description.describe(self.spec(), ['schedule'])
        self.assertEqual((legacy['source'], legacy['text']), ('manual', '以前编写的说明'))
        task_description.save_manual(self.pid, record['active_version'], legacy['revision'], '')
        cleared = task_description.describe(self.spec(), [])
        self.assertEqual((cleared['source'], cleared['text']), ('manual', ''))
        self.assertFalse(cleared['initial_pending'])

    def test_legacy_note_written_during_inference_wins(self):
        spec = self.spec()
        self.assertTrue(task_description.needs_initial(spec))
        save_schedule(self.pid, dict(schedule_type='every_hour', enabled=False, main_file='main.py',
                                     description='已写好说明'))
        self.assertFalse(task_description.apply_initial(self.pid, spec['task_release'], 'main.py', '已生成'))
        self.assertFalse(task_description.needs_initial(self.spec()))
        self.assertEqual(task_description.describe(self.spec(), [])['text'], '已写好说明')

    def test_concurrent_edit_checks_and_late_generation(self):
        version = self.spec()['task_release']

        def edit(text):
            try:
                return task_description.save_manual(self.pid, version, 0, text)['text']
            except task_packages.PackageError as exc:
                return exc.status

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(edit, ['一', '二']))
        self.assertIn(409, results)
        saved = task_description.describe(self.spec(), [])
        self.assertEqual(saved['revision'], 1)
        self.assertIn(saved['text'], results)
        self.assertFalse(task_description.apply_initial(self.pid, version, 'main.py', '推理完成得晚'))

    def test_read_and_edit_permissions_are_task_scoped(self):
        app = create_app()
        client = app.test_client()
        with GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_users(username,password_hash,role,enabled) VALUES(?,?,?,1)',
                           params=('editor', generate_password_hash('test-password'), 'maintainer'))
        task_access.save('editor', dict(revision=0, tasks=[self.pid], capabilities=['schedule']), 'admin')
        login = client.post('/api/user/login', json=dict(username='editor', password='test-password'))
        headers = {'X-CSRF-Token': login.json['data']['csrf_token']}
        endpoint = '/api/taskinfo/description'
        desc = client.get(endpoint, query_string={'pid': self.pid}).json['data']
        self.assertTrue(desc['can_edit'])
        form = dict(pid=self.pid, code_version=desc['code_version'], revision=desc['revision'], text='人工说明')
        saved = client.post(endpoint, headers=headers, json=form)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(client.post(endpoint, headers=headers, json=form).status_code, 409)
        detail = client.get('/api/taskinfo/detail', query_string={'pid': self.pid, 'section': 'summary'})
        self.assertEqual(detail.json['data']['task_description'], saved.json['data'])
        other = 'testJob__test_job2'
        self.assertFalse(client.get(endpoint, query_string={'pid': other}).json['data']['can_edit'])
        self.assertEqual(client.post(endpoint, query_string={'pid': self.pid}, headers=headers,
                                     json={**form, 'pid': other}).status_code, 403)
