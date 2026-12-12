"""Admission SQL and queue limits on the isolated PostgreSQL test schema."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_local_integration
from app.bootstrap import admission, execution_requests as queue, operational_policy
from app.bootstrap.auxiliary_store import Store
from app.bootstrap.timebase import business_now


def job(pid):
    return SimpleNamespace(args=['main.py', pid, 'task'], kwargs={}, misfire_grace_time=600)


@contextmanager
def locked_statements():
    """Count actual admission reads/writes after BEGIN, excluding policy cache misses."""
    original = Store._run
    statements = []

    def record(store, sql, params=()):
        if store.namespace == 'admission' and store.locked:
            statements.append(sql.split()[0])
        return original(store, sql, params)

    with patch.object(Store, '_run', record):
        yield statements


class EnqueueEfficiencyTests(unittest.TestCase):
    def test_new_and_duplicate_scheduled_requests(self):
        planned = business_now()
        with locked_statements() as statements:
            identifier = queue.enqueue_scheduled(job('reports'), planned)
        self.assertEqual(statements, ['SELECT', 'SELECT', 'INSERT'])
        admission.set_maintenance(True, 0, 'hold', 'admin')
        with locked_statements() as duplicate:
            self.assertEqual(queue.enqueue_scheduled(job('reports'), planned), identifier)
        self.assertEqual(duplicate, ['SELECT'])
        self.assertEqual(queue.snapshot('reports')[0]['status'], 'pending')

    def test_manual_requests_check_retired_receipts_and_reject_duplicate_content_changes(self):
        with locked_statements() as statements:
            key = queue.enqueue('reports', 'manual', {}, 'admin')
        # The empty receipt digest tree takes one lookup.
        self.assertEqual(statements, ['SELECT', 'SELECT', 'SELECT', 'INSERT'])
        with locked_statements() as duplicate:
            self.assertEqual(queue.enqueue('reports', 'manual', {}, 'admin', identifier=key), key)
        self.assertEqual(duplicate, ['SELECT'])
        with self.assertRaisesRegex(RuntimeError, '请求编号已被其他内容使用'):
            queue.enqueue('other', 'manual', {}, 'admin', identifier=key)

    def test_expiry_and_maintenance_short_circuit_the_capacity_scan(self):
        admission.set_maintenance(True, 0, 'hold', 'admin')
        now = business_now()
        for status, planned in [('expired', now - timedelta(hours=1)), ('cancelled', now)]:
            with self.subTest(status=status), locked_statements() as statements:
                queue.enqueue_scheduled(job(status), planned)
                self.assertEqual(statements, ['SELECT', 'INSERT'])
                self.assertEqual(queue.snapshot(status)[0]['status'], status)

    def test_capacity_excludes_direct_and_terminal_requests_from_both_limits(self):
        policy = dict(max_pending=3, max_pending_per_task=2)
        with admission.store() as db:
            db.execute('BEGIN')
            self.assertFalse(queue._full(db, 'a', policy))
            db.executemany('INSERT INTO work_requests(id,pid,kind,status) VALUES(?,?,?,?)', [
                ('one', 'a', 'direct', 'dispatching'), ('two', 'a', 'manual', 'accepted'),
                ('three', 'a', 'scheduled', 'expired'), ('four', 'a', 'manual', 'pending'),
                ('five', 'a', 'scheduled', 'dispatching'),
            ])
            self.assertTrue(queue._full(db, 'a', policy))
            self.assertFalse(queue._full(db, 'b', policy))
            db.execute("INSERT INTO work_requests(id,pid,kind,status) VALUES('six','b','trial','pending')")
            self.assertTrue(queue._full(db, 'c', policy))

    def test_parallel_duplicates_do_not_overbook_the_queue(self):
        policy = operational_policy.load('dispatch')
        operational_policy.save('dispatch', '', {**policy, 'max_pending': 3}, 'admin')
        planned = business_now()
        with ThreadPoolExecutor(max_workers=4) as workers:
            identifiers = list(workers.map(lambda n: queue.enqueue_scheduled(job(str(n)), planned),
                                           [0, 0, 1, 1, 2, 2, 3, 3, 4, 4]))
        rows = queue.snapshot()
        self.assertEqual(len(set(identifiers)), 5)
        self.assertCountEqual([row['status'] for row in rows], ['pending'] * 3 + ['rejected'] * 2)
