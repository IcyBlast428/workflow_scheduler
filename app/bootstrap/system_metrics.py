import ctypes
from collections import deque
from app.bootstrap.timebase import business_now

import datetime
import heapq
import itertools
import os
import threading
import time
from pathlib import Path
from app.bootstrap.global_vars import DATA_DIR
from app.bootstrap.resource_history import ResourceHistory


CPU_SAMPLE_INTERVAL_SECONDS = 5
CPU_RETENTION_SECONDS = 6 * 60 * 60
TASK_EVENT_RETENTION_SECONDS = 6 * 60 * 60
TASK_EVENT_LIMIT = 1000  # Same completed-marker budget as the runtime snapshot and history query.


def _current_metrics(sample, warning):
    return {'current': sample.get('cpu'), 'current_memory': sample.get('memory'), 'warning': warning}


class _CpuMonitor:
    """后台采样 CPU 和内存，提供当前用量和历史记录。"""

    def __init__(self, interval=CPU_SAMPLE_INTERVAL_SECONDS, retention=CPU_RETENTION_SECONDS):
        self.interval = interval
        self.retention = retention
        self._samples = []
        self._lock = threading.Lock()
        self._started = False
        self._last_times = None
        self._warning = ''
        self._path = Path(DATA_DIR) / 'metrics.json'
        self._history = None
        self._sample_lock = threading.Lock()

    def _history_store(self):
        if self._history is None or self._history.legacy_path != self._path:
            self._history = ResourceHistory(self._path, self.retention)
        return self._history

    def start(self):
        with self._lock:
            if self._started:
                return
            self._samples, self._warning = self._history_store().load()
            self._started = True
        # daemon 线程随进程退出，不阻塞 Web/Scheduler 停止。
        thread = threading.Thread(target=self._run, name='wfs-cpu-monitor', daemon=True)
        thread.start()

    def current(self):
        self.start()
        with self._lock:
            latest = self._samples[-1] if self._samples else {}
            return _current_metrics(latest, self._warning)

    def snapshot(self, hours=6, after=''):
        # API 被访问时懒启动采样线程，避免仅导入模块就产生后台线程。
        self.start()
        since = business_now() - datetime.timedelta(hours=hours)
        with self._lock:
            samples = [
                dict(item)
                for item in self._samples
                if item['time_obj'] >= since and (not after or item['time'] > after)
            ]
            warning = self._warning
            latest = self._samples[-1] if self._samples else {}
        for item in samples:
            item.pop('time_obj', None)
        return {
            'samples': samples,
            **_current_metrics(latest, warning),
            'cursor': latest.get('time',''),
            'incremental': bool(after),
            'sample_interval_seconds': self.interval,
            'retention_hours': hours,
        }

    def _run(self):
        while True:
            try:
                self._append_sample()
            except Exception as exc:
                with self._lock:
                    self._warning = str(exc)
            time.sleep(self.interval)

    def _append_sample(self):
        # A sampling run and its append/compaction are one serialized operation.
        with self._sample_lock:
            self._capture_sample()

    def _capture_sample(self):
        current = _read_cpu_times()
        if not current:
            with self._lock:
                self._warning = 'CPU metrics are unavailable on this host'
            return

        percent = None
        with self._lock:
            if self._last_times:
                last_idle, last_total = self._last_times
                idle, total = current
                total_delta = total - last_total
                idle_delta = idle - last_idle
                if total_delta > 0:
                    # CPU 使用率通过两次系统累计时间差计算，第一轮采样只记录基线。
                    percent = max(0.0, min(100.0, (1.0 - (idle_delta / total_delta)) * 100.0))
            self._last_times = current

        if percent is None:
            return

        now = business_now()
        cutoff = now - datetime.timedelta(seconds=self.retention)
        sample = {
            'time': now.strftime('%Y-%m-%d %H:%M:%S'),
            'time_obj': now,
            'cpu': round(percent, 1),
            'memory': _read_memory_percent(),
        }
        with self._lock:
            self._samples.append(sample)
            self._samples = [item for item in self._samples if item['time_obj'] >= cutoff]
            self._warning = ''
            retained = self._samples
        self._history_store().append(sample, retained)


def _read_cpu_times():
    if os.name == 'nt':
        return _read_windows_cpu_times()
    return _read_proc_stat_cpu_times()


def _read_memory_percent():
    if os.name == 'nt':
        return _read_windows_memory_percent()
    return _read_proc_meminfo_percent()


def _read_proc_stat_cpu_times():
    try:
        with open('/proc/stat', 'r', encoding='utf-8') as handle:
            fields = handle.readline().split()
    except OSError:
        return None
    if not fields or fields[0] != 'cpu':
        return None
    values = [int(value) for value in fields[1:]]
    if len(values) < 4:
        return None
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    total = sum(values)
    return idle, total


def _read_proc_meminfo_percent():
    values = {}
    try:
        with open('/proc/meminfo', 'r', encoding='utf-8') as handle:
            for line in handle:
                key, raw_value = line.split(':', 1)
                values[key] = int(raw_value.strip().split()[0])
    except (OSError, ValueError, IndexError):
        return None

    total = values.get('MemTotal')
    available = values.get('MemAvailable')
    if not total or available is None:
        free = values.get('MemFree', 0) + values.get('Buffers', 0) + values.get('Cached', 0)
        available = free
    if not total:
        return None
    return round(max(0.0, min(100.0, (1.0 - (available / total)) * 100.0)), 1)


def _filetime_to_int(filetime):
    return (filetime.dwHighDateTime << 32) + filetime.dwLowDateTime


def _read_windows_cpu_times():
    class FILETIME(ctypes.Structure):
        _fields_ = [
            ('dwLowDateTime', ctypes.c_ulong),
            ('dwHighDateTime', ctypes.c_ulong),
        ]

    idle = FILETIME()
    kernel = FILETIME()
    user = FILETIME()
    try:
        ok = ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle),
            ctypes.byref(kernel),
            ctypes.byref(user),
        )
    except Exception:
        return None
    if not ok:
        return None
    idle_time = _filetime_to_int(idle)
    total_time = _filetime_to_int(kernel) + _filetime_to_int(user)
    return idle_time, total_time


def _read_windows_memory_percent():
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ('dwLength', ctypes.c_ulong),
            ('dwMemoryLoad', ctypes.c_ulong),
            ('ullTotalPhys', ctypes.c_ulonglong),
            ('ullAvailPhys', ctypes.c_ulonglong),
            ('ullTotalPageFile', ctypes.c_ulonglong),
            ('ullAvailPageFile', ctypes.c_ulonglong),
            ('ullTotalVirtual', ctypes.c_ulonglong),
            ('ullAvailVirtual', ctypes.c_ulonglong),
            ('ullAvailExtendedVirtual', ctypes.c_ulonglong),
        ]

    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    try:
        ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    except Exception:
        return None
    if not ok:
        return None
    return round(float(status.dwMemoryLoad), 1)


class _TaskStartEvents:
    """保存最近任务运行段，补足数据库历史写入前的实时视图。"""

    def __init__(self, retention=TASK_EVENT_RETENTION_SECONDS, limit=TASK_EVENT_LIMIT):
        self.retention = retention
        self.limit = limit
        self._active = deque(maxlen=TASK_EVENT_LIMIT)
        self._completed = []
        self._sequence = itertools.count()
        self._lock = threading.Lock()

    def _expire(self):
        cutoff = business_now() - datetime.timedelta(seconds=self.retention)
        while self._completed and self._completed[0][0] < cutoff:
            heapq.heappop(self._completed)

    def record(self, pid, task_name='', group_name='', folder_name='', start_time=None):
        start_time = start_time or business_now()
        event = {
            'id': pid,
            'name': task_name or pid,
            'group_name': group_name or '',
            'folder_name': folder_name or '',
            'start_time': start_time.strftime('%Y-%m-%d %H:%M:%S'),
            'end_time': '',
            'source': 'running',
        }
        with self._lock:
            # The scheduler limits concurrent processes. Completed markers must
            # never evict an active long-running task.
            self._active.append((start_time, next(self._sequence), event))

    def complete(self, pid, start_time, end_time=None):
        end_time = end_time or business_now()
        exact = isinstance(start_time, datetime.datetime)
        start_key = start_time if exact else str(start_time or '')[:19]
        with self._lock:
            for index in range(len(self._active) - 1, -1, -1):
                started, sequence, item = self._active[index]
                if item['id'] == pid and (started if exact else item['start_time']) == start_key:
                    del self._active[index]
                    item['end_time'] = end_time.strftime('%Y-%m-%d %H:%M:%S')
                    item['source'] = 'memory'
                    # Retain by start time even if workers finish out of order.
                    heapq.heappush(self._completed, (started, sequence, item))
                    if len(self._completed) > self.limit:
                        heapq.heappop(self._completed)
                    self._expire()
                    return

    def recent(self, since, include_active=False):
        with self._lock:
            self._expire()
            events = [(stamp, sequence, dict(item)) for stamp, sequence, item in self._active
                      if include_active or stamp >= since]
            events.extend((stamp, sequence, dict(item)) for stamp, sequence, item in self._completed
                          if stamp >= since)
        return [item for _, _, item in sorted(events)]


_cpu_monitor = _CpuMonitor()
_task_starts = _TaskStartEvents()


def cpu_monitor_current():
    return _cpu_monitor.current()


def cpu_monitor_snapshot(hours=6, after=''):
    from app.settings import WFS_ENABLE_SCHEDULER, WFS_SCHEDULER_CONTROL_URL
    if not WFS_ENABLE_SCHEDULER and WFS_SCHEDULER_CONTROL_URL:
        from app.bootstrap.snapshot_cache import cached
        path = Path(DATA_DIR) / 'metrics.json'
        def read():
            samples, warning = ResourceHistory(path, CPU_RETENTION_SECONDS).load()
            return [{key: value for key, value in item.items() if key != 'time_obj'} for item in samples], warning
        retained, warning = cached(('persisted-resource-samples', str(path)), 2, read, mutable=False)
        since = (business_now()-datetime.timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
        latest = retained[-1] if retained else {}
        warning = warning or ('' if retained else '等待调度器发布资源采样')
        return {'samples': [item for item in retained if item['time'] >= since and (not after or item['time'] > after)],
                **_current_metrics(latest, warning),
                'cursor': latest.get('time', ''), 'incremental': bool(after),
                'sample_interval_seconds': CPU_SAMPLE_INTERVAL_SECONDS, 'retention_hours': hours}
    return _cpu_monitor.snapshot(hours=hours, after=after)


def record_task_start(pid, task_name='', group_name='', folder_name='', start_time=None):
    _task_starts.record(
        pid=pid,
        task_name=task_name,
        group_name=group_name,
        folder_name=folder_name,
        start_time=start_time,
    )


def record_task_end(pid, start_time, end_time=None):
    _task_starts.complete(pid, start_time, end_time=end_time)


def recent_task_starts(since, include_active=False):
    return _task_starts.recent(since, include_active=include_active)
