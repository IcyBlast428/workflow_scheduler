"""Real isolated PostgreSQL coverage for bounded log reads and cleanup gates."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import test_local_integration as fixture
from app.bootstrap import operations, log_storage, log_search, journal
from app.bootstrap.timebase import business_now
from app.bootstrap.database import GaussDB
from werkzeug.security import generate_password_hash


class LogStorageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.LocalIntegrationTests.setUpClass()
        cls.app = fixture.LocalIntegrationTests.app

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.directory = patch.object(operations, '_directory', Path(self.tmp.name))
        self.directory.start()
        self.context = self.app.app_context()
        self.context.push()

    def tearDown(self):
        self.context.pop()
        self.directory.stop()
        self.tmp.cleanup()

    def run_log(self, status='success', days=100, synced=True, history=True):
        identifier = operations.create_run('storage-test')
        old = (business_now()-dt.timedelta(days=days)).isoformat(' ')
        record = operations.read_run(identifier)
        record.update(status=status, created_at=old, end_time=old, db_synced=synced, history_saved=history)
        operations._persist_record(record)
        operations._write_file(record)
        path=operations.run_path(identifier,'log')
        path.write_bytes(('HEAD\n'+'汉字'*100000+'\nTAIL').encode())
        return identifier,path

    def test_tail_is_bounded_unicode_and_cursors_cover_log(self):
        identifier,path=self.run_log()
        tail=operations.read_log(identifier,'tail')
        self.assertTrue(tail['content'].endswith('TAIL'))
        self.assertNotIn('\ufffd',tail['content'])
        self.assertGreater(tail['start_offset'],0)
        self.assertEqual(tail['next_offset'],path.stat().st_size)
        self.assertLessEqual(len(tail['content'].encode()),65536)
        first=operations.read_log(identifier,0)
        self.assertTrue(first['content'].startswith('HEAD'))
        self.assertNotIn('\ufffd',operations.read_log(identifier,first['next_offset'])['content'])

    def test_cleanup_protects_running_recent_unsynced_and_history_pending(self):
        identifier,path=self.run_log()
        protected=[self.run_log(status='running'), self.run_log(days=2), self.run_log(synced=False),self.run_log(history=False)]
        plan=log_storage.preview(90)
        self.assertEqual(plan['count'],1)
        with self.assertRaises(ValueError):log_storage.execute({'token':plan['token'],'confirm':'yes'})
        with self.assertRaises(ValueError):log_storage.execute({'token':plan['token']+'x','confirm':plan['confirm']})
        result=log_storage.execute({'token':plan['token'],'confirm':plan['confirm']})
        self.assertEqual(result['count'],1)
        self.assertFalse(path.exists())
        self.assertTrue(operations.read_run(identifier)['log_cleaned_at'])
        self.assertTrue(operations.read_log(identifier,'tail')['log_unavailable'])
        self.assertTrue(all(p.exists() for _,p in protected))
        self.assertEqual(log_storage.preview(90)['count'],0)
        self.assertEqual(log_storage.execute({'token':plan['token'],'confirm':plan['confirm']})['count'],0)
        # Empty index log_path must not turn automatic expiry into unlink(directory).
        self.assertEqual(journal.expire(operations._directory,(business_now()-dt.timedelta(days=90)).isoformat(' '),500),1)

    def test_full_search_block_and_scan_boundaries_and_live_append(self):
        identifier, path = self.run_log(status='running')
        needle = '慢查询.*'
        encoded = needle.encode()
        offsets = [log_search.BLOCK_BYTES - 1, log_search.SCAN_BYTES - 2, log_search.SCAN_BYTES + 600]
        with path.open('wb') as stream:
            for at in offsets:
                stream.seek(at - 250)
                stream.write(('汉' * 83 + 'A').encode() + encoded)
            stream.write(b' after')
        query = {'run_id': identifier, 'query': needle}
        page = log_search.search_log(query)
        with path.open('ab') as stream:
            stream.write(encoded)
        self.assertTrue(page['has_more'])
        self.assertEqual([m['offset'] for m in page['matches']], offsets[:2])
        later = log_search.search_log(dict(query, offset=page['next_offset'], snapshot_size=page['snapshot_size']))
        self.assertFalse(later['has_more'])
        self.assertEqual([m['offset'] for m in later['matches']], offsets[2:])
        self.assertEqual(later['next_offset'], page['snapshot_size'])
        for hit in page['matches'] + later['matches']:
            section = operations.read_log(identifier, hit['context_offset'])
            self.assertTrue(section['content'].startswith(hit['before'] + hit['text']))
            self.assertNotIn('\ufffd', hit['before'])
            self.assertLessEqual(hit['offset'] - hit['context_offset'], log_search.CONTEXT_BYTES)

    def test_full_search_pages_dense_matches_and_handles_changed_or_missing_file(self):
        identifier, path = self.run_log()
        operations.update_run(identifier, log_truncated=True)
        path.write_bytes(b'aa' * 40)
        query = {'run_id': identifier, 'query': 'aa'}
        page = log_search.search_log(query)
        self.assertTrue(page['log_truncated'])
        self.assertEqual(len(page['matches']), log_search.PAGE_HITS)
        later = log_search.search_log(dict(query, offset=page['next_offset'], snapshot_size=page['snapshot_size']))
        self.assertEqual([m['offset'] for m in page['matches'] + later['matches']], list(range(0, 80, 2)))
        self.assertFalse(later['has_more'])
        path.write_bytes(b'short')
        with self.assertRaises(log_search.SearchError) as changed:
            log_search.search_log(dict(query, snapshot_size=page['snapshot_size']))
        self.assertEqual(changed.exception.status, 409)
        self.assertEqual(log_search.search_log(dict(query, query='SHORT'))['matches'], [])
        path.unlink()
        self.assertTrue(log_search.search_log(query)['log_unavailable'])

    def test_full_search_uses_execution_read_permissions_and_validates_request(self):
        identifier, path = self.run_log()
        path.write_bytes('上文\n错误 <x>\n下文'.encode())
        api_path = '/api/taskinfo/run-log-search'
        client = self.app.test_client()
        query = {'run_id': identifier, 'query': '错误'}
        self.assertEqual(client.post(api_path, json=query).status_code, 401)
        with GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_users(username,password_hash,role,enabled) VALUES(?,?,?,?)',
                           params=('search-viewer', generate_password_hash('viewer-password'), 'viewer', 1))
        login = client.post('/api/user/login', json={'username': 'search-viewer', 'password': 'viewer-password'})
        self.assertEqual(client.post(api_path, json=query).status_code, 403)
        headers = {'X-CSRF-Token': login.json['data']['csrf_token']}
        page = client.post(api_path, json=query, headers=headers)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.json['data']['matches'][0]['offset'], len('上文\n'.encode()))
        for bad in [{'offset': -1}, {'offset': True}, {'query': ' \n'}, {'snapshot_size': '9'}, {'query': '汉' * 171}]:
            self.assertEqual(client.post(api_path, json=dict(query, **bad), headers=headers).status_code, 400)
        self.assertEqual(client.post(api_path, json=dict(query, run_id='bad'), headers=headers).status_code, 404)

    def test_changed_files_and_external_links_are_skipped(self):
        identifier,path=self.run_log()
        plan=log_storage.preview(90)
        path.write_text('changed')
        result=log_storage.execute({'token':plan['token'],'confirm':plan['confirm']})
        self.assertEqual(result['skipped'],1)
        outside=Path(self.tmp.name)/'outside.txt'
        outside.write_text('KEEP')
        path.unlink();path.symlink_to(outside)
        self.assertEqual(log_storage.preview(90)['count'],0)
        self.assertEqual(outside.read_text(),'KEEP')

    def test_old_database_log_preview_is_bounded(self):
        identifier='f'*32
        with GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_run_history(id,pid,taskname,state,tasklog,start_time,end_time) VALUES(?,?,?,?,?,?,?)',params=(identifier,'storage-test','huge',0,'START'+'x'*200000+'END',business_now(),business_now()))
        client=self.app.test_client()
        login=client.post('/api/user/login',json={'username':'admin','password':'test-password'})
        response=client.post('/api/taskinfo/taskLogDetail?pid=storage-test',headers={'X-CSRF-Token':login.json['data']['csrf_token']})
        self.assertEqual(response.status_code,200)
        self.assertLess(len(response.json['data']),66000)
        self.assertTrue(response.json['data'].endswith('END'))

    def test_cleanup_api_is_admin_only_and_requires_csrf(self):
        path='/api/admin/operational/log-storage'
        client=self.app.test_client()
        self.assertEqual(client.get(path).status_code,401)
        login=client.post('/api/user/login',json={'username':'admin','password':'test-password'})
        self.assertEqual(client.get(path+'?days=1').status_code,400)
        self.assertEqual(client.post(path,json={}).status_code,403)
        self.assertEqual(client.post(path,json={},headers={'X-CSRF-Token':login.json['data']['csrf_token']}).status_code,400)
        with GaussDB() as db:
            db.execute_sql('INSERT INTO wfs_users(username,password_hash,role,enabled) VALUES(?,?,?,?)',params=('log-viewer',generate_password_hash('viewer-password'),'viewer',1))
        viewer=self.app.test_client()
        viewer.post('/api/user/login',json={'username':'log-viewer','password':'viewer-password'})
        self.assertEqual(viewer.get(path).status_code,403)

    def test_plan_rechecks_terminal_state_before_unlinking(self):
        identifier,path=self.run_log()
        plan=log_storage.preview(90)
        operations.update_run(identifier,status='running')
        result=log_storage.execute({'token':plan['token'],'confirm':plan['confirm']})
        self.assertEqual(result['skipped'],1)
        self.assertTrue(path.exists())
