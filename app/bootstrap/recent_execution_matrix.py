"""Latest completed results per task; indexed bounded reads, no log bodies."""
from collections import OrderedDict
import copy
import hashlib
import json
import threading
from app.bootstrap.database import GaussDB
from app.bootstrap.task_loader import discover_task_specs
from app.bootstrap.execution_state import state_status
from app.bootstrap.execution_matrix import timestamp
from app.bootstrap.timebase import business_now


def snapshot(limit=25):
    tasks = [{'pid':spec['pid'], 'name':spec.get('task_name') or spec.get('folder_name') or spec['pid'],
              'group':spec.get('group_name') or '未分组', 'records':[]}
             for spec in sorted(discover_task_specs(),key=lambda spec:(spec.get('group_name',''),spec['pid']))]
    if len(tasks)>1000:
        raise ValueError('最近执行结果支持最多 1000 个任务。')
    # Each branch uses (pid,end_time,id) and stops at the selected depth.
    with GaussDB() as db:
        for start in range(0,len(tasks),50):
            batch=tasks[start:start+50]
            rows=[]
            for table in ('wfs_run_history','wfs_run_history_archive'):
                query=' UNION ALL '.join(f'(SELECT id,pid,state,start_time,end_time FROM {table} WHERE pid=? ORDER BY end_time DESC,id DESC LIMIT ?)' for task in batch)
                params=tuple(value for task in batch for value in (task['pid'],limit))
                rows.extend(db.execute_query_sql(query,params=params))
            by_pid={task['pid']:{} for task in batch}
            for identifier,pid,state,began,ended in rows:
                key=str(identifier)+'@'+str(ended)
                by_pid[pid][key]={'key':key,'run_id':str(identifier),'pid':pid,'status':state_status(state),
                                 'time':timestamp(ended),'start_time':timestamp(began),'end_time':timestamp(ended),
                                 'query_start':str(ended),'query_end':str(ended),'count':1,'scope':'all'}
            for task in batch:
                task['records']=sorted(by_pid[task['pid']].values(),key=lambda item:(item['query_end'],item['run_id']),reverse=True)[:limit]
    return {'tasks':tasks,'server_time':timestamp(business_now()),'limit':limit}


def cached_snapshot(limit='25'):
    # AI evidence and the UI use the same indexed read; other consumers receive
    # an independent value so they cannot mutate the shared revision.
    return copy.deepcopy(_latest(limit)[0])


# Cursors hold only the previous ordering and one digest per task. Any worker
# without the client's baseline can safely answer with a full snapshot.
_revisions = OrderedDict()
_lock = threading.Lock()


def _revision(count):
    data = snapshot(count)
    hashes = {task['pid']: hashlib.sha256(json.dumps(task, ensure_ascii=False, separators=(',', ':'))
              .encode()).hexdigest() for task in data['tasks']}
    version = hashlib.sha256(json.dumps(list(hashes.items())).encode()).hexdigest()
    return data, hashes, f'{count}:{version}'


def _latest(limit):
    from app.bootstrap.snapshot_cache import cached
    if limit not in ('10', '25'):
        raise ValueError('最近执行次数可选 10 或 25。')
    count = int(limit)
    return cached(('recent-matrix-response', count), 5, lambda: _revision(count),
                  mutable=False, copy_result=False)


def response(limit='25', cursor=None, scope=''):
    data, hashes, version = _latest(limit)
    count = int(limit)
    # A delta can only describe tasks the caller previously received. The
    # endpoint has the same catalog as a full read and rechecks permissions.
    with _lock:
        previous = _revisions.get((scope, count, cursor))
        key = (scope, count, version)
        _revisions[key] = hashes
        _revisions.move_to_end(key)
        while len(_revisions) > 64:
            _revisions.popitem(last=False)
    if previous is None:
        return {**data, 'cursor':version, 'incremental':False}
    changed = [] if version == cursor else [task for task in data['tasks']
                if previous.get(task['pid']) != hashes[task['pid']]]
    delta = dict(limit=count, server_time=data['server_time'], cursor=version, incremental=True,
                 tasks=changed, removed=[pid for pid in previous if pid not in hashes])
    if previous is not hashes and tuple(previous) != tuple(hashes):
        delta['order'] = list(hashes)
    return delta
