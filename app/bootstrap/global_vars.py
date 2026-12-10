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
        self._lock = threading.Lock()
        self._cancelled = set()
        self._remote = set()

    def is_running(self, pid):
        with self._lock:
            return any(pid in reservation for reservation in self._reservations)

    def count(self, pid=None):
        with self._lock:
            return sum(pid is None or pid in item for item in self._reservations)

    def counts_by_task(self):
        with self._lock:
            return Counter(pid for reservation in self._reservations for pid in reservation)

    def _capacity_limit_reason(self, pid, limit, group_name):
        from app.bootstrap.dispatch_control import effective_max
        from app.bootstrap.operational_policy import load, quota

        if len(self._reservations) >= effective_max(load('dispatch')):
            return '全局执行名额已满，本次调度跳过。'
        if sum(pid in item for item in self._reservations) >= limit:
            return '此任务的并发名额已满，本次调度跳过。'
        if group_name:
            capacity = quota(group_name)
            if capacity and sum(group == group_name for group in self._groups.values()) >= capacity:
                return f'任务分组 {group_name} 的并发名额已满，本次计划跳过。'
        return ''

    def claim(self, pid, limit=1, group_name=''):
        with self._lock:
            if self._capacity_limit_reason(pid, limit, group_name):
                return None
            reservation = {pid: None}
            self._groups[id(reservation)] = group_name
            self._reservations.append(reservation)
            return reservation

    def capacity_reason(self, pid, limit=1, group_name=''):
        with self._lock:
            return self._capacity_limit_reason(pid, int(limit), group_name) or '执行名额申请失败，本次调度跳过。'

    def adopt(self, pid, group_name):
        """A Job submitted before takeover already occupies a slot even if limits fell."""
        with self._lock:
            reservation = {pid: None}
            self._reservations.append(reservation)
            self._groups[id(reservation)] = group_name
            self._remote.add(id(reservation))
            return reservation

    def remote(self, reservation):
        with self._lock:
            self._remote.add(id(reservation))

    def set_process(self, reservation, pid, process_id):
        with self._lock:
            if any(item is reservation for item in self._reservations):
                reservation[pid] = process_id

    def is_cancelled(self, reservation):
        with self._lock:
            return id(reservation) in self._cancelled

    def cancel(self, pid):
        with self._lock:
            selected = [item for item in self._reservations if pid in item]
            self._cancelled.update(id(item) for item in selected)
            return [item[pid] for item in selected if item[pid]]

    def cancel_all(self):
        with self._lock:
            local = [item for item in self._reservations if id(item) not in self._remote]
            self._cancelled.update(id(item) for item in local)
            return [value for item in local for value in item.values() if value]

    def remove(self, obj):
        with self._lock:
            self._reservations = [item for item in self._reservations if item is not obj]
            self._cancelled.discard(id(obj))
            self._remote.discard(id(obj))
            self._groups.pop(id(obj), None)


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
