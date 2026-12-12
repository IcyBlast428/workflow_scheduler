"""Bounded middleware timing without changing write or forwarding behavior."""
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from flask import Flask, g
from app import middleware
from app.bootstrap import runtime_metrics, runtime_snapshot


class MiddlewareTimingTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='middleware-test-key')
        middleware.init_middleware(self.app)
        self.now = 0.0
        clock = SimpleNamespace(monotonic=lambda: self.now, perf_counter=lambda: self.now)
        self.enterContext(patch.object(middleware, 'time', clock))
        self.enterContext(patch.object(runtime_metrics, 'time', clock))
        directory = self.enterContext(TemporaryDirectory())
        self.collector = runtime_metrics.Collector(directory)
        self.enterContext(patch.object(runtime_metrics, '_current', return_value=self.collector))
        self.enterContext(patch.object(middleware, 'is_session_active', return_value=True))
        self.enterContext(patch.object(middleware, 'identity', return_value={'username': 'ops', 'role': 'admin'}))

        def audit(*args):
            self.now += 0.25

        def publish():
            self.now += 0.5

        self.audit = self.enterContext(patch.object(middleware, 'audit', side_effect=audit))
        self.publish = self.enterContext(patch.object(runtime_snapshot, 'publish', side_effect=publish))

        @self.app.route('/api/change/<task>', methods=['GET', 'POST'])
        @self.app.post('/api/taskinfo/groups')
        @self.app.post('/api/user/logout')
        @self.app.post('/api/user/login')
        def change(task=''):
            self.now += 0.125
            if task == 'forwarded':
                g.audit_forwarded = True
            return {'code': 20000}

        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session['csrf_token'] = 'test-token'
        self.client.environ_base['HTTP_X_CSRF_TOKEN'] = 'test-token'

    def metrics(self):
        return self.collector.collect()['metrics']

    def test_route_template_includes_audit_and_publish_time_without_path_parameters(self):
        for pid in ('alpha', 'beta'):
            response = self.client.post('/api/change/' + pid, json={'pid': pid})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            self.audit.assert_called_with('ops', '/api/change/' + pid, pid, 'success', '')
        metrics = self.metrics()
        self.assertEqual({name: data['mean_ms'] for name, data in metrics.items()},
                         {'api:audit': 250, 'api:publish': 500, 'api:/api/change/<task>': 875})
        self.assertTrue(all(data['samples'] == 2 for data in metrics.values()))

    def test_reads_forwarded_and_excluded_requests_only_sample_the_route(self):
        self.client.get('/api/change/alpha')
        for path in ('/api/change/forwarded', '/api/taskinfo/groups', '/api/user/logout', '/api/user/login'):
            self.assertEqual(self.client.post(path).status_code, 200)
        self.assertEqual(self.client.get('/api/missing/alpha').status_code, 404)
        self.assertEqual(self.client.get('/static/missing').status_code, 404)
        self.audit.assert_not_called()
        self.publish.assert_not_called()
        metrics = self.metrics()
        self.assertEqual(set(metrics), {'api:/api/change/<task>', 'api:/api/taskinfo/groups',
                                        'api:/api/user/logout', 'api:/api/user/login', 'api:/api/unknown'})
        self.assertEqual(metrics['api:/api/change/<task>']['mean_ms'], 125)

    def test_failed_publish_still_records_elapsed_time_and_preserves_response(self):
        def fail():
            self.now += 0.5
            raise OSError('snapshot unavailable')

        self.publish.side_effect = fail
        with self.assertLogs(self.app.logger, level='ERROR'):
            response = self.client.post('/api/change/alpha')
        self.assertEqual(response.json, {'code': 20000})
        self.assertEqual(self.metrics()['api:publish']['mean_ms'], 500)
        self.assertEqual(self.metrics()['api:/api/change/<task>']['mean_ms'], 875)

    def test_audit_exception_propagates_and_does_not_publish(self):
        self.audit.side_effect = RuntimeError('audit unavailable')
        with self.assertRaisesRegex(RuntimeError, 'audit unavailable'):
            self.client.post('/api/change/alpha')
        self.publish.assert_not_called()
        self.assertEqual(set(self.metrics()), {'api:audit', 'api:/api/change/<task>'})
