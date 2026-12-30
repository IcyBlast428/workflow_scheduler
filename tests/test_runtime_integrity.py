"""Cross-check execution provenance, operator notes and release evidence."""
import datetime as dt
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import test_operational_workflows as fixture
from test_task_packages import archive
from app.bootstrap import admission, attention, core, dispatch_control, dispatch_reconciliation
from app.bootstrap import execution_requests as queue, operations, release_controls, task_packages
from app.bootstrap import operational_policy as policy
from app.bootstrap.database import GaussDB
from app.bootstrap.schedule_config import save_schedule
from app.bootstrap.timebase import business_now
from app.extensions import scheduler


class RuntimeIntegrityTests(unittest.TestCase):
    setUp = fixture.OperationalTests.setUp
    tearDown = fixture.OperationalTests.tearDown
    new = fixture.OperationalTests.new
    ready = fixture.OperationalTests.ready
    activate = fixture.OperationalTests.activate
    configure = fixture.OperationalTests.configure
    run_pending = fixture.OperationalTests.run_pending

    def submit(self, pid, kind, key, **context):
        result = self.client.post('/api/admin/operational/requests?pid=' + pid, headers=self.headers,
                                  json=dict(kind=kind, request_id=key, context=context))
        self.assertEqual(result.status_code, 200, result.json)
        return result.json['data']['id']

    def dispatch(self, pid, key):
        with patch.object(dispatch_control, '_next_start', 0):
            queue.dispatch(sweep=False)
        item = next(row for row in queue.snapshot(pid) if row['id'] == key)
        self.assertEqual(item['status'], 'accepted', item)
        self.run_pending(pid)
        return item['run_id']

    def check_execution(self, run_id, version, marker='DAILY_OVERRIDE', entry='jobs/daily.py'):
        run = operations.read_run(run_id)
        self.assertEqual(run['status'], 'success', run['reason'])
        self.assertEqual(run['code_version']['task_release'], version)
        self.assertEqual(run['code_version']['entry'], entry)
        self.assertIn(marker, operations.run_path(run_id, 'log').read_text())

    def published(self, body='print("DAILY_OVERRIDE")'):
        data = self.ready(self.new({'main.py': 'print("PACKAGE_MAIN")', 'jobs/daily.py': body}))
        pid = self.activate(data)['pid']
        self.configure(pid, idempotent=True, retry_enabled=True, retry_limit=1)
        save_schedule(pid, dict(schedule_type='every_hour', main_file='jobs/daily.py', enabled=True))
        core.aps_start(pid)
        return pid, data['version']

    def test_real_worker_uses_effective_entry_for_all_sources(self):
        pid, version = self.published()
        self.assertEqual(task_packages.preview(pid, version)['preflight']['entry'], 'jobs/daily.py')
        job = scheduler.get_job(pid)
        self.assertEqual(Path(job.args[0]).name, 'daily.py')
        key = queue.enqueue_scheduled(job, business_now() - dt.timedelta(seconds=1))
        with self.subTest(source='scheduled'):
            self.check_execution(self.dispatch(pid, key), version)
        with patch.object(dispatch_control, '_next_start', 0):
            run_id = core.call_task_once(pid)
            self.run_pending(pid)
            self.check_execution(run_id, version)
        for kind in ('manual', 'backfill', 'trial'):
            with self.subTest(source=kind):
                fields = dict(version=version, entry='main.py', parameters={'test': 1},
                              business_date=str(business_now().date()))
                key = self.submit(pid, kind, 'entry-test-request-' + kind, **fields)
                self.assertEqual(self.submit(pid, kind, key, **fields), key)
                self.check_execution(self.dispatch(pid, key), version)
        gates = task_packages.preview(pid, version)['gates']
        self.assertTrue(gates['trial']['passed'])
        self.assertEqual(gates['trial_entry'], 'jobs/daily.py')
        data = task_packages.release(pid, version)
        policy.save('release', '', {**policy.load('release'), 'require_trial': True}, 'admin')
        self.assertEqual(release_controls.enforce(data)['trial_entry'], 'jobs/daily.py')
        with self.assertRaises(task_packages.PackageError):
            release_controls.enforce(dict(data, dependency_bundle_sha256='other'))
        save_schedule(pid, dict(schedule_type='every_hour', main_file='main.py', enabled=True))
        self.assertFalse(task_packages.preview(pid, version)['gates']['trial']['passed'])
        with self.assertRaises(task_packages.PackageError):
            release_controls.enforce(data)
        response = self.client.post('/api/admin/operational/requests?pid=' + pid, headers=self.headers,
                                    json=dict(kind='trial', context={'version':version}, expected_entry='jobs/daily.py'))
        self.assertEqual(response.status_code, 400)

    def test_old_schedule_snapshot_is_pinned_across_publication_and_rechecked_on_edit(self):
        pid, version = self.published()
        now = business_now()
        old = queue.enqueue_scheduled(scheduler.get_job(pid), now - dt.timedelta(seconds=2))
        with admission.store() as db:
            saved = json.loads(db.execute('SELECT payload FROM work_requests WHERE id=?', (old,)).fetchone()[0])
            self.assertEqual(saved.pop('entry'), 'jobs/daily.py')
            self.assertEqual(saved.pop('invocation')['release'], version)
            db.execute('UPDATE work_requests SET payload=? WHERE id=?', (json.dumps(saved), old))
        candidate = self.ready(task_packages.stage(archive({'main.py': 'print("NEW_DEFAULT")',
                                                            'jobs/daily.py': 'print("NEW_DAILY")'}), {'pid':pid}, 'admin'))
        with self.assertRaisesRegex(task_packages.PackageError, '入口已变化'):
            task_packages.publish(pid, candidate['version'], task_packages.task(pid)['revision'], 'admin',
                                  expected_entry='main.py')
        self.activate(candidate)
        self.check_execution(self.dispatch(pid, old), version)
        outdated = queue.enqueue_scheduled(scheduler.get_job(pid), now - dt.timedelta(seconds=1))
        save_schedule(pid, dict(schedule_type='every_hour', main_file='main.py', enabled=True))
        core.aps_start(pid)
        with patch.object(dispatch_control, '_next_start', 0):
            queue.dispatch(sweep=False)
        self.assertEqual(next(r['status'] for r in queue.snapshot(pid) if r['id']==outdated), 'cancelled')
        self.assertEqual(task_packages.task(pid)['active_version'], candidate['version'])

    def test_old_unambiguous_request_runs_and_missing_or_uncertain_entry_never_falls_back(self):
        pid, version = self.published()
        key = queue.enqueue(pid, 'manual', {'version':version}, 'admin')
        self.assertEqual(self.submit(pid, 'manual', key), key)
        with patch.object(dispatch_control, '_next_start', 0):
            queue.dispatch(sweep=False)
        self.assertEqual(queue.snapshot(pid)[0]['status'], 'unknown')
        self.assertFalse(operations.list_runs(pid))
        queued = self.submit(pid, 'manual', 'stored-before-file-removed')
        save_schedule(pid, dict(schedule_type='every_hour', main_file='main.py', enabled=True))
        core.aps_start(pid)
        simple = queue.enqueue(pid, 'manual', {'version':version}, 'admin')
        path = task_packages.release_dir(pid, version) / 'code' / 'jobs'
        original = path.stat().st_mode
        try:
            path.chmod(original | 0o200)
            (path / 'daily.py').unlink()
        finally:
            path.chmod(original)
        self.check_execution(self.dispatch(pid, simple), version, 'PACKAGE_MAIN', 'main.py')
        rows = {row['id']:row for row in queue.snapshot(pid)}
        for request in (key, queued):
            self.assertEqual(rows[request]['status'], 'unknown')
            self.assertFalse(rows[request]['run_id'])
        self.assertEqual(len(operations.list_runs(pid)), 1)

    def test_retry_and_queued_manual_keep_actual_entry_after_schedule_change(self):
        pid, version = self.published("import os,sys\nif os.environ['WFS_EXECUTION_SOURCE']=='manual': sys.exit(7)\nprint('DAILY_OVERRIDE')")
        run_id = core.call_task_once(pid)
        self.run_pending(pid)
        retry = 'retry_' + run_id
        backfill = self.submit(pid, 'backfill', 'frozen-backfill-001', business_date=str(business_now().date()))
        save_schedule(pid, dict(schedule_type='every_hour', main_file='main.py', enabled=True))
        core.aps_start(pid)
        self.check_execution(self.dispatch(pid, backfill), version)
        with admission.store() as db:
            db.execute("UPDATE work_requests SET due_at='2000-01-01' WHERE id=?", (retry,))
        self.check_execution(self.dispatch(pid, retry), version)

    def unknown(self, key):
        now = str(business_now().replace(microsecond=0))
        with admission.store() as db:
            db.execute('INSERT INTO work_requests(id,pid,kind,status,payload,created_at,due_at,expires_at) '
                       'VALUES(?,?,?,?,?,?,?,?)', (key, 'task', 'manual', 'unknown', '{"actor":"admin"}', now, now, now))

    def issue(self):
        return next(row for row in attention.snapshot(True)['issues'] if row['key'] == 'queue-unknown')

    def test_resolution_cannot_follow_another_unknown_or_a_stale_form(self):
        self.unknown('first_request_0001')
        item = self.issue()
        form = dict(key=item.get('resolution_key', item['key']), note='checked first request')
        url = '/api/admin/operational/issue'
        self.assertEqual(self.client.post(url, headers=self.headers, json=form).status_code, 200)
        self.assertEqual(self.issue()['resolution']['note'], form['note'])
        dispatch_reconciliation.reconcile('first_request_0001', 'admin', 'close', 'checked first request')
        self.unknown('second_request_0002')
        self.client.post(url, headers=self.headers, json=form)
        self.assertFalse(self.issue()['resolution'])

    def test_group_membership_and_live_signal_recovery_start_fresh_notes(self):
        self.unknown('first_request_0001')
        old = self.issue()['resolution_key']
        self.unknown('second_request_0002')
        group = self.issue()
        self.assertNotEqual(group['resolution_key'], old)
        self.assertTrue(group['active'])
        form = dict(key=old, note='only first')
        self.client.post('/api/admin/operational/issue', headers=self.headers, json=form)
        self.assertFalse(self.issue()['resolution'])
        with patch.object(queue, 'queue_status', return_value={'counts':{}, 'resource_reason':'blocked'}) as status:
            def resource():
                return next(i for i in attention.snapshot(True)['issues'] if i['key']=='queue-resource')
            first = resource()['resolution_key']
            attention.snapshot(False)
            self.assertEqual(resource()['resolution_key'], first)
            status.return_value['resource_reason'] = ''
            attention.snapshot(True)
            status.return_value['resource_reason'] = 'blocked'
            self.assertNotEqual(resource()['resolution_key'], first)

    def test_unknown_survives_a_page_of_failures(self):
        self.unknown('priority_request_1')
        now = business_now()
        with GaussDB() as db:
            self.insert_runs(db, now, 'failed', 101)
        data = attention.snapshot(True)
        self.assertTrue(data['truncated'])
        self.assertIn('queue-unknown', [row['key'] for row in data['issues']])
        self.assertLessEqual(len(data['issues']), 100)

    def insert_runs(self, db, now, status, count):
        rows = []
        for index in range(count):
            key = f'{index+1:032x}'
            run = dict(run_id=key, source='trial' if not index else 'scheduled', requested_version='v1',
                       parameters={'comment': 'trial'}, created_at=str(now), end_time=str(now))
            rows.append((key, 'task', status, now if index else now - dt.timedelta(seconds=1), json.dumps(run)))
        db.cursor.executemany('INSERT INTO wfs_executions(run_id,pid,status,created_at,payload) '
                              'VALUES(?,?,?,?,?)', rows)

    def test_trial_evidence_survives_one_thousand_unrelated_successes(self):
        with GaussDB() as db:
            self.insert_runs(db, business_now(), 'success', 1001)
        evidence = release_controls.trial_evidence('task', 'v1')
        self.assertTrue(evidence['passed'])
        self.assertEqual(evidence['run_id'], f'{1:032x}')
        self.assertFalse(release_controls.trial_evidence('task', 'v2')['passed'])
