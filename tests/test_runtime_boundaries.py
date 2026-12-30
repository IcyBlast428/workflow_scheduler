"""Public aliases, atomic admission and resolution of durable launch snapshots."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import threading
import unittest
from unittest.mock import patch

from app.bootstrap import (admission, ai_evidence, coordination, core, database, dispatch_control,
                           execution_requests, global_vars, invocation_resolver, operational_policy,
                           running_state, runtime_metrics, schedule_config, task_loader, task_packages,
                           task_source)
from app.bootstrap.dispatch_spec import TaskInvocation
from app.shared import errors, parameters, redaction, sql, statistics


class CompatibilityTests(unittest.TestCase):
    def test_old_public_names_reference_the_same_functions_and_exceptions(self):
        self.assertIs(database.qmark_parameters, sql.qmark_parameters)
        self.assertIs(runtime_metrics.summarize, statistics.summarize)
        self.assertIs(ai_evidence.redact_text, redaction.redact_text)
        self.assertIs(operational_policy.parameters, parameters.parameters)
        self.assertIs(dispatch_control.effective_max, operational_policy.effective_max)
        self.assertIs(execution_requests.historical_invocation, invocation_resolver.historical_invocation)
        self.assertIs(core.release_invocation, invocation_resolver.release_invocation)
        self.assertIs(core.scheduled_invocation, invocation_resolver.scheduled_invocation)
        for module, names in (
            (admission, 'CapacityUnavailable InvalidRequestKey MaintenanceClosed PlanCancelled RetryConflict'),
            (dispatch_control, 'LaunchCancelled LaunchExpired'), (schedule_config, 'TaskNotFound ScheduleConflict'),
            (ai_evidence, 'EvidenceError'), (task_source, 'SourceError'), (task_packages, 'PackageError'),
        ):
            for name in names.split():
                with self.subTest(name=name):
                    self.assertIs(getattr(module, name), getattr(errors, name))
        for error in (errors.SourceError, errors.PackageError, errors.EvidenceError):
            self.assertEqual(error('bad').status, 400)
            self.assertEqual(error('conflict', 409).status, 409)

    def test_one_configuration_lock_and_one_set_of_process_registries(self):
        self.assertIs(core._configuration_lock, coordination.configuration_lock)
        self.assertIs(core.serialized_configuration, coordination.serialized_configuration)
        self.assertIs(global_vars.runnings, core.runnings)
        self.assertIs(core.runnings, running_state.runnings)
        self.assertIs(global_vars.ignores, running_state.ignores)
        self.assertIs(global_vars.RunningState, running_state.RunningState)
        with coordination.configuration_lock:
            self.assertTrue(core._configuration_lock.acquire(blocking=False))
            core._configuration_lock.release()


class RunningStateTests(unittest.TestCase):
    def test_group_and_long_limits_follow_policy_changes_without_losing_reservations(self):
        quota = {'group': 1}
        state = running_state.RunningState(dispatch_limits=lambda: (3, 1), group_quota=quota.get)
        first = state.claim('a', group_name='group', long_task=True)
        self.assertIsNotNone(first)
        self.assertIsNone(state.claim('b', group_name='group'))
        quota['group'] = 2
        self.assertIsNone(state.claim('b', group_name='group', long_task=True))
        second = state.claim('b', group_name='group')
        self.assertIsNotNone(second)
        self.assertEqual(state.counts_by_task(), {'a': 1, 'b': 1})
        state.block_cleanup('a', 'original')
        state.remove(first)
        self.assertIsNone(state.claim('a'))
        state.confirm_cleanup('original')
        self.assertIsNotNone(state.claim('a', group_name='group', long_task=True))
        state.remove(first)
        self.assertEqual((state.count(), state.long_count()), (2, 1))

    def test_three_competing_callbacks_can_take_a_handoff_only_once(self):
        pending = running_state.ManualSubmissions()
        reservation, record = {'task': None}, {'run_id': 'one'}
        pending.hold('job', reservation, record)
        ready = threading.Barrier(3, timeout=5)

        def take():
            ready.wait()
            return pending.take('job')

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = [pool.submit(take) for _ in range(3)]
        winner, = [future.result() for future in results if future.result() is not None]
        self.assertIs(winner[0], reservation)
        self.assertIs(winner[1], record)
        self.assertNotIn('job', pending)


class InvocationResolverTests(unittest.TestCase):
    def setUp(self):
        self.spec = dict(pid='task', task_name='Current', group_name='group', main_file_path='new.py',
                         schedule_enabled=True, config_record={'version': 4}, max_instances=3)
        self.enterContext(patch.object(task_loader, 'get_task_spec', return_value=self.spec))
        self.policy = dict(parameters={'default': True}, idempotent=False)
        self.enterContext(patch.object(operational_policy, 'load', return_value=self.policy))

    def test_partial_snapshot_inherits_unspecified_fields_without_changing_the_inputs(self):
        context = dict(source='scheduled', scheduled_args=['old.py', 'task'], schedule_revision=4,
                       scheduled_limits={'timeout': 5}, parameters={}, request_id='fixed')
        before = deepcopy((context, self.spec))
        with patch.object(core.runnings, 'claim') as claim, patch.object(core.scheduler, 'add_job') as submit:
            result = invocation_resolver.resolve_invocation('task', context)
            claim.assert_not_called()
            submit.assert_not_called()
        self.assertEqual((context, self.spec), before)
        self.assertEqual(result.task, TaskInvocation.from_spec('task', dict(self.spec, main_file_path='old.py')))
        self.assertEqual(result.limits, context['scheduled_limits'])
        self.assertEqual(result.run_fields['parameters'], {})
        self.assertEqual(result.run_fields['request_id'], 'fixed')

    def test_revision_and_idempotency_are_checked_before_release_lookup(self):
        with patch('app.bootstrap.version_registry.release') as lookup:
            with self.assertRaises(errors.PlanCancelled):
                invocation_resolver.resolve_invocation('task', dict(source='scheduled', schedule_revision=3, version='old'))
            for source in ('retry', 'backfill'):
                with self.assertRaisesRegex(ValueError, '安全重复执行'):
                    invocation_resolver.resolve_invocation('task', dict(source=source, version='old'))
            lookup.assert_not_called()
