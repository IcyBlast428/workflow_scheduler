"""Filter before bounding operational lists, without leaking request or notification payloads."""
import datetime as dt
import json
import unittest
from unittest.mock import patch

import test_local_integration  # Configure the isolated test schema before application imports.
from app import create_app
from app.bootstrap import admission, task_loader
from app.bootstrap.auxiliary_store import Store
from app.bootstrap.database import GaussDB
from app.bootstrap.timebase import business_now


NOTIFICATIONS = '/api/admin/operational/notifications'
DISPATCH = '/api/admin/operational/dispatch'


class OperationalFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.testing = True

    def setUp(self):
        self.client = self.app.test_client()
        self.enterContext(patch('app.api.operational._forward', return_value=None))
        login = self.client.post('/api/user/login', json={'username': 'admin', 'password': 'test-password'})
        self.assertEqual(login.status_code, 200)
        self.now = business_now().replace(microsecond=0)

    def get(self, url, **params):
        response = self.client.get(url, query_string=params)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertNotIn('SECRET', response.get_data(as_text=True))
        return response.json['data']

    def insert_notifications(self, rows):
        with GaussDB() as db:
            db.cursor.executemany("""
                INSERT INTO wfs_notifications(id,pid,channel,status,attempts,created_at,due_at,payload,message,kind,incident)
                VALUES(?,?,'email',?,1,?,?,'{"receiver":"SECRET"}','','failure','incident')
            """, [(identifier, pid, status, created, created) for identifier, pid, status, created in rows])

    def test_notifications_filter_before_limit_and_keep_legacy_array(self):
        older = self.now - dt.timedelta(days=2)
        self.insert_notifications([
            *[(f'new-{i:03}', 'busy', 'pending', self.now) for i in range(102)],
            ('target', 'Report_1', 'unknown', older),
            ('similar', 'Report_10', 'unknown', older),
            ('ignored', 'Report_1', 'sent', self.now),
        ])
        legacy = self.get(NOTIFICATIONS)
        self.assertIsInstance(legacy, list)
        self.assertEqual(len(legacy), 100)
        self.assertTrue(all(item['pid'] == 'busy' for item in legacy))
        self.assertEqual(self.get(NOTIFICATIONS, pid='Report_1')[0]['id'], 'target')
        page = self.get(NOTIFICATIONS, status='unknown', query='pORT_', page=99)
        self.assertEqual((page['page'], page['total'], page['page_size']), (1, 2, 10))
        exact = self.get(NOTIFICATIONS, pid='Report_1', query='report', page=1)
        self.assertEqual(exact['total'], 1)
        self.assertEqual(exact['items'][0]['id'], 'target')
        self.assertEqual(exact['items'][0]['resolution'], {})
        self.assertEqual(self.get(NOTIFICATIONS, pid='Report_1', query='busy', page=1)['total'], 0)
        self.assertEqual(self.get(NOTIFICATIONS, query='%', page=9),
                         dict(items=[], total=0, page=1, page_size=10))
        first = self.get(NOTIFICATIONS, status='pending', page=0)
        second = self.get(NOTIFICATIONS, status='pending', page=2)
        last = self.get(NOTIFICATIONS, status='pending', page=500)
        self.assertEqual((first['page'], first['total'], last['page'], len(last['items'])), (1, 102, 11, 2))
        self.assertEqual([item['id'] for item in first['items'] + second['items']],
                         [f'new-{i:03}' for i in range(101, 81, -1)])

    def test_notifications_batch_only_visible_manual_receipts(self):
        statuses = ('resolved_sent', 'resolved_not_sent', 'resolved_manual')
        self.insert_notifications([(f'r{i:02}', 'task', statuses[i % 3], self.now) for i in range(12)] + [
            ('waiting', 'task', 'sending', self.now - dt.timedelta(days=1)),
            ('failed', 'task', 'failed', self.now),
        ])
        with admission.store() as db:
            for i in range(12):
                db.replace('settings', ('key', 'payload'), (f'notification:r{i:02}',
                           json.dumps(dict(actor='admin', note=f'note-{i}', extra='SECRET'))))
        self.assertEqual([row['id'] for row in self.get(NOTIFICATIONS)[:2]], ['failed', 'waiting'])
        for status in (*statuses, 'sending', 'failed'):
            with self.subTest(status=status):
                result = self.get(NOTIFICATIONS, status=status, page=1)
                self.assertEqual({row['status'] for row in result['items']}, {status})

        reads = []
        execute = Store.execute

        def trace(store, sql, params=()):
            if 'FROM settings' in sql and any(str(p).startswith('notification:') for p in params):
                reads.append(tuple(params))
            return execute(store, sql, params)

        with patch.object(Store, 'execute', trace):
            resolved = self.get(NOTIFICATIONS, status='resolved', page=1)
        self.assertEqual(resolved['total'], 12)
        self.assertEqual(len(resolved['items']), 10)
        self.assertEqual(reads, [tuple('notification:' + row['id'] for row in resolved['items'])])
        for row in resolved['items']:
            self.assertEqual(row['resolution'], dict(actor='admin', note=f"note-{int(row['id'][1:])}"))

    def test_dispatch_exact_pid_composes_with_search_and_preserves_global_counts(self):
        now = str(self.now)
        old = str(self.now - dt.timedelta(days=2))
        with admission.store() as db:
            db.executemany("""INSERT INTO work_requests(id,pid,kind,status,payload,created_at,due_at)
                VALUES(?,?,'scheduled',?,'{"parameters":"SECRET"}',?,?)""", [
                *[(f'q{i:03}', 'pay', 'pending', now, now) for i in range(26)],
                ('other', 'payroll', 'pending', now, now),
                ('expired', 'pay', 'expired', old, old),
            ])
        specs = [dict(pid=pid, task_name='日报') for pid in ('pay', 'payroll')]
        with patch.object(task_loader, 'discover_task_specs', return_value=specs):
            page = self.get(DISPATCH, pid='pay', query='日报', status='pending', page=2)
            self.assertEqual((page['total'], page['page_size'], page['page']), (26, 25, 2))
            self.assertEqual([row['pid'] for row in page['items']], ['pay'])
            self.assertEqual(page['counts']['pending'], 27)
            self.assertNotIn('expired', page['counts'])
            self.assertEqual(self.get(DISPATCH, pid='pay', query='roll')['total'], 0)
            self.assertEqual(self.get(DISPATCH, query='PAY')['total'], 28)
            self.assertEqual(self.get(DISPATCH, pid='pay', status='expired')['total'], 1)
            filtered = self.get(DISPATCH, pid='pay', status='expired', window_end=page['as_of'])
            self.assertEqual((filtered['total'], filtered['items']), (0, []))
            self.assertEqual(filtered['counts']['pending'], 27)

    def test_invalid_filters_and_authentication(self):
        for url in (NOTIFICATIONS, DISPATCH):
            self.assertEqual(self.app.test_client().get(url, query_string={'page': 1}).status_code, 401)
            for field in ('pid', 'query'):
                self.assertEqual(self.client.get(url, query_string={field: 'a' * 201}).status_code, 400)
        for params in ({'status': 'sent'}, {'status': 'bogus'}, {'page': 'invalid'}):
            self.assertEqual(self.client.get(NOTIFICATIONS, query_string=params).status_code, 400)
        for status in ('expired', 'pending'):
            response = self.client.get(DISPATCH, query_string={'status': status, 'window_end': 'invalid'})
            self.assertEqual(response.status_code, 400)
