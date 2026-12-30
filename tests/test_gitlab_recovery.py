"""Recovery must reject invalid bindings before touching an existing schedule."""
import unittest
from unittest.mock import patch

from app.bootstrap import gitlab_tasks as tasks, gitlab_updates as updates


class RecoveryBindingTests(unittest.TestCase):
    def setUp(self):
        self.owner = dict(pid='original', revision=3, deleted_at=None)
        self.item = dict(kind='recover', path='app/jobs/team/report',
                         recovery=dict(pid='original', revision=3))
        self.bindings = [dict(pid=f'task_{i}', path=f'jobs/team/task_{i}', commit='') for i in range(100)]
        self.enterContext(patch.object(tasks, '_candidate', return_value=self.item))
        self.enterContext(patch.object(tasks.version_registry, 'task', return_value=self.owner))
        self.enterContext(patch.object(updates, 'configuration', return_value=dict(revision=5, tasks=self.bindings)))
        self.save = self.enterContext(patch.object(updates, 'save_configuration'))
        self.write = self.enterContext(patch.object(tasks.version_registry, 'write_task', return_value=self.owner))
        self.recycle = self.enterContext(patch.object(tasks.release_coordinator, 'recycle'))
        self.pause = self.enterContext(patch('app.bootstrap.schedule_config.disable_saved_schedule_for_recycle'))
        self.get_job = self.enterContext(patch('app.extensions.scheduler.get_job', return_value=object()))
        self.remove_job = self.enterContext(patch('app.extensions.scheduler.remove_job'))

    def assert_rejected_without_changes(self, message):
        before = dict(self.owner)
        with self.assertRaisesRegex(updates.GitLabError, message) as error:
            tasks.recover('candidate', 'admin')
        self.assertEqual(error.exception.status, 400)
        self.assertEqual(self.owner, before)
        self.recycle.assert_not_called()
        self.pause.assert_not_called()
        self.get_job.assert_not_called()
        self.remove_job.assert_not_called()
        self.write.assert_not_called()
        self.save.assert_not_called()

    def test_rejects_101st_binding_before_pausing_or_restoring(self):
        for deleted in (None, '2026-11-16 12:00:00'):
            with self.subTest(deleted=deleted):
                self.owner['deleted_at'] = deleted
                self.assert_rejected_without_changes('最多绑定 100 个任务')

    def test_rejects_overlapping_directories_before_pausing(self):
        self.bindings[:] = [dict(pid='other', path='app/jobs/team/report/nested', commit='')]
        self.assert_rejected_without_changes('任务编号和绑定目录不能重复或互相包含')

    def test_replacing_existing_binding_at_capacity_succeeds(self):
        self.bindings[0] = dict(pid='original', path='old/task', commit='a' * 40)
        tasks.recover('candidate', 'admin')
        self.pause.assert_called_once_with('original', actor='admin')
        self.remove_job.assert_called_once_with('original')
        self.save.assert_called_once_with(dict(revision=5, tasks=self.bindings[1:] + [
            dict(pid='original', path=self.item['path'], commit=''),
        ]))
