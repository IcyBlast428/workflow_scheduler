# -*- coding=utf-8 -*-
# Shared process state; the Scheduler runs as a single instance.
import os
import threading
import uuid
import pathlib
from collections import Counter

BASE_DIR = pathlib.Path(__file__).resolve().parents[1]  # 项目根路径

CONFIG_DIR = pathlib.Path(os.environ.get('WFS_TASK_CONFIG_DIR',str(BASE_DIR/"config")))

ROOT_LOG_DIR = os.environ.get('WFS_LOG_DIR', str(BASE_DIR.parent / 'logs'))

DATA_DIR = os.environ.get('WFS_DATA_DIR', str(BASE_DIR.parent / 'data'))


# 用于数据库id或唯一编码
def uuidhex() -> str:
    '''
    :return: ex:0def62f0cd7811ea9d66f40f241ab3c9
    '''
    return uuid.uuid1().hex


# 接口统一返回值 失败返回
def error_msg(mes=None):
    '''
    :param mes: 报错对象obj信息
    :return: 返回数据错误对象
    '''
    errObj = {
        "data": {},
        "status": "failure",
        "code": 100,
        "message": '{}'.format(mes) if mes else ''
    }
    return errObj


# 成功返回
def success_msg(data: [str, dict, list] = None):
    '''
    :param data: 前端数据
    :return: 返回对象
    '''
    successObj = {
        "data": data if data is not None else {},
        "status": "success",
        "code": 20000
    }
    return successObj


def println(msg):
    """用于任务脚本中打印含有非ascii码的语句时的乱码问题"""
    if not all(ord(c) < 128 for c in msg):  # 包含非ASCII码
        msg = msg.encode('utf-8').decode('latin-1')
    print(msg)


class RunningState:
    def __init__(self):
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
        from app.bootstrap.dispatch_control import effective_max
        from app.bootstrap.operational_policy import load, quota

        if pid in self._cleanup.values():
            return '上次进程清理未确认，暂停再次启动。'
        policy = load('dispatch')
        if len(self._reservations) >= effective_max(policy):
            return '全局执行名额已满，本次调度跳过。'
        if long_task and policy.get('max_long_active') and len(self._long) >= policy['max_long_active']:
            return '长任务并发名额已满。'
        if sum(pid in item for item in self._reservations) >= limit:
            return '此任务的并发名额已满，本次调度跳过。'
        if group_name:
            return self._group_reason(group_name, quota(group_name))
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


# 忽略的调度 如停止 已存在的报错调度
ignores = IgnoredTask()

# 记录正在执行中的程序执行完 销毁对象
runnings = RunningState()

# 调度文件所在目录
TASK_DIR = BASE_DIR/("jobs")
