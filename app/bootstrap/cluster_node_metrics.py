"""Lightweight node resource sampling on the release agent's heartbeat."""
import os
from pathlib import Path
from threading import Lock
from time import monotonic

from app.bootstrap.system_metrics import (
    _read_proc_meminfo,
    _read_proc_meminfo_percent,
    _read_proc_stat_cpu_times,
)


class NodeResourceSampler:
    def __init__(self, cgroup=None, *, proc='/proc', clock=monotonic):
        self.cgroup = Path(cgroup) if cgroup else None
        self.proc = Path(proc)
        self.clock = clock
        self._lock = Lock()
        self._previous = None
        self._sampled_at = None
        self._sample = None

    @staticmethod
    def _percent(used, total):
        if total <= 0 or used < 0:
            return None
        return round(min(100.0, 100.0 * (used / total)), 1)

    def _number(self, filename, key):
        for line in (self.cgroup / filename).read_text(encoding='ascii').splitlines():
            name, value = line.split()
            if name == key:
                return int(value)
        return None

    def _capacity(self):
        quota, period = (self.cgroup / 'cpu.max').read_text(encoding='ascii').split()
        cores = os.cpu_count() or 1
        try:
            ranges = (self.cgroup / 'cpuset.cpus.effective').read_text(encoding='ascii').strip()
            if ranges:
                cores = sum(int(end or start) - int(start) + 1
                            for start, _, end in (entry.partition('-') for entry in ranges.split(',')))
        except OSError:
            pass
        return min(cores, int(quota) / int(period)) if quota != 'max' else cores

    def _cpu(self, now):
        previous = self._previous
        # A missing counter resets the baseline rather than retaining an old value.
        self._previous = None
        if self.cgroup is not None:
            usage = self._number('cpu.stat', 'usage_usec')
            if usage is None:
                return None
            self._previous = (usage, now)
            if previous is None:
                return None
            return self._percent(usage - previous[0], (now - previous[1]) * 1_000_000 * self._capacity())
        current = _read_proc_stat_cpu_times(self.proc / 'stat')
        self._previous = current
        if current is None or previous is None:
            return None
        idle_delta, total_delta = (new - old for new, old in zip(current, previous))
        if idle_delta < 0:
            return None
        return self._percent(total_delta - idle_delta, total_delta)

    def _memory(self):
        if self.cgroup is None:
            return _read_proc_meminfo_percent(self.proc / 'meminfo')
        used = int((self.cgroup / 'memory.current').read_text(encoding='ascii'))
        limit = (self.cgroup / 'memory.max').read_text(encoding='ascii').strip()
        if limit == 'max':
            limit = _read_proc_meminfo(self.proc / 'meminfo').get('MemTotal', 0) * 1024
        try:
            inactive = self._number('memory.stat', 'inactive_file') or 0
        except OSError:
            inactive = 0
        return self._percent(max(0, used - inactive), int(limit))

    def sample(self):
        with self._lock:
            now = self.clock()
            if self._sampled_at is not None and now - self._sampled_at < 1:
                return self._sample
            try:
                cpu = self._cpu(now)
            except (OSError, ValueError, OverflowError, ZeroDivisionError):
                cpu = None
            try:
                memory = self._memory()
            except (OSError, ValueError, OverflowError):
                memory = None
            self._sample = dict(cpu=cpu, memory=memory, scope='cgroup' if self.cgroup is not None else 'host')
            self._sampled_at = now
            return self._sample
