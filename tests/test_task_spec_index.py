"""The dispatch lookup must share discovery, but never copy unrelated task data."""
import unittest
from unittest.mock import patch

import test_local_integration
from app.bootstrap import admission, core, task_loader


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

    def test_legacy_replay_can_use_its_pinned_entry_without_an_active_release(self):
        record = dict(task_name='Report', group_name='group', folder_name='report')
        context = dict(source='replay', replay_of='previous', original_source='manual',
                       version='old', entry_sha256='checksum', expires_at='2030-01-01 00:00:00')
        with (patch.object(task_loader, '_discover_task_specs', return_value=[]),
              patch.object(admission, 'ensure_open'),
              patch('app.bootstrap.task_packages.task', return_value=record),
              patch('app.bootstrap.execution_requests.historical_invocation',
                    return_value=('old/main.py', 'old/python')) as invocation,
              patch('app.bootstrap.operational_policy.load', return_value=dict(idempotent=True, parameters={})),
              patch.object(core.runnings, 'claim', return_value={'report': None}),
              patch.object(core, 'create_run', return_value={'run_id': 'queued'}),
              patch.object(core, '_manual_reservations', {}),
              patch.object(core.scheduler, 'add_job') as enqueue):
            self.assertEqual(core.call_task_once('report', context=context), 'queued')
            invocation.assert_called_once_with('report', context)
            args = enqueue.call_args.kwargs['args']
            self.assertEqual(args[:3], ['old/main.py', 'report', 'Report'])
            self.assertEqual(args[7], 'old/python')
