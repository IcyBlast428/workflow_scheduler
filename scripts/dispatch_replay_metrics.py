"""Whole-run samples for the isolated scheduler benchmark only."""
from array import array
from collections import deque
import os
from pathlib import Path
import time

from app.bootstrap import dispatch_control, runtime_metrics
from app.bootstrap.dispatch_capacity import COUNTERS


if os.name == 'nt':
    import ctypes
    from ctypes import wintypes

    class _ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('page_faults', wintypes.DWORD),
                    ('peak_rss', ctypes.c_size_t), ('rss', ctypes.c_size_t),
                    ('quota_and_pagefile', ctypes.c_size_t * 6)]


def _rss_mib():
    try:
        if os.name == 'nt':
            stats = _ProcessMemoryCounters()
            stats.size = ctypes.sizeof(stats)
            if ctypes.windll.psapi.GetProcessMemoryInfo(wintypes.HANDLE(-1), ctypes.byref(stats), stats.size):
                return round(stats.rss / 1048576, 2)
            return None
        for line in Path('/proc/self/status').read_text(encoding='ascii').splitlines():
            if line.startswith('VmRSS:'):
                return round(int(line.split()[1]) / 1024, 2)
    except (OSError, ValueError):
        pass
    return None


class ReplayMetrics(runtime_metrics.Collector):
    """Keep opt-in timing series past the live dashboard's 512-sample cutoff."""

    def __init__(self, directory, *, bounded=False):
        super().__init__(directory)
        # Repeated rounds measure process growth. Retaining every SQL timing in
        # the benchmark itself would introduce linear growth in those readings.
        self.timings = {key: deque(maxlen=runtime_metrics.MAX_SAMPLES) if bounded else array('d') for key in (
            'database:pool_wait', 'queue:dispatch_wait', 'lock:admission', 'lock:journal', 'task:history_save')}
        self.interval_samples = {}
        self.interval_reasons = {}
        self.protected_samples = 0
        self.cpu_samples = 0
        self.cpu_total = 0
        self.peak_cpu = self.peak_memory = None
        self.initial_rss = self.peak_rss = None
        self.totals = dict.fromkeys(COUNTERS, 0)

    def capacity_event(self, event, at=None, **fields):
        # Whole runs can outlast the first minute in the live dashboard.
        if event in self.totals:
            with self.lock:
                self.totals[event] += fields.get('count', 1)
        super().capacity_event(event, at=at, **fields)

    def record(self, name, milliseconds):
        if name in self.timings:
            with self.lock:
                self.timings[name].append(milliseconds)
        else:
            super().record(name, milliseconds)

    def begin(self):
        self.baseline = os.times()
        self.began = time.monotonic()
        self._sample_rss()

    def _sample_rss(self):
        rss = _rss_mib()
        if rss is not None:
            if self.initial_rss is None:
                self.initial_rss = rss
            self.peak_rss = max(self.peak_rss or 0, rss)

    def sample(self):
        # Same cadence and protection checks as execution_requests._dispatch_loop.
        dispatch_control.sample()
        state = dispatch_control.snapshot()
        interval = state.get('start_interval_ms')
        reason = state.get('interval_reason')
        if interval:
            self.interval_samples[interval] = self.interval_samples.get(interval, 0) + 1
        if reason:
            self.interval_reasons[reason] = self.interval_reasons.get(reason, 0) + 1
        self.protected_samples += int(bool(state.get('resource_reason')))
        if not state['sample_error']:
            self.cpu_samples += 1
            self.cpu_total += state['cpu_percent']
            self.peak_cpu = max(self.peak_cpu or 0, state['cpu_percent'])
            self.peak_memory = max(self.peak_memory or 0, state['memory_percent'])
        self._sample_rss()

    def finish(self):
        elapsed = time.monotonic() - self.began
        end = os.times()
        self._sample_rss()
        process = end.user + end.system - self.baseline.user - self.baseline.system
        children = (end.children_user + end.children_system
                    - self.baseline.children_user - self.baseline.children_system)
        return dict(samples=self.cpu_samples, host_cpu_peak_pct=self.peak_cpu,
                    interval_samples=self.interval_samples, interval_reasons=self.interval_reasons,
                    protected_samples=self.protected_samples,
                    host_cpu_mean_pct=round(self.cpu_total / self.cpu_samples, 2) if self.cpu_samples else None,
                    host_memory_peak_pct=self.peak_memory,
                    scheduler_rss_initial_mib=self.initial_rss,
                    scheduler_rss_peak_mib=self.peak_rss,
                    scheduler_core_pct=round(100 * process / elapsed, 2),
                    child_core_pct=round(100 * children / elapsed, 2) if os.name == 'posix' else None)

    def summary(self, key):
        return runtime_metrics.summarize(self.timings[key])
