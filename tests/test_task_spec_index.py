"""The dispatch lookup must share discovery, but never copy unrelated task data."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_local_integration
from app.bootstrap import admission, core, task_loader
from app.bootstrap.running_state import ManualSubmissions


class TaskSpecIndexTests(unittest.TestCase):
    def setUp(self):
        task_loader.invalidate_task_cache()
        self.addCleanup(task_loader.invalidate_task_cache)

    def test_list_and_lookup_share_one_snapshot_but_return_independent_copies(self):
        specs = [{'pid': 'b', 'schedule_form': {'tags': ['original']}}, {'pid': 'a'}]
        with patch.object(task_loader, '_discover_task_specs', return_value=specs) as discover:
            item = task_loader.get_task_spec('b')
            item['schedule_form']['tags'].append('edited')
            rows = task_loader.discover_task_specs()
            self.assertEqual(rows[0]['schedule_form']['tags'], ['original'])
            rows[0]['schedule_form']['tags'].clear()
            rows.reverse()
            self.assertEqual(task_loader.get_task_spec('b')['schedule_form']['tags'], ['original'])
            self.assertEqual([row['pid'] for row in task_loader.discover_task_specs()], ['b', 'a'])
            self.assertIsNone(task_loader.get_task_spec('missing'))
            discover.assert_called_once()

    def test_short_dispatch_ttl_and_explicit_invalidation_also_refresh_the_list(self):
        snapshots = [[{'pid': 'old'}], [{'pid': 'new'}], []]
        with (patch.object(task_loader, '_discover_task_specs', side_effect=snapshots) as discover,
              patch.object(task_loader, 'time') as clock):
            clock.monotonic.return_value = 10
            task_loader.discover_task_specs(max_age=30)
            clock.monotonic.return_value = 12
            self.assertIsNotNone(task_loader.get_task_spec('old'))
            clock.monotonic.return_value = 13
            self.assertIsNone(task_loader.get_task_spec('old'))
            self.assertEqual(task_loader.discover_task_specs(max_age=30), [{'pid': 'new'}])
            task_loader.invalidate_task_cache()
            self.assertIsNone(task_loader.get_task_spec('new'))
            self.assertEqual(task_loader.discover_task_specs(), [])
            self.assertEqual(discover.call_count, 3)

    def test_duplicate_pid_remains_invalid_in_dispatch_and_in_every_list_row(self):
        specs = [{'pid': 'duplicate', 'dir_name': name} for name in ('first', 'second')]
        with (patch.object(task_loader, '_discover_task_specs', return_value=specs),
              patch.object(admission, 'ensure_open'), patch.object(core.runnings, 'claim') as claim):
            with self.assertRaisesRegex(ValueError, 'duplicate PID found in first, second'):
                core.call_task_once('duplicate')
            claim.assert_not_called()
            rows = task_loader.discover_task_specs()
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertEqual(row['error'], 'duplicate PID found in first, second')

    def test_dispatch_only_copies_its_target_and_still_rejects_obsolete_plans(self):
        class Unrelated:
            def __deepcopy__(self, memo):
                raise AssertionError('Dispatch copied an unrelated task')

        specs = [{'pid': 'other', 'config_record': Unrelated()},
                 {'pid': 'paused', 'schedule_enabled': False},
                 {'pid': 'changed', 'schedule_enabled': True, 'config_record': {'version': 2}}]
        context = {'source': 'scheduled', 'schedule_revision': 1}
        with (patch.object(task_loader, '_discover_task_specs', return_value=specs),
              patch.object(admission, 'ensure_open'), patch.object(core.runnings, 'claim') as claim):
            for pid, reason in [('paused', '停用'), ('changed', '配置已改变'), ('gone', '已删除')]:
                with self.subTest(pid=pid), self.assertRaisesRegex(admission.PlanCancelled, reason):
                    core.call_task_once(pid, context=context)
            with self.assertRaisesRegex(ValueError, 'task not found'):
                core.call_task_once('gone')
            claim.assert_not_called()

    def test_catalog_uses_one_lease_and_resolves_each_entry_once_including_errors(self):
        from app.bootstrap import platform_pool, release_files, version_registry

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            version = '1' * 32
            registry = {pid: dict(active_version=version, group_name='g', folder_name=pid, task_name=pid)
                        for pid in ('first', 'second', 'missing', 'outside')}
            releases = {}
            for pid in registry:
                directory = root / pid / 'releases' / version / 'code'
                directory.mkdir(parents=True)
                if pid != 'missing':
                    (directory / 'main.py').touch()
                entry = '../main.py' if pid == 'outside' else 'main.py'
                releases[pid, version] = dict(version=version, python='env/python', main_file=entry,
                                              manifest=[{'path': entry}], checksum='1' * 64)
            with (patch.object(release_files, 'storage_root', return_value=root),
                  patch.object(version_registry, '_registry', return_value=registry) as head,
                  patch.object(version_registry, '_release_records', return_value=releases) as versions,
                  patch.object(platform_pool, 'acquire', wraps=platform_pool.acquire) as checkouts,
                  patch.object(task_loader, 'resolve_main_file', wraps=task_loader.resolve_main_file) as resolve):
                one = task_loader.get_task_spec('first')
                self.assertEqual(one['main_file_path'], one['task_dir'] / 'main.py')
                self.assertIsNone(task_loader.get_task_spec('unknown'))
                self.assertEqual(resolve.call_count, 1)
                rows = task_loader.discover_task_specs()
                self.assertEqual(rows[0], one)
                self.assertEqual(rows[1]['main_file_path'], rows[1]['task_dir'] / 'main.py')
                self.assertIn('does not exist', rows[2]['error'])
                self.assertIn('stay inside', rows[3]['error'])
                self.assertEqual(rows[2], task_loader.get_task_spec('missing'))
                self.assertEqual(resolve.call_count, 4)
                self.assertEqual(checkouts.call_count, 1)
                self.assertIs(head.call_args.args[0], versions.call_args.args[0])
                self.assertIsNone(versions.call_args.args[0].conn)

    def test_missing_unrelated_release_still_blocks_cold_dispatch_and_does_not_publish(self):
        from app.bootstrap import version_registry
        record = dict(active_version='1' * 32, group_name='g', folder_name='f', task_name='name')
        with (patch.object(version_registry, '_registry', return_value={'bad': record}) as registry,
              patch.object(version_registry, '_release_records', return_value={})):
            with self.assertRaisesRegex(RuntimeError, 'Active task release is missing: bad'):
                task_loader.get_task_spec('other')
            registry.return_value = {}
            self.assertEqual(task_loader.discover_task_specs(), [])
            self.assertEqual(registry.call_count, 2)

    def test_package_paths_require_plain_directories_or_full_containment_validation(self):
        import stat
        from types import SimpleNamespace
        from app.bootstrap import task_packages
        version = 'a' * 32
        root = Path.cwd()
        junction = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        with (patch.object(Path, 'lstat', return_value=junction),
              patch.object(Path, 'resolve', return_value=root.parent / 'outside')):
            with self.assertRaises(ValueError):
                task_packages._release_dir(root, 'task', version, catalog=True)
        with patch.object(Path, 'lstat', return_value=SimpleNamespace(st_mode=stat.S_IFLNK)):
            with self.assertRaisesRegex(task_packages.PackageError, '符号链接'):
                task_packages._release_dir(root, 'task', version, catalog=True)
        with self.assertRaises(task_packages.PackageError):
            task_packages._release_dir(root, '../escape', version, catalog=True)

    def test_legacy_replay_can_use_its_pinned_entry_without_an_active_release(self):
        record = dict(task_name='Report', group_name='group', folder_name='report')
        context = dict(source='replay', replay_of='previous', original_source='manual',
                       version='old', entry_sha256='checksum', expires_at='2030-01-01 00:00:00')
        with (patch.object(task_loader, '_discover_task_specs', return_value=[]),
              patch.object(admission, 'ensure_open'),
              patch('app.bootstrap.version_registry.task', return_value=record),
              patch('app.bootstrap.invocation_resolver.historical_invocation',
                    return_value=('old/main.py', 'old/python')) as invocation,
              patch('app.bootstrap.operational_policy.load', return_value=dict(idempotent=True, parameters={})),
              patch.object(core.runnings, 'claim', return_value={'report': None}),
              patch.object(core, 'create_run', return_value={'run_id': 'queued'}),
              patch.object(core, 'manual_submissions', ManualSubmissions()),
              patch.object(core.scheduler, 'add_job') as enqueue):
            self.assertEqual(core.call_task_once('report', context=context), 'queued')
            invocation.assert_called_once_with('report', context)
            args = enqueue.call_args.kwargs['args']
            self.assertEqual(args[:3], ['old/main.py', 'report', 'Report'])
            self.assertEqual(args[7], 'old/python')
