"""Scheduler ABI and backward-compatible snapshots."""
import unittest

from app.bootstrap.dispatch_spec import TaskInvocation, dispatch_group, scheduled_fields


class DispatchContractTests(unittest.TestCase):
    def test_legacy_prefix_and_full_snapshot(self):
        call = TaskInvocation('main.py', 'job', 'name', 'directory', 120, 'team', 'folder', 'python', 2)
        args = ['main.py', 'job', 'name', 'directory', 120, 'team', 'folder', 'python', 2]
        self.assertEqual(call.scheduler_args(), args)
        self.assertEqual(scheduled_fields('job', dict(scheduled_args=args[:2])),
                         dict(main_file_path='main.py', pid='job'))
        context = dict(scheduled_args=args, version='a')
        self.assertEqual(scheduled_fields('job', context), vars(call))
        context['invocation'] = call.snapshot('a')
        self.assertEqual(scheduled_fields('job', context), vars(call))
        self.assertEqual(dispatch_group('job', context), 'team')

    def test_mixed_or_unknown_snapshots_are_rejected(self):
        call = TaskInvocation('main.py', 'job', group_name='team')
        data = call.snapshot('a')
        context = dict(scheduled_args=call.scheduler_args(), version='a', invocation=data)
        for change in [dict(version='b'), dict(invocation=dict(data, schema=2)),
                       dict(invocation=dict(data, arguments={})), dict(scheduled_args=['main.py', 'other'])]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.assertEqual(dispatch_group('job', {**context, **change}), '')
                scheduled_fields('job', {**context, **change})
        with self.assertRaises(ValueError):
            scheduled_fields('other', context)
