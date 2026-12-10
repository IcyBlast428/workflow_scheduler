from pathlib import Path
import tempfile
import unittest

from app.bootstrap.cluster_node_metrics import NodeResourceSampler


class NodeResourceMetricsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.proc = self.root / 'proc'
        self.proc.mkdir()
        self.now = 0

    def test_host_uses_counter_delta_and_reports_memory_before_cpu(self):
        (self.proc / 'stat').write_text('cpu 200 0 100 700 0 0 0 0 10 0\n', encoding='ascii')
        (self.proc / 'meminfo').write_text('MemTotal: 1000 kB\nMemAvailable: 560 kB\n', encoding='ascii')
        sampler = NodeResourceSampler(proc=self.proc, clock=lambda: self.now)
        self.assertEqual(sampler.sample(), {'cpu': None, 'memory': 44.0, 'scope': 'host'})
        (self.proc / 'stat').write_text('cpu 240 0 110 750 0 0 0 0 40 0\n', encoding='ascii')
        self.now = 5
        self.assertEqual(sampler.sample(), {'cpu': 50.0, 'memory': 44.0, 'scope': 'host'})
        (self.proc / 'stat').write_text('cpu invalid\n', encoding='ascii')
        (self.proc / 'meminfo').unlink()
        self.now = 10
        self.assertEqual(sampler.sample(), {'cpu': None, 'memory': None, 'scope': 'host'})

    def test_cgroup_uses_node_working_set_and_capacity(self):
        group = self.root / 'cgroup'
        group.mkdir()
        (self.proc / 'meminfo').write_text('MemTotal: 1024 kB\n', encoding='ascii')
        (group / 'memory.max').write_text('max\n', encoding='ascii')
        (group / 'memory.current').write_text('655360\n', encoding='ascii')
        (group / 'memory.stat').write_text('inactive_file 131072\n', encoding='ascii')
        (group / 'cpuset.cpus.effective').write_text('0-2,4\n', encoding='ascii')
        (group / 'cpu.max').write_text('max 100000\n', encoding='ascii')
        (group / 'cpu.stat').write_text('usage_usec 2000000\n', encoding='ascii')
        sampler = NodeResourceSampler(group, proc=self.proc, clock=lambda: self.now)
        self.assertEqual(sampler.sample(), {'cpu': None, 'memory': 50.0, 'scope': 'cgroup'})
        (group / 'cpu.stat').write_text('usage_usec 3000000\n', encoding='ascii')
        self.now = 1
        self.assertEqual(sampler.sample(), {'cpu': 25.0, 'memory': 50.0, 'scope': 'cgroup'})
        (group / 'cpu.max').write_text('150000 100000\n', encoding='ascii')
        (group / 'cpu.stat').write_text('usage_usec 3750000\n', encoding='ascii')
        (group / 'memory.max').write_text('2097152\n', encoding='ascii')
        self.now = 2
        self.assertEqual(sampler.sample(), {'cpu': 50.0, 'memory': 25.0, 'scope': 'cgroup'})
