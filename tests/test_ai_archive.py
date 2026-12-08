import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.bootstrap import ai_archive, ai_precompute


def key(value):
    return hashlib.sha256(value.encode()).hexdigest()


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, WFS_DATA_DIR=self.directory, WFS_SECRET_KEY='test-secret'))
        self.result = dict(id='a' * 32, status='done', model='model A', answer='internal answer',
                           evidence=[{'id': 'E1', 'text': 'internal source'}])

    def test_encrypted_results_are_bound_to_source_and_atomic(self):
        one, two = key('v1'), key('v2')
        ai_archive.save(one, self.result)
        path = ai_archive._path(one)
        self.assertNotIn(b'internal', path.read_bytes())
        self.assertGreater(ai_archive.load(one)['saved_at'], 0)
        self.assertNotIn('evidence', ai_archive.load(one))
        ai_archive._path(two).write_bytes(path.read_bytes())
        self.assertIsNone(ai_archive.load(two))
        with patch.object(ai_archive.os, 'replace', side_effect=OSError('disk full')):
            ai_archive.save(one, {**self.result, 'answer': 'replacement'})
        self.assertEqual(ai_archive.load(one)['answer'], 'internal answer')
        self.assertFalse(list(Path(self.directory).rglob('*.tmp')))
        with self.assertRaises(ValueError):
            ai_archive.load('../../test')

    def test_expiry_and_capacity_evict_old_results_only(self):
        with patch.object(ai_archive, 'MAX_RESULTS', 2):
            ai_archive.save(key('expired'), self.result)
            path = ai_archive._path(key('expired'))
            os.utime(path, (1, 1))
            self.assertIsNone(ai_archive.load(key('expired')))
            for name in ['one', 'two', 'three']:
                ai_archive.save(key(name), self.result)
            self.assertFalse(path.exists())
            self.assertEqual(len(list(path.parent.glob('*.result'))), 2)


class BackgroundAnalysisTests(unittest.TestCase):
    def setUp(self):
        from app.bootstrap import ai_jobs
        self.jobs = self.enterContext(patch.object(ai_jobs, 'analyses'))
        self.jobs.recovery_delay.return_value = None
        self.profile = {'id': 'id', 'model': 'm', 'revision': 1, 'precompute': True, 'base_url': 'http://model/v1',
                        'disable_thinking': True}
        self.active = self.enterContext(patch.object(ai_precompute.ai_provider, 'active_profile', return_value=self.profile))
        self.registry = self.enterContext(patch.object(ai_precompute, 'discover_task_specs', return_value=[
            {'pid':'t','task_release':'v1','main_file':'main.py'}, {'pid':'draft'}]))
        self.failures = self.enterContext(patch.object(ai_precompute, 'recent_failures', return_value=[]))
        self.evidence = self.enterContext(patch.object(ai_precompute.ai_evidence, 'build_evidence',
                                                      return_value=[dict(label='code', text='sample', source_version=['v1', 'main.py'])]))
        self.load = self.enterContext(patch.object(ai_archive, 'load', return_value=None))
        self.enterContext(patch.object(ai_archive, 'present', return_value=True))
        self.eligible = self.enterContext(patch.object(ai_precompute.task_description, 'needs_initial', return_value=True))
        self.apply = self.enterContext(patch.object(ai_precompute.task_description, 'apply_initial'))
        self.worker = ai_precompute.Precompute()

    def test_offline_backoff_and_no_scan_until_idle(self):
        self.active.return_value = None
        self.assertGreaterEqual(self.worker.tick(), 60)
        self.active.return_value = self.profile
        self.jobs.idle.return_value = False
        self.worker.tick()
        self.registry.assert_not_called()
        self.jobs.idle.return_value = True
        self.jobs.submit.return_value = {'id': 'job'}
        self.worker.tick()
        self.assertEqual(self.jobs.submit.call_args.args[:2], ('description', {'pid':'t'}))
        self.assertTrue(self.jobs.submit.call_args.kwargs['background'])
        self.jobs.internal_result.return_value = {'status': 'running'}
        self.worker.tick()
        self.jobs.internal_result.return_value = {'status': 'failed'}
        self.assertGreaterEqual(self.worker.tick(), 60)
        self.jobs.submit.assert_called_once()

    def test_precompute_waits_and_only_submits_a_recovery_probe_when_ready(self):
        self.jobs.idle.return_value = True
        self.jobs.recovery_delay.return_value = 20
        self.assertEqual(self.worker.tick(), 20)
        self.registry.assert_not_called()
        self.jobs.submit.assert_not_called()
        self.jobs.recovery_delay.return_value = 0
        self.assertEqual(self.worker.tick(), 5)
        self.registry.assert_not_called()
        self.jobs.submit.assert_called_once_with('generation_test', {}, [], self.profile, background=True)

    def test_restart_reuses_archive_and_new_versions_are_rechecked(self):
        self.jobs.idle.return_value = True
        self.load.return_value = {'answer': 'persisted'}
        self.worker.tick()
        self.worker.tick()
        self.evidence.assert_not_called()
        self.apply.assert_called_once_with('t', 'v1', 'main.py', 'persisted')
        self.assertEqual(self.load.call_count, 2)
        self.worker.scan_at = 0
        self.worker.tick()
        self.assertEqual(self.load.call_count, 2)
        self.registry.return_value[0]['main_file'] = 'new.py'
        self.worker.scan_at = 0
        self.worker.tick()
        self.assertEqual(self.load.call_count, 3)
        self.jobs.submit.assert_not_called()

    def test_skip_catalog_candidate_when_version_changes_during_collection(self):
        self.jobs.idle.return_value = True
        self.evidence.return_value = [dict(source_version=['v2', 'main.py'])]
        self.worker.tick()
        self.jobs.submit.assert_not_called()
        self.apply.assert_not_called()
        self.assertEqual(self.worker.scan_at, 0)

    def test_existing_descriptions_only_queue_optimization(self):
        self.eligible.return_value = False
        self.jobs.idle.return_value = True
        self.jobs.submit.return_value = {'id': 'job'}
        self.worker.tick()
        self.assertEqual(self.jobs.submit.call_args.args[0], 'optimization')
        self.apply.assert_not_called()

    def test_failures_share_idle_capacity_and_noisy_task_has_a_cooldown(self):
        self.jobs.idle.return_value = True
        self.jobs.internal_result.return_value = {'status': 'done', 'answer': '完成说明'}
        self.jobs.submit.return_value = {'id': 'completed'}
        self.failures.return_value = [('t','r1','failure'), ('u','r2','failure')]
        self.worker.tick()
        self.worker.tick()
        self.worker.tick()
        self.assertEqual([call.args[0] for call in self.jobs.submit.call_args_list], ['failure','description','failure'])
        self.assertEqual(self.jobs.submit.call_args_list[0].args[1], {'run_id':'r1'})
        self.failures.return_value = [('t','r3','failure')]
        self.worker.scan_at = 0
        self.worker.tick()
        self.assertEqual(self.jobs.submit.call_args.args[0], 'optimization')
