"""Review only safe code from the selected release while retaining physical line anchors."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.bootstrap import ai_optimization as review
from app.bootstrap import task_source


class ReviewSourceTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.task = root / 'group' / 'sample'
        self.task.mkdir(parents=True)
        self.spec = dict(pid='demo', task_release='v1', task_dir=self.task, main_file='main.py')
        self.enterContext(patch.object(task_source, 'TASK_DIR', root))

    def write(self, path, data):
        dest = self.task / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data if isinstance(data, bytes) else data.encode())
        return dest

    def test_whole_directory_including_unimported_sources_and_safe_embedded_sql(self):
        sample = ('from somewhere import NewDB\n'
                  'query = """SELECT a.id\n'
                  "FROM accounts a LEFT JOIN orders b ON a.id = b.account WHERE b.notes = 'customer-data'\n"
                  'ORDER BY b.created LIMIT 152"""\n'
                  'cursor.execute(query)\n'
                  'password = (\n    "secret-pass"\n)\n'
                  'config = {"api_key": 827364, "name": "secret-user"}\n'
                  'dynamic = f"SELECT {user_input} FROM customer_accounts"\n'
                  '# internal-note\nraise RuntimeError("never executed")\n')
        self.write('main.py', sample)
        self.write('unused/helper.py', 'def aggregate(rows):\n    return sorted(rows)\n')
        self.write('ddl/view.sql', "SELECT * -- private-comment\nFROM report WHERE name = 'private-id';\n")
        self.write('scripts/run.sh', "set -eu\nrun_report 'private-shell'\n")
        self.write('scripts/report.ts', 'const lines = items.map(x => x.total)\n')
        for path in ['settings.py', '.env', 'resources/orders.json', 'deps/node_modules/lib.js', '.git/hook.sh']:
            self.write(path, 'exceptional-secret')
        meta, *blocks = review.sources(self.spec)
        coverage = meta['coverage']
        self.assertEqual(meta['source_version'], ['v1', 'main.py'])
        self.assertEqual((coverage['files_total'], coverage['files_reviewed'], coverage['partial']), (5, 5, False))
        self.assertEqual(set(b['file'] for b in blocks),
                         {'main.py', 'unused/helper.py', 'ddl/view.sql', 'scripts/run.sh', 'scripts/report.ts'})
        serialized = repr(blocks)
        for private in ('customer-data', '152', '827364', 'secret-user', 'secret-pass', 'user_input',
                        'customer_accounts', 'internal-note', 'private-comment', 'private-id', 'private-shell',
                        'never executed', 'exceptional-secret'):
            self.assertNotIn(private, repr([b['lines'] for b in blocks]))
        main = next(b for b in blocks if b['file'] == 'main.py')
        self.assertEqual(main['sha256'], hashlib.sha256(sample.encode()).hexdigest())
        self.assertIn('LEFT JOIN orders', main['lines'][3-main['start_line']])
        self.assertIn('ORDER BY b.created LIMIT ?', main['lines'][4-main['start_line']])
        self.assertIn('cursor.execute', main['lines'][5-main['start_line']])
        self.assertIn(7, main['hidden_lines'])
        self.assertNotIn('resources/orders.json', serialized)

    def test_incomplete_or_sensitive_files_never_masquerade_as_reviewed(self):
        self.write('main.py', "print(1)\n")
        self.write('data.sql', 'COPY t FROM STDIN;\nraw-customer-data\n\\.\n')
        self.write('ops/setup.sh', "cat <<EOF\nraw-customer-data\nEOF\n")
        self.write('other.py', b'\x00\x01\x00')
        self.write('garbled.py', "a = '''long-private-value\n")
        self.write('report.sql', 'select 1\n')
        self.write('notes.py', '# notes only\n')
        self.write('local.py', 'password = private_variable\n')
        if os.name != 'nt':
            outside = self.task.parent / 'other.sql'
            outside.write_text('raw-customer-data')
            (self.task / 'external.sql').symlink_to(outside)
        meta, *blocks = review.sources(self.spec)
        coverage = meta['coverage']
        self.assertTrue(coverage['partial'])
        self.assertEqual(coverage['files_reviewed'], 2)
        self.assertEqual(coverage['files_skipped'], coverage['files_total'] - 2)
        self.assertEqual({b['file'] for b in blocks}, {'main.py', 'report.sql'})
        self.assertNotIn('raw-customer-data', repr(blocks))

    def test_round_robin_budget_preserves_reported_ranges_and_counts(self):
        self.write('main.py', ''.join(f'data = list(sorted(items)) # {i}\n' for i in range(240)))
        self.write('another.py', 'for item in rows:\n    db.commit()\n')
        self.write('last.py', 'pass\n')
        with patch.object(review, 'MAX_BATCHES', 1), patch.object(review, 'MAX_FILES', 2):
            meta, *blocks = review.sources(self.spec)
        c = meta['coverage']
        self.assertEqual((c['files_reviewed'], c['files_partial'], c['files_skipped']), (1, 1, 1))
        self.assertEqual(set(b['file'] for b in blocks), {'main.py', 'another.py'})
        self.assertTrue(all(b['batch'] == 0 and len(b['lines']) == b['end_line'] - b['start_line'] + 1 for b in blocks))
        with patch.object(review, 'MAX_COVERAGE_BYTES', 16):
            coverage = review.sources(self.spec)[0]['coverage']
        self.assertEqual((coverage['files_omitted'], coverage['files_total']), (3, 3))

    def test_manifest_pin_checked_against_current_file_bytes(self):
        self.write('main.py', 'from_current_tree = True\n')
        published = {'manifest': [{'path':'main.py', 'size':10, 'sha256':'0'*64}]}
        self.spec.update(managed=True)
        with patch('app.bootstrap.task_packages.release', return_value=published), \
                patch('app.bootstrap.task_packages.storage_root', return_value=self.task.parent.parent):
            meta, *blocks = review.sources(self.spec)
        self.assertFalse(blocks)
        self.assertEqual(meta['coverage']['files'][0]['status'], 'skipped')
        self.assertTrue(meta['coverage']['partial'])

    def test_long_or_credential_lines_cannot_supply_anchors(self):
        self.write('main.py', 'data = ' + 'a' * 2100 + '\npassword = secret_value\nprint(data)\n')
        meta, *blocks = review.sources(self.spec)
        self.assertTrue(meta['coverage']['partial'])
        self.assertEqual(meta['coverage']['files_partial'], 1)
        self.assertEqual(blocks[0]['hidden_lines'][:2], [1, 2])
        self.assertNotIn('secret_value', json.dumps(blocks))
