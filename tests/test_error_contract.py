"""Error semantics must survive scheduler forwarding and legacy HTTP behavior."""
import unittest
from unittest.mock import patch

import test_operational_workflows as fixture
from app.api.responses import CONTRACT_HEADER
from app.api.task import views
from app.bootstrap import admission
from app.bootstrap.schedule_config import ScheduleConflict


class ApiContractTests(unittest.TestCase):
    setUp = fixture.OperationalTests.setUp
    tearDown = fixture.OperationalTests.tearDown
    schedule = '/api/taskinfo/schedule'
    manual = '/api/taskinfo/call_task?pid=fixture'

    @property
    def modern(self):
        return {**self.headers, CONTRACT_HEADER: '1'}

    def check(self, response, status, code, legacy_status=None):
        self.assertEqual(response.status_code, legacy_status or status)
        payload = response.get_json()
        self.assertEqual(payload['status'], 'failure')
        self.assertEqual(payload['code'], 100)
        self.assertEqual(payload['error_code'], code)
        self.assertEqual(payload['http_status'], status)
        self.assertIn('message', payload)
        self.assertIn('data', payload)

    def test_conflict_and_invalid_request_have_different_outcomes(self):
        for headers, legacy in [(self.headers, 200), (self.modern, None)]:
            self.check(self.client.get(self.schedule, headers=headers), 400, 'INVALID_REQUEST', legacy)
            with patch.object(views, 'save_schedule', side_effect=ScheduleConflict('stale revision')):
                result = self.client.put(self.schedule, headers=headers, json=dict(pid='job', version=2))
                self.check(result, 409, 'VERSION_CONFLICT', legacy)
        self.check(self.client.post('/api/admin/operational/requests?pid=fixture',
                                    headers=self.modern, json=dict(kind='not-a-kind')), 400, 'INVALID_REQUEST')

    def test_saved_but_not_applied_keeps_the_new_revision(self):
        with (patch.object(views, 'save_schedule', return_value=dict(pid='job', version=3)),
              patch('app.api.operations.record_application'),
              patch('app.bootstrap.core.aps_start', side_effect=RuntimeError('offline'))):
            result = self.client.put(self.schedule, headers=self.modern, json=dict(pid='job', version=2))
        self.assertEqual(result.status_code, 200)
        payload = result.get_json()
        self.assertEqual(payload['code'], 20000)
        self.assertEqual(payload['outcome_code'], 'SAVED_NOT_APPLIED')
        self.assertEqual(payload['data']['version'], 3)
        self.assertEqual(payload['data']['application']['status'], 'failed')

    def test_lost_application_receipt_never_turns_a_saved_revision_into_a_failed_save(self):
        for failure_at in ['pending', 'applied']:
            def receipt(pid, version, status):
                if status == failure_at:
                    raise OSError('receipt unavailable')

            with (self.subTest(failure_at=failure_at), self.assertLogs('app.api.operations', level='ERROR'),
                  patch.object(views, 'save_schedule', return_value=dict(pid='job', version=3)) as save,
                  patch('app.api.operations.record_application', side_effect=receipt),
                  patch('app.bootstrap.core.aps_start') as register):
                result = self.client.put(self.schedule, headers=self.modern, json=dict(pid='job', version=2))
                self.assertEqual(result.get_json()['outcome_code'], 'SAVED_APPLICATION_UNKNOWN')
                self.assertEqual(result.get_json()['data']['version'], 3)
                self.assertEqual(result.get_json()['data']['application']['status'], 'unknown')
                self.assertEqual(register.call_count, int(failure_at == 'applied'))
                save.assert_called_once()

    def test_legacy_controller_conflicts_and_read_only_posts_are_classified_by_route(self):
        with (patch.object(views, '_scheduler_control_enabled', return_value=True),
              patch.object(views, 'WFS_SCHEDULER_CONTROL_URL', 'http://control.invalid'),
              patch.object(views.requests, 'request') as forward):
            forward.return_value.status_code = 409
            forward.return_value.json.return_value = dict(code=100, status='failure', data={}, message='legacy')
            self.check(self.client.post(self.manual, headers=self.modern, json={}), 409, 'OUTCOME_UNKNOWN')
            self.check(self.client.put(self.schedule, headers=self.modern, json={}), 409, 'VERSION_CONFLICT')
            forward.side_effect = views.requests.Timeout()
            self.check(self.client.post(self.schedule, headers=self.modern, json={}), 503, 'UNAVAILABLE')
            self.assertEqual(forward.call_count, 3)

    def test_unknown_write_is_never_retried_or_mistaken_for_a_rejection(self):
        for error, code in [(OSError('lost response'), 'OUTCOME_UNKNOWN'),
                            (admission.CapacityUnavailable('full'), 'EXECUTION_REJECTED')]:
            with patch.object(admission, 'manual_request', side_effect=error) as submit:
                self.check(self.client.post(self.manual, headers=self.modern, json={}), 409, code)
                submit.assert_called_once()
        with (patch.object(views, '_scheduler_control_enabled', return_value=True),
              patch.object(views, 'WFS_SCHEDULER_CONTROL_URL', 'http://control.invalid'),
              patch.object(views.requests, 'request', side_effect=views.requests.Timeout()) as forward):
            self.check(self.client.post(self.manual, headers=self.modern, json={}), 409, 'OUTCOME_UNKNOWN')
            forward.assert_called_once()
            self.assertEqual(forward.call_args.kwargs['headers'][CONTRACT_HEADER], '1')
