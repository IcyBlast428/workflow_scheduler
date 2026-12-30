"""Bounded, log-text-free day snapshots for the task execution matrix."""
from collections import OrderedDict
import datetime as dt
import hashlib
import json
import threading
from app.bootstrap import matrix_history
from app.bootstrap.database import GaussDB
from app.bootstrap.running_state import ignores
from app.bootstrap import journal, operations
from app.bootstrap.task_loader import discover_task_specs
from app.bootstrap.timebase import business_now, business_time
from app.extensions import scheduler
from app.bootstrap.execution_state import state_status, is_failure
MAX_MARKS = 5000
MAX_ACTIVE = 1000

def timestamp(value):
    return value.isoformat(' ', timespec='seconds') if isinstance(value, dt.datetime) else str(value or '')

def _active_record(run_id, journal_payload, execution_payload):
    try:
        spooled = journal.read_spooled(operations._directory, run_id)
        if isinstance(spooled, dict):
            return spooled
    except (ValueError, OSError):
        pass
    for payload in (journal_payload, execution_payload):
        if payload:
            try:
                record = json.loads(payload)
            except (TypeError, ValueError):
                continue
            if isinstance(record, dict):
                return record
    return None

def snapshot(date=None):
    now = business_now()
    try:
        day = dt.date.fromisoformat(date) if date else now.date()
    except (TypeError, ValueError):
        raise ValueError('日期格式无效。')
    if day > now.date() or day < now.date() - dt.timedelta(days=89):
        raise ValueError('执行矩阵支持最近90天，请通过调度日志查询更早的归档。')
    start = dt.datetime.combine(day, dt.time())
    end = start + dt.timedelta(days=1)
    tasks = []
    for spec in sorted(discover_task_specs(), key=lambda item: (item.get('group_name', ''), item['pid'])):
        job = scheduler.get_job(spec['pid'])
        invalid = bool(spec.get('error') or spec.get('main_file_error'))
        paused = spec['pid'] in ignores
        next_time = getattr(job, 'next_run_time', None) if not paused and (not invalid) else None
        if next_time and next_time.tzinfo:
            next_time = business_time(next_time)
        tasks.append({'pid': spec['pid'], 'name': spec.get('task_name') or spec.get('folder_name') or spec['pid'], 'group': spec.get('group_name') or '未分组', 'invalid': invalid, 'configured': bool(spec.get('schedule_configured')), 'enabled': bool(job) and (not paused) and (not invalid), 'next_run_time': timestamp(next_time)})
    if len(tasks) > 1000:
        raise ValueError('当前任务超过1000个，请先按业务拆分任务目录。')
    records, active = ([], [])
    aggregated, bucket = (False, 0)
    warnings = []
    pids = {task['pid'] for task in tasks}
    if pids:
        ordered_pids = [task['pid'] for task in tasks]
        with GaussDB() as db:
            bucket, rows = matrix_history.read(db, ordered_pids, start, min(end, now), MAX_MARKS)
            if not bucket:
                for identifier, pid, state, began, ended in rows:
                    if not isinstance(began, dt.datetime):
                        began = dt.datetime.fromisoformat(str(began))
                    if not isinstance(ended, dt.datetime):
                        ended = dt.datetime.fromisoformat(str(ended))
                    query_time = ended.isoformat(' ')
                    display_time = timestamp(ended)
                    records.append({'key': str(identifier) + '@' + query_time, 'pid': pid,
                                    'run_id': str(identifier), 'status': state_status(state),
                                    'time': display_time, 'start_time': timestamp(began), 'end_time': display_time,
                                    'duration': max(0, (ended - began).total_seconds()),
                                    'query_start': query_time, 'query_end': query_time,
                                    'count': 1, 'failed': int(is_failure(state))})
            else:
                aggregated = True
                for pid, slot, count, success, failed, cancelled, last, interrupted, timed_out, skipped, missed in rows:
                    began = start + dt.timedelta(minutes=int(slot) * bucket)
                    ended = min(began + dt.timedelta(minutes=bucket), end)
                    status = 'failed' if failed > timed_out else 'timed_out' if timed_out else 'interrupted' if interrupted else 'missed' if missed else 'skipped' if skipped else 'cancelled' if cancelled else 'success' if success == count else 'unknown'
                    records.append({'key': f'{pid}@{slot}', 'pid': pid, 'run_id': '', 'status': status, 'time': timestamp(last), 'start_time': timestamp(began), 'end_time': timestamp(ended), 'query_start': began.isoformat(' '), 'query_end': (ended - dt.timedelta(microseconds=1)).isoformat(' '), 'count': int(count), 'success': int(success), 'failed': int(failed), 'cancelled': int(cancelled), 'interrupted': int(interrupted), 'timed_out': int(timed_out), 'skipped': int(skipped), 'missed': int(missed)})
            if day == now.date():
                rows = db.execute_query_sql("""
                    SELECT e.run_id,e.payload,j.payload
                    FROM (
                        SELECT run_id,payload,created_at FROM wfs_executions
                        WHERE status IN ('queued','running') AND created_at<?
                        ORDER BY created_at DESC,run_id DESC LIMIT ?
                    ) e LEFT JOIN wfs_state_journal_journal j ON j.run_id=e.run_id
                    ORDER BY e.created_at DESC,e.run_id DESC
                """, params=(end, MAX_ACTIVE + 1))
        if day == now.date():
            if len(rows) > MAX_ACTIVE:
                warnings.append('活动实例超过显示上限，部分实例未绘制。')
            for run_id, payload, journal_payload in rows[:MAX_ACTIVE]:
                item = _active_record(run_id, journal_payload, payload)
                if item is None:
                    warnings.append('一条活动实例记录无法读取，请查看系统日志。')
                    continue
                if item.get('pid') not in pids or item.get('status') not in {'running', 'queued'}:
                    continue
                active.append({'key': run_id, 'run_id': run_id, 'pid': item['pid'], 'status': item['status'], 'time': timestamp(now), 'start_time': item.get('start_time') or item.get('created_at') or timestamp(now), 'end_time': '', 'count': 1, 'failed': 0, 'inspectable': True})
    pending = []
    if day == now.date():
        for task in tasks:
            if task['next_run_time'] and start <= dt.datetime.fromisoformat(task['next_run_time']) < end:
                pending.append({'key': 'plan:' + task['pid'], 'pid': task['pid'], 'run_id': '', 'status': 'pending', 'time': task['next_run_time'], 'start_time': task['next_run_time'], 'end_time': '', 'count': 1, 'failed': 0})
    return {'date': day.isoformat(), 'server_time': timestamp(now), 'tasks': tasks, 'records': records, 'active': active, 'pending': pending, 'aggregated': aggregated, 'bucket_minutes': bucket, 'total_executions': sum((item['count'] for item in records)), 'warnings': warnings, 'max_marks': MAX_MARKS}
_revisions = OrderedDict()
_revision_lock = threading.RLock()

def _versioned_snapshot(day):
    result = snapshot(day)
    records = {item['key']: item for item in result['records']}
    version = hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()[:24]
    return result, records, day + ':' + version


def cached_snapshot(date=None, cursor=None, scope=''):
    from app.bootstrap.snapshot_cache import cached
    today = business_now().date().isoformat()
    day = date or today
    result, current, version = cached(('matrix', day, MAX_MARKS),
                                      5 if day == today else 60, lambda: _versioned_snapshot(day),
                                      mutable=False, copy_result=False, revision=(day == today, matrix_history.generation()))
    with _revision_lock:
        old = _revisions.get((scope, cursor))
        key = scope, version
        _revisions[key] = current
        _revisions.move_to_end(key)
        while len(_revisions) > 8:
            _revisions.popitem(last=False)
    if old is not None and cursor.startswith(day + ':'):
        if version == cursor:
            return {**result, 'cursor':version, 'records':[], 'removed':[], 'incremental':True}
        return {**result, 'cursor':version, 'records':[item for key,item in current.items() if old.get(key) != item],
                'removed':[key for key in old if key not in current], 'incremental':True}
    return {**result, 'cursor':version, 'incremental':False}
