# -*- coding=utf-8 -*-
# Shared process state; the Scheduler runs as a single instance.
import os
import uuid
import pathlib

# Keep legacy imports pointing at the scheduler's process-wide instances.
from app.bootstrap.running_state import IgnoredTask, RunningState, ignores, runnings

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


# 调度文件所在目录
TASK_DIR = BASE_DIR/("jobs")
