"""Process-local ownership of running tasks, admission slots and scheduler handoffs."""
from collections import Counter
import threading


def _dispatch_limits():
    from app.bootstrap.operational_policy import effective_max, load
    policy = load('dispatch')
    return effective_max(policy), policy.get('max_long_active', 0)


def _group_quota(group):
    from app.bootstrap.operational_policy import quota
    return quota(group)


class RunningState:
    def __init__(self, *, dispatch_limits=_dispatch_limits, group_quota=_group_quota):
        self._dispatch_limits = dispatch_limits
        self._group_quota = group_quota
        self._reservations = []
        self._groups = {}
        self._long = set()
        self._lock = threading.Lock()
        self._cancelled = set()
        self._shutdown = set()
        self._cleanup = {}

    def block_cleanup(self, pid, run_id):
        with self._lock:
            self._cleanup[run_id] = pid

    def confirm_cleanup(self, run_id):
        with self._lock:
            self._cleanup.pop(run_id, None)

    def cleanup_tasks(self):
        with self._lock:
            return self._cleanup.copy()

    def is_running(self, pid):
        with self._lock:
            return any(pid in reservation for reservation in self._reservations)

    def count(self, pid=None):
        with self._lock:
            return sum(pid is None or pid in item for item in self._reservations)

    def counts_by_task(self):
        with self._lock:
            return Counter(pid for reservation in self._reservations for pid in reservation)

    def long_count(self):
        with self._lock:
            return len(self._long)

    def _group_reason(self, group, capacity):
        if capacity and sum(name == group for name in self._groups.values()) >= capacity:
            return f'任务分组 {group} 的并发名额已满，本次计划跳过。'
        return ''

    def group_wait_reason(self, group, capacity, pids, max_active):
        """A prediction must not block a claim that may itself be reading policy."""
        if not self._lock.acquire(blocking=False):
            return ''
        try:
            if (len(self._reservations) >= max_active
                    or any(pid in pids for pid in self._cleanup.values())
                    or any(pid in pids for item in self._reservations for pid in item)):
                return ''
            return self._group_reason(group, capacity)
        finally:
            self._lock.release()

    def _capacity_limit_reason(self, pid, limit, group_name, long_task):
        if pid in self._cleanup.values():
            return '上次进程清理未确认，暂停再次启动。'
        # Read current policy and reserve under the same lock. The preview is advisory.
        max_active, max_long_active = self._dispatch_limits()
        if len(self._reservations) >= max_active:
            return '全局执行名额已满，本次调度跳过。'
        if long_task and max_long_active and len(self._long) >= max_long_active:
            return '长任务并发名额已满。'
        if sum(pid in item for item in self._reservations) >= limit:
            return '此任务的并发名额已满，本次调度跳过。'
        if group_name:
            return self._group_reason(group_name, self._group_quota(group_name))
        return ''

    def claim(self, pid, limit=1, group_name='', *, long_task=False):
        with self._lock:
            if self._capacity_limit_reason(pid, limit, group_name, long_task):
                return None
            reservation = {pid: None}
            self._groups[id(reservation)] = group_name
            if long_task:
                self._long.add(id(reservation))
            self._reservations.append(reservation)
            return reservation

    def capacity_reason(self, pid, limit=1, group_name='', *, long_task=False):
        with self._lock:
            return self._capacity_limit_reason(pid, int(limit), group_name, long_task) or '执行名额申请失败，本次调度跳过。'

    def set_process(self, reservation, pid, process_id):
        with self._lock:
            if any(item is reservation for item in self._reservations):
                reservation[pid] = process_id

    def is_cancelled(self, reservation):
        with self._lock:
            return id(reservation) in self._cancelled

    def shutting_down(self, reservation):
        with self._lock:
            return id(reservation) in self._shutdown

    def cancel(self, pid):
        with self._lock:
            selected = [item for item in self._reservations if pid in item]
            self._cancelled.update(id(item) for item in selected)
            return [item[pid] for item in selected if item[pid]]

    def cancel_all(self):
        with self._lock:
            self._shutdown.update(id(item) for item in self._reservations if id(item) not in self._cancelled)
            self._cancelled.update(id(item) for item in self._reservations)
            return [value for item in self._reservations for value in item.values() if value]

    def remove(self, obj):
        with self._lock:
            self._reservations = [item for item in self._reservations if item is not obj]
            self._cancelled.discard(id(obj))
            self._shutdown.discard(id(obj))
            self._groups.pop(id(obj), None)
            self._long.discard(id(obj))


class IgnoredTask:
    def __init__(self):
        self._task_pids = set()
        self._lock = threading.Lock()

    def add(self, obj):
        with self._lock:
            self._task_pids.add(obj)

    def remove(self, obj):
        with self._lock:
            self._task_pids.discard(obj)

    def __contains__(self, pid):
        with self._lock:
            return pid in self._task_pids


class ManualSubmissions:
    """Exactly one of the executor, missed-job listener or rejection path can take a slot."""

    def __init__(self):
        self._pending = {}
        self._lock = threading.Lock()

    def hold(self, job_id, reservation, queued):
        with self._lock:
            self._pending[job_id] = (reservation, queued)

    def take(self, job_id):
        with self._lock:
            return self._pending.pop(job_id, None)

    def __contains__(self, job_id):
        with self._lock:
            return job_id in self._pending


ignores = IgnoredTask()
runnings = RunningState()
manual_submissions = ManualSubmissions()
