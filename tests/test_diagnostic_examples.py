"""Each bundled input fails naturally, then succeeds after an input-only repair."""
import ast
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'examples/tasks/diagnostics'


class DiagnosticExamples(unittest.TestCase):
    def test_inputs_explain_failures(self):
        repairs = {
            'stock_import': ('FileNotFoundError', 'stocks.csv', None, 'stock.csv'),
            'order_totals': ('KeyError', 'orders.csv', 'paid_amount', 'amount'),
            'settlement_day': ('ValueError', 'batches.json', '2026/12/11', '2026-12-11'),
            'channel_rates': ('ZeroDivisionError', 'channels.json', '"visits": 0', '"visits": 25'),
        }
        profiles = json.loads((ROOT / 'catalog.json').read_text())
        self.assertCountEqual([item['folder'] for item in profiles], repairs)
        for item in profiles:
            folder = item['folder']
            with self.subTest(folder=folder), tempfile.TemporaryDirectory() as tmp:
                self.assertFalse(item['retry_enabled'])
                path = shutil.copytree(ROOT / folder, Path(tmp) / 'task')
                for script in path.glob('*.py'):
                    self.assertFalse(any(isinstance(node, ast.Raise) for node in ast.walk(ast.parse(script.read_text()))))
                command = [sys.executable, '-B', str(path / 'main.py')]
                run = subprocess.run(command, cwd=tmp, capture_output=True, text=True, timeout=10)
                error, filename, old, new = repairs[folder]
                self.assertNotEqual(run.returncode, 0)
                self.assertIn(error, run.stderr)
                source = path / filename
                if old is None:
                    source.rename(path / new)
                else:
                    source.write_text(source.read_text().replace(old, new))
                subprocess.run(command, cwd=tmp, check=True, capture_output=True, timeout=10)
