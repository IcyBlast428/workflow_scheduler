"""Example downloads use disposable settings and never contact a GitLab server."""
import io
import unittest
from unittest.mock import patch
import zipfile

import test_local_integration as fixture
from app.bootstrap import gitlab_updates as updates, task_packages as packages


URL = '/api/taskinfo/packages/example'
TARGET = dict(root='app/jobs', group='经营报表', folder='daily_日报-1')
HEADER = 'X-WFS-Task-Starter'


class StarterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.LocalIntegrationTests.setUpClass()
        cls.app = fixture.LocalIntegrationTests.app

    def setUp(self):
        self.client = self.app.test_client()
        login = self.client.post('/api/user/login', json={'username': 'admin', 'password': 'test-password'})
        self.assertEqual(login.status_code, 200)
        remote = self.enterContext(patch.object(updates, 'Client'))
        self.addCleanup(remote.assert_not_called)

    def configure(self, roots, bindings=()):
        updates.save_configuration(dict(revision=0, url='https://gitlab.example.invalid', project='team/repo',
                                        task_roots=roots, tasks=list(bindings)))

    def assert_rejected(self, query, status=400):
        response = self.client.get(URL, query_string=query)
        self.assertEqual(response.status_code, status)
        self.assertTrue(response.is_json)
        self.assertTrue(response.json['message'])
        self.assertNotIn(HEADER, response.headers)

    def test_all_examples_preserve_their_files_and_legacy_layout(self):
        original = packages.registry()
        prefix = 'app/jobs/经营报表/daily_日报-1/'
        for kind in ('outputs', 'nested', 'report_flow', 'database_transaction', 'retry_once',
                     'business_backfill', 'queue_observer', 'business_connection'):
            with self.subTest(kind=kind):
                legacy = self.client.get(URL, query_string={'kind': kind})
                starter = self.client.get(URL, query_string=dict(TARGET, kind=kind))
                self.assertEqual(starter.status_code, 200)
                self.assertEqual(starter.mimetype, 'application/zip')
                self.assertEqual(starter.headers[HEADER], '1')
                self.assertNotIn(HEADER, legacy.headers)
                self.assertIn(f'{kind}-task-example.zip', starter.headers['Content-Disposition'])
                with zipfile.ZipFile(io.BytesIO(legacy.data)) as before, zipfile.ZipFile(io.BytesIO(starter.data)) as after:
                    self.assertIn('main.py', before.namelist())
                    self.assertEqual(after.namelist(), [prefix + name for name in before.namelist()])
                    for name in before.namelist():
                        self.assertNotIn('.wfs-task.json', name)
                        self.assertNotIn('__pycache__', name)
                        self.assertEqual(after.read(prefix + name), before.read(name))
        self.assertEqual(packages.registry(), original)
        self.assertEqual(updates.configuration(), updates.DEFAULTS)

    def test_template_download_clamps_timestamps_before_zip_epoch(self):
        with patch.object(zipfile, 'time') as clock:
            clock.localtime.return_value = (1979, 12, 31, 16, 0, 0)
            response = self.client.get(URL, query_string=dict(TARGET, kind='nested'))
        self.assertEqual(response.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
            entry = archive.getinfo('app/jobs/经营报表/daily_日报-1/main.py')
            self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0))
            self.assertTrue(archive.read(entry))

    def test_only_the_saved_exact_root_is_accepted(self):
        self.configure(['业务目录/作业'])
        for root in ('app/jobs', '业务目录', '业务目录/作业/', '业务目录/作业/其他'):
            self.assert_rejected(dict(TARGET, root=root))
        response = self.client.get(URL, query_string=dict(TARGET, root='业务目录/作业'))
        with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
            self.assertIn('业务目录/作业/经营报表/daily_日报-1/main.py', archive.namelist())
        with patch.object(updates, 'configuration', side_effect=updates.GitLabError('配置暂时不可用', 503)):
            self.assert_rejected(TARGET, 503)
            self.assertEqual(self.client.get(URL).status_code, 200)

    def test_partial_duplicate_and_unsafe_directories_are_not_downloads(self):
        for key in TARGET:
            self.assert_rejected({k: v for k, v in TARGET.items() if k != key})
            self.assert_rejected(dict(TARGET, **{key: '  '}))
            self.assert_rejected([*TARGET.items(), (key, 'other')])
        for bad in ('..', '.git', '/tmp', 'x/y', 'x\\y', 'x:y', '_local', 'a' * 81, 'NUL', 'com1'):
            with self.subTest(bad=bad):
                self.assert_rejected(dict(TARGET, group=bad))
                self.assert_rejected(dict(TARGET, folder=bad))
        self.assert_rejected(dict(TARGET, kind='../../unknown'), 404)

    def test_saved_root_must_also_be_safe_for_extraction_and_fit_every_gitlab_path(self):
        # GitLab settings can legitimately include names unsuitable for cross-platform extraction.
        for root in ('app/.GIT', 'GIT~1/hooks', 'app/.g\u200bit', 'app/.env.local', 'app/aux.txt',
                     'app/dir.', 'app/bad*folder', '/tmp', 'app/../jobs', 'C:/jobs', 'app//jobs',
                     'a/' * 240 + 'jobs', 'a' * 238 + '/' + 'b' * 236):
            with self.subTest(root=root), patch.object(updates, 'configuration', return_value=dict(task_roots=[root], tasks=[])):
                self.assert_rejected(dict(TARGET, root=root, kind='nested'))

    def test_explicit_bindings_nested_roots_and_reserved_task_locations(self):
        self.configure(['app/jobs', 'app/jobs/nested', 'app/jobs/team/other/resources'],
                       [{'pid':'owner', 'path':'app/jobs/team/bound'}])
        self.assert_rejected(dict(TARGET, group='team', folder='bound'), 409)
        self.assert_rejected(dict(TARGET, group='nested'), 409)
        self.assert_rejected(dict(TARGET, group='team', folder='other'), 409)
        self.assertEqual(self.client.get(URL, query_string=dict(TARGET, root='app/jobs/nested')).status_code, 200)
        self.assertEqual(self.client.get(URL, query_string=dict(TARGET, group='team', folder='bound2')).status_code, 200)
        for deleted in (None, '2026-10-01'):
            owner = dict(group_name=TARGET['group'], folder_name=TARGET['folder'].upper(), deleted_at=deleted)
            with patch.object(packages, 'registry', return_value={'owner': owner}):
                self.assert_rejected(TARGET, 409)

    def test_publisher_grant_cannot_authorize_custom_archive(self):
        self.assertEqual(self.app.test_client().get(URL, query_string=TARGET).status_code, 401)
        user = dict(username='maintainer', role='maintainer', enabled=True)
        access = dict(tasks=['granted'], capabilities=['publish'])
        with patch('app.bootstrap.permissions.user_record', return_value=user), \
                patch('app.bootstrap.task_access.configuration', return_value=access):
            self.assertEqual(self.client.get(URL, query_string={'pid': 'granted'}).status_code, 200)
            self.assert_rejected(dict(TARGET, pid='granted'), 403)

    def test_forwarder_preserves_the_marker_only_when_provided_by_scheduler(self):
        with patch('app.api.task.views._scheduler_control_enabled', return_value=True), \
                patch('app.api.task_packages.requests.request') as proxy:
            remote = proxy.return_value
            remote.headers = {'Content-Type': 'application/zip', HEADER: '1'}
            remote.status_code = 200
            remote.iter_content.return_value = [b'zip']
            response = self.client.get(URL, query_string=TARGET)
            self.assertEqual(response.data, b'zip')
            self.assertEqual(response.headers[HEADER], '1')
            self.assertEqual(dict(proxy.call_args.kwargs['params']), TARGET)
            response.close()
            self.assertNotIn(HEADER, self.client.get(URL).headers)
            remote.headers.pop(HEADER)
            self.assertNotIn(HEADER, self.client.get(URL, query_string=TARGET).headers)
