"""Test the extracted rules and their availability in isolated task environments."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from app.bootstrap import shared_sdk
from app.shared.nacos_fields import merge, validate
from app.shared.parameters import parameters
from app.shared.redaction import redact_excerpt, redact_text
from app.shared.sql import qmark_parameters
from app.shared.statistics import summarize


class SharedRulesTests(unittest.TestCase):
    def test_qmarks_in_comments_identifiers_and_literals_are_not_parameters(self):
        sql = """SELECT ?, 'it''s ? 8%', "?", `?` /* ?% */ -- ?
WHERE x LIKE ? AND y % 2 = ? # ?%"""
        self.assertEqual(qmark_parameters(sql), """SELECT %s, 'it''s ? 8%%', "?", `?` /* ?%% */ -- ?
WHERE x LIKE %s AND y %% 2 = %s # ?%%""")

    def test_duration_summary_pools_samples_without_mutating_input(self):
        values = list(range(20, 0, -1))
        self.assertEqual(summarize(values), dict(samples=20, p50_ms=10, p95_ms=19, max_ms=20, mean_ms=10.5))
        self.assertEqual(values[0], 20)
        self.assertIsNone(summarize([]))

    def test_redaction_handles_multiline_secrets_and_partial_excerpts(self):
        self.assertEqual(redact_text('ok\npassword = secret\nnext'), 'ok\n［已脱敏］\nnext')
        self.assertEqual(redact_text('ok\ntoken: |\n  hidden\nnext'), 'ok\n［已脱敏］')
        for start in ('-----BEGIN PRIVATE KEY-----\n', 'password: |\n'):
            self.assertEqual(redact_excerpt([start, 'hidden\n'], 1, 2), '［可能包含多行凭据，本片段已省略］')
        self.assertEqual(redact_excerpt(['ok\n', 'Bearer abcdef\n'], 1, 2), '［已脱敏］')

    def test_parameter_validation_keeps_false_zero_and_explicit_empty(self):
        value = {'zero': 0, 'enabled': False, 'empty': {}}
        self.assertEqual(parameters(value), value)
        for invalid in ([], {'a': float('nan')}, {'1name': 2}, {'arg': 'a' * 16000}):
            with self.assertRaises(ValueError):
                parameters(invalid)

    def test_binding_merge_preserves_unmanaged_keys_and_explicit_encoding(self):
        binding = validate(dict(data_id='report', fields={'password': 'pw'}, password_encoding='base64'))
        original = dict(host='db', port=5432, db='reports', user='reader', pw='b2xk', extra={'x': 3})
        updated = merge(binding, original, {'password': 'new'})
        self.assertEqual(updated, dict(original, pw='bmV3'))
        self.assertEqual(original['pw'], 'b2xk')
        self.assertIsNot(original['extra'], updated['extra'])


class FrozenSdkTests(unittest.TestCase):
    def test_snapshot_and_wheel_can_load_shared_rules_without_checkout(self):
        from scripts.build_task_sdk import build
        with tempfile.TemporaryDirectory() as root:
            digest = shared_sdk.freeze(root)
            self.assertTrue(shared_sdk.verify(root, digest))
            # -I -S removes both the checkout and the installed environment as fallbacks.
            code = """import sys
sys.path.insert(0, sys.argv[1])
from app.bootstrap.dispatch_capacity import aggregate
from app.shared import errors, nacos_fields, parameters, redaction, sql, statistics
assert sql.qmark_parameters('SELECT ?') == 'SELECT %s'
"""
            for source in (Path(root) / 'shared-sdk', build('0.0.1', root)):
                with self.subTest(source=source):
                    proc = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(source)],
                                          capture_output=True, timeout=30, cwd=root)
                    self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_existing_snapshot_remains_frozen_after_adding_shared_package(self):
        with tempfile.TemporaryDirectory() as root:
            old = Path(root) / 'old' / 'app' / 'bootstrap' / 'shared_sdk.py'
            old.parent.mkdir(parents=True)
            old.write_text('# old task SDK\n', encoding='utf-8')
            with patch.object(shared_sdk, '__file__', str(old)):
                digest = shared_sdk.freeze(root)
            self.assertEqual(shared_sdk.freeze(root), digest)
            self.assertTrue(shared_sdk.verify(root, digest))
            self.assertFalse((Path(root) / 'shared-sdk' / 'app' / 'shared').exists())
