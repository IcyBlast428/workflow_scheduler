"""Small synthetic records only. No scheduler or child process is started."""
from datetime import datetime, timedelta
import json
import unittest
import uuid

import test_local_integration  # Disposable PostgreSQL schema.
from app.bootstrap import operations
from app.bootstrap.database import GaussDB
from scripts.dispatch_replay_audit import audit_replay


class ReplayAuditTests(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(GaussDB())

    def firing(self, wave, delay, pid='peak_example', status='success', process_id=123):
        planned = datetime(2026, 1, 1) + timedelta(minutes=wave)
        start = planned + timedelta(seconds=delay)
        key = 'schedule_' + uuid.uuid4().hex
        run = operations.create_run(pid, 'Capacity', source='scheduled', request_id=key,
                                    scheduled_time=str(planned))
        record = operations.update_run(run, status=status, state=0 if status == 'success' else 1,
                                       process_id=process_id, start_time=str(start),
                                       end_time=str(start + timedelta(seconds=1)), start_delay_seconds=delay)
        operations.save_history(record)
        self.db.execute_sql(
            "INSERT INTO wfs_state_admission_work_requests(id,pid,run_id,kind,status,payload) "
            "VALUES(?,?,?,'scheduled','accepted',?)", params=(key, pid, run, json.dumps({'scheduled_time': str(planned)})))
        self.db.execute_sql(
            "INSERT INTO wfs_state_admission_receipts(key,pid,run_id,actor,status) "
            "VALUES(?,?,?,'scheduler','accepted')", params=(key, pid, run))
        return run

    def test_all_waves_count_inclusive_delay_boundaries_and_exclude_other_prefixes(self):
        runs = [self.firing(index, delay) for index, delay in enumerate((0.125, 60, 120, 121))]
        self.firing(0, 100, pid='peakXother')
        self.firing(0, 100, pid='stagger_example')
        result = audit_replay(self.db, 'peak_', 4)
        self.assertTrue(result['verified'], result)
        self.assertEqual(result['anomalies'], {})
        self.assertEqual((result['matched'], result['started_by_60s'], result['started_by_120s']), (4, 2, 3))
        self.assertEqual([row['started_by_60s'] for row in result['waves']], [1, 1, 0, 0])
        self.assertEqual([row['ended_by_60s'] for row in result['waves']], [1, 0, 0, 0])
        self.assertEqual(result['start_delay']['samples'], 4)
        self.assertEqual(result['start_delay']['p95_ms'], 121_000)
        self.assertEqual(result['start_delay']['p50_ms'], 60_000)
        public = json.dumps(result, allow_nan=False)
        for identifier in [*runs, 'peak_example', 'schedule_']:
            self.assertNotIn(identifier, public)
        self.assertTrue(audit_replay(self.db, 'stagger_', 1)['verified'])

    def test_peak_uses_overlaps_but_not_touching_endpoints(self):
        for index, delay in enumerate((0, 0.5, 1)):
            self.firing(0, delay, pid=f'peak_{index}')
        audit = audit_replay(self.db, 'peak_', 3)
        self.assertEqual((audit['peak_active'], audit['timed_executions']), (2, 3))

    def test_unstarted_failure_does_not_count_but_started_failure_has_a_delay(self):
        self.firing(0, 1, status='failed', process_id=None)
        self.firing(1, 2, status='failed')
        result = audit_replay(self.db, 'peak_', 2)
        self.assertFalse(result['verified'])
        self.assertEqual((result['started'], result['succeeded'], result['matched']), (1, 0, 0))
        self.assertTrue(result['summary_matches'])
        self.assertEqual(result['start_delay']['mean_ms'], 2000)
        self.assertFalse(audit_replay(self.db, 'stagger_', 1)['verified'])
        self.assertIsNone(audit_replay(self.db, 'stagger_', 1)['start_delay'])

    def test_duplicate_firing_and_duplicate_history_fail_reconciliation(self):
        self.firing(0, 1)
        self.firing(0, 2)
        result = audit_replay(self.db, 'peak_', 2)
        self.assertFalse(result['verified'])
        self.assertEqual(result['unique_firings'], 1)
        self.assertEqual(result['anomalies']['duplicate_firings'], 1)
        self.firing(1, 3, pid='stagger_example')
        self.db.execute_sql(
            "INSERT INTO wfs_run_history(id,pid,state,start_time,end_time,summary_version) "
            "SELECT id,pid,state,start_time,end_time+interval '1 second',summary_version "
            "FROM wfs_run_history WHERE pid='stagger_example'")
        result = audit_replay(self.db, 'stagger_', 1)
        self.assertEqual(result['history'], 2)
        self.assertEqual(result['anomalies']['duplicate_history'], 1)
        self.assertFalse(result['verified'])

    def test_broken_links_pending_journal_bad_payload_and_summary_drift_do_not_raise(self):
        self.firing(0, 1)
        for sql in ("UPDATE wfs_state_admission_receipts SET run_id='other'",
                    "UPDATE wfs_state_journal_journal SET pending=1",
                    "UPDATE wfs_state_admission_work_requests SET status='unknown'",
                    "UPDATE wfs_executions SET payload='invalid'",
                    "UPDATE wfs_run_summary SET bucket='2026-01-03 00:00:00'",
                    "UPDATE wfs_run_summary SET executions=2",
                    "DELETE FROM wfs_run_history"):
            with self.subTest(sql=sql):
                self.db.begin_transaction()
                try:
                    self.db.execute_sql(sql)
                    self.assertFalse(audit_replay(self.db, 'peak_', 1)['verified'])
                finally:
                    self.db.set_rollback()
