"""In-process progress checks. Do not acquire scheduler, queue or database locks here."""
import math
import threading
import time

# Seconds since the last completed pass. Maintenance normally sleeps for 60s.
_LIMITS = {'trigger': ('计划触发', 30, 120), 'dispatch': ('队列派发', 15, 60),
           'maintenance': ('后台维护', 90, 120)}


def public_progress(progress):
    """Rebuild the public response from known fields, including on the Web proxy."""
    if not isinstance(progress, dict) or not isinstance(progress.get('workers'), dict):
        return None
    result, issues = {}, []
    status = 'ready'
    for name, (label, warn, _) in _LIMITS.items():
        worker = progress['workers'].get(name)
        if not isinstance(worker, dict):
            return None
        level, alive, age = worker.get('status'), worker.get('alive'), worker.get('age_seconds')
        if (level not in ('ready', 'degraded', 'unavailable') or type(alive) is not bool
                or type(age) not in (int, float) or not 0 <= age <= 1e12 or not math.isfinite(age)):
            return None
        if level == 'unavailable':
            status = level
            issues.append(label + ('线程未运行' if not alive else '长时间没有完成检查'))
        elif level == 'degraded':
            if status == 'ready':
                status = level
            issues.append(label + ('进度延迟' if age >= warn else '最近一次检查失败'))
        result[name] = dict(status=level, alive=alive, age_seconds=round(age, 1))
    return dict(status=status, message='，'.join(issues) or '调度器正常', workers=result)


class Monitor:
    def __init__(self):
        self._lock = threading.Lock()
        self._workers = {}

    def watch(self, name):
        with self._lock:
            self._workers[name] = (threading.current_thread(), time.monotonic(), False)

    def pulse(self, name, *, success=True):
        with self._lock:
            previous = self._workers.get(name)
            at = time.monotonic() if success or not previous else previous[1]
            self._workers[name] = (threading.current_thread(), at, not success)

    def snapshot(self):
        with self._lock:
            workers = self._workers.copy()
        now = time.monotonic()
        result = {}
        for name, (_, warn, fail) in _LIMITS.items():
            thread, at, failed = workers.get(name, (None, now, False))
            alive = thread is not None and thread.is_alive()
            age = max(0, now - at)
            if not alive or age >= fail:
                level = 'unavailable'
            elif failed or age >= warn:
                level = 'degraded'
            else:
                level = 'ready'
            result[name] = dict(status=level, alive=alive, age_seconds=age)
        return public_progress({'workers': result})


monitor = Monitor()
