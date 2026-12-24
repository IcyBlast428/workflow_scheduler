import datetime as dt
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

import test_local_integration as fixture
from app.bootstrap import admission, execution_requests, receipt_retention as receipts, storage_capacity as capacity
from app.bootstrap.timebase import business_now


class StorageCapacityTests(unittest.TestCase):
    def test_cold_month_verification_pages_equal_timestamps_and_detects_changed_content(self):
        from app.bootstrap.database import GaussDB
        from app.bootstrap.history import RUN_COLUMNS
        from scripts.verify_cold_history import fingerprint
        with GaussDB() as db:
            db.cursor.executemany(f'INSERT INTO wfs_run_history_archive({RUN_COLUMNS}) VALUES(?,?,?,?,?,?,?,?,?,?)',
                [(str(i), 'pid', '任务', None, None, None, 0, '✓', '2025-10-20', '2025-10-20') for i in range(71)])
            ref = fingerprint(db, '2025-10')
            self.assertEqual(ref['rows'], 71)
            self.assertEqual(fingerprint(db, '2025-10'), ref)
            self.assertEqual(fingerprint(db, '2025-11')['rows'], 0)
            db.execute_sql("UPDATE wfs_run_history_archive SET tasklog='changed' WHERE id='9'")
            self.assertNotEqual(fingerprint(db, '2025-10')['sha256'], ref['sha256'])

    def test_file_scopes_symlinks_and_partial_measurements(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {'executions/logs/day/a.log': 12, 'executions/a.log': 7, 'executions/state.json': 9,
                     'task-data/report/runs/123/a/b.csv': 5, 'task-data/report/state/value': 99,
                     'trial-data/report/runs/456/temp.txt': 11}
            for name, length in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'x' * length)
            (root / 'executions/logs/link').symlink_to(root / 'executions', target_is_directory=True)
            self.assertEqual(capacity._files(root), dict(bytes=19, state='estimate'))
            self.assertEqual(capacity._files(root, outputs=True), dict(bytes=16, state='estimate'))
            self.assertEqual(capacity._files(root, budget=0)['state'], 'partial')
            with patch.object(capacity, '_tables', return_value={}):
                measured = capacity.collect(root)
            self.assertGreater(measured['disk']['total'], 0)

    def test_samples_rates_data_volume_scope_and_insufficient_data(self):
        def sample(at, size, free):
            return dict(at=at, disk=dict(total=10000, device=1, free=free),
                        resources={'online': dict(bytes=size, state='measured'),
                                   'outputs': dict(bytes=size, state='partial')})

        old = sample('2026-11-01T11:00:00', 100, 1600)
        first = sample('2026-11-30T11:00:00', 200, 1400)
        last = sample('2026-12-02T11:00:00', 220, 1200)
        samples = capacity.retain([old, first, last], last)
        self.assertEqual(samples, [first, last])
        self.assertEqual(capacity.summarize([first])['volume']['trend'], 'insufficient')
        report = capacity.summarize(samples)
        self.assertEqual(report['resources']['online']['bytes_per_day'], 10)
        self.assertEqual(report['resources']['online']['in_30_days'], 520)
        self.assertIsNone(report['resources']['outputs']['bytes_per_day'])
        self.assertEqual(report['volume']['days_remaining'], 12)
        last['disk']['free'] = 1401
        self.assertEqual(capacity.summarize(samples)['volume']['trend'], 'stable')
        last['disk']['device'] = 9
        self.assertEqual(capacity.summarize(samples)['volume']['trend'], 'insufficient')
        self.assertEqual(capacity.summarize([])['resources']['online']['state'], 'pending')

    def test_large_tree_resumes_across_slices_and_restart_discards_partial_sums(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / 'executions' / 'logs'
            directory.mkdir(parents=True)
            for n in range(12):
                (directory / f'{n}.log').write_bytes(b'x' * (n + 1))
            ongoing = {}
            def advance():
                return capacity._files(root, ongoing=ongoing, entry_limit=3)
            part = advance()
            first = part['bytes']
            self.assertTrue(part['scanning'])
            while part.get('scanning'):
                part = advance()
                self.assertGreaterEqual(part['bytes'], first)
            self.assertEqual(part, dict(bytes=78, state='estimate'))
            self.assertEqual(ongoing, {})
            advance()
            for scan in ongoing.values():
                scan.stream.close()
            ongoing = {}  # A new scheduler never adds an interrupted sum to a fresh traversal.
            (directory / 'temp').mkdir()
            part = advance()
            (directory / 'temp').rmdir()
            while part.get('scanning'):
                part = advance()
            self.assertEqual(part, dict(bytes=78, state='estimate'))
            part = advance()
            shutil.rmtree(directory)
            while part.get('scanning'):
                part = advance()
            self.assertLessEqual(part['bytes'], 78)
            self.assertEqual(advance(), dict(bytes=0, state='estimate'))

    def test_later_partial_read_keeps_same_days_last_complete_value_for_growth(self):
        def sample(at, size, state):
            return dict(at=at, resources=dict(logs=dict(bytes=size, state=state)), disk=None)
        saved = capacity.retain([sample('2026-11-01T08:00:00', 100, 'estimate')],
                                sample('2026-11-01T12:00:00', 5, 'partial'))
        saved = capacity.retain(saved, sample('2026-11-01T18:00:00', 9, 'partial'))
        self.assertIsNone(capacity.summarize(saved)['resources']['logs']['in_30_days'])
        saved = capacity.retain(saved, sample('2026-11-03T08:00:00', 300, 'estimate'))
        self.assertEqual(capacity.summarize(saved)['resources']['logs']['bytes_per_day'], 100)

    def test_catalog_and_persisted_report_do_not_scan_on_read(self):
        row = capacity._tables()
        self.assertEqual(set(row), {'archive', 'online', 'executions', 'journal', 'receipts', 'settings'})
        self.assertTrue(all(r['state'] == 'measured' and r['bytes'] >= 0 for r in row.values()))
        with patch.object(capacity, 'collect', side_effect=AssertionError('must not scan on read')):
            from app.bootstrap import storage_policy
            self.assertIn('resources', storage_policy.snapshot()['capacity'])

    def add_receipt(self, actor, key, state='accepted', age=20):
        with admission.store() as db:
            db.execute('INSERT INTO receipts VALUES(?,?,?,?,?,?,?)', (
                actor, key, 'pid', state, 'original', None, str(business_now() - dt.timedelta(days=age))))

    def test_only_closed_accepted_retire_and_old_keys_are_permanently_blocked(self):
        keys = {name: name.ljust(18, '_') for name in ('complete', 'pending', 'unknown', 'recent', 'disputed')}
        for name, key in keys.items():
            self.add_receipt('operator', key, state=name if name in ('pending', 'unknown') else 'accepted',
                             age=1 if name == 'recent' else 20)
        with admission.store() as db:
            db.execute('INSERT INTO work_requests VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (keys['disputed'], 'pid', 'manual', 'unknown', '{}', 'a', 'b', None, None, 'c'))
        self.assertEqual(receipts.run(0), 0)
        self.assertEqual(receipts.run(10), 1)
        with admission.store() as db:
            remaining = {r[0] for r in db.execute('SELECT key FROM receipts')}
        self.assertEqual(remaining, set(keys.values()) - {keys['complete']})
        submit = Mock(return_value='newrun')
        with self.assertRaisesRegex(RuntimeError, '过保留期'):
            admission.manual_request('operator', 'other_pid', keys['complete'], submit)
        with self.assertRaisesRegex(RuntimeError, '过保留期'):
            execution_requests.enqueue('pid', 'manual', {}, 'operator', identifier=keys['complete'])
        submit.assert_not_called()
        self.assertEqual(admission.manual_request('another', 'pid', keys['complete'], submit)['run_id'], 'newrun')
        self.assertEqual(receipts.run(7), 0)

    def test_bucket_split_and_transaction_rollback(self):
        keys = []
        for i in range(20000):
            key = str(i).zfill(20)
            if receipts._digest('actor', key)[0] == 12:
                keys.append(key)
            if len(keys) == 2:
                break
        self.assertEqual(len(keys), 2)
        for key in keys:
            self.add_receipt('actor', key)
        original = receipts._merge
        def abort_after_write(*args):
            original(*args)
            raise RuntimeError('interrupted')
        with patch.object(receipts, '_merge', side_effect=abort_after_write), self.assertRaises(RuntimeError):
            receipts.run(7)
        with admission.store() as db:
            self.assertFalse(receipts.retired(db, 'actor', keys[0]))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM receipts').fetchone()[0], 2)
        with patch.object(receipts, '_LEAF_LIMIT', 1):
            self.assertEqual(receipts.run(7), 2)
        with admission.store() as db:
            self.assertTrue(all(receipts.retired(db, 'actor', key) for key in keys))
            self.assertTrue(receipts.any_retired(db, 'actor', ['never-used', *keys]))
            self.assertFalse(receipts.any_retired(db, 'other', keys))
            self.assertIsNone(receipts.lookup(db, 'other', keys[0]))
            with self.assertRaisesRegex(RuntimeError, '已过保留期'):
                receipts.lookup(db, 'actor', keys[0])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM receipts').fetchone()[0], 0)
