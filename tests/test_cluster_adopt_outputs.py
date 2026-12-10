"""Historical output adoption uses recorded per-run identity and local node data."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

import test_local_integration
from app.bootstrap import cluster_artifacts, task_artifacts
from app.bootstrap.operations import create_run, update_run

adopt = runpy.run_path(str(Path(__file__).resolve().parents[1]/'deploy/cluster/adopt_outputs.py'))['adopt']


class AdoptOutputTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(task_artifacts, 'DATA_DIR', self.root/'data'))
        stack.enter_context(patch.dict(os.environ, dict(
            WFS_ARTIFACT_NODE='a', WFS_ARTIFACT_PEERS='{"a": "https://a.internal"}',
            WFS_ARTIFACT_ROOT=str(self.root/'replica'), WFS_ARTIFACT_CA='ca.pem',
            WFS_ARTIFACT_CERT='a.pem', WFS_ARTIFACT_KEY='a.key')))

    def test_preview_import_and_idempotent_repeat_for_regular_and_trial_runs(self):
        for source in ('manual', 'trial'):
            with self.subTest(source=source):
                run = create_run('same', source=source)
                update_run(run, status='failed', output_layout='per-run-v1')
                trial = source == 'trial'
                output = task_artifacts.output_directory('same', run, create=True, trial=trial)[2]
                (output/'report.txt').write_text(source)
                # A same-named directory under the other tree is unrelated to this run.
                wrong = task_artifacts.output_directory('same', run, create=True, trial=not trial)[2]
                (wrong/'unrelated.txt').write_text('unrelated')
                preview = adopt(run)
                self.assertEqual(preview['status'], 'preview')
                self.assertEqual(preview['files'], {'report.txt': {'size': len(source)}})
                self.assertIsNone(cluster_artifacts.record(run))
                if source == 'manual':
                    self.assertFalse((self.root/'replica').exists())
                imported = adopt(run, apply=True)
                self.assertEqual(imported['status'], 'sealed')
                self.assertEqual(imported['replicas'], ['a'])
                digest = hashlib.sha256(source.encode()).hexdigest()
                self.assertEqual(imported['files'], {'report.txt': {'size': len(source), 'sha256': digest}})
                (output/'report.txt').write_text('changed after sealing')
                repeated = adopt(run, apply=True)
                self.assertEqual(repeated, dict(imported, status='already_sealed'))
                with task_artifacts.open_output(run, 'report.txt')[1] as stream:
                    self.assertEqual(stream.read().decode(), source)

    def test_reject_unknown_shared_missing_active_wrong_node_or_other_identity(self):
        run = create_run('shared')
        update_run(run, status='success')
        shared = self.root/'data'/'task-data'/'shared'
        shared.mkdir(parents=True)
        (shared/'report.txt').write_text('unknown origin')
        with self.assertRaisesRegex(ValueError, '共享'):
            adopt(run, apply=True)
        update_run(run, output_layout='per-run-v1')
        with self.assertRaisesRegex(ValueError, '缺少'):
            adopt(run, apply=True)
        # Neither a sibling run nor a different task with this ID proves ownership.
        task_artifacts.output_directory('other', run, create=True)
        with self.assertRaisesRegex(ValueError, '缺少'):
            adopt(run)
        task_artifacts.output_directory('shared', run, create=True)
        update_run(run, status='running')
        with self.assertRaisesRegex(ValueError, '已结束'):
            adopt(run, apply=True)
        update_run(run, status='success', execution_node='b')
        with self.assertRaisesRegex(ValueError, '来源'):
            adopt(run, apply=True)
        self.assertIsNone(cluster_artifacts.record(run))
        update_run(run, execution_node='')
        cluster_artifacts.declare(run, 'shared', False, 'b')
        with self.assertRaisesRegex(ValueError, '登记'):
            adopt(run, apply=True)
        self.assertIsNone(cluster_artifacts.record(run)['files'])
