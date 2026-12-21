from app.bootstrap.timebase import business_now
import datetime
import hashlib
import json
import logging
import time
import threading
from collections import deque
from urllib.parse import urljoin
import requests
from flask import request, g
from flask_restful import Resource
from app.bootstrap.core import aps_start, call_task_once, kill_process
from app.bootstrap.database import GaussDB
from app.bootstrap.dashboard_insights import DashboardInsights
from app.bootstrap.global_vars import TASK_DIR, error_msg, ignores, runnings, success_msg
from app.bootstrap.schedule_config import load_schedule, preview_schedule, resolve_task_spec, save_schedule, set_schedule_enabled
from app.bootstrap.system_metrics import cpu_monitor_current, cpu_monitor_snapshot, recent_task_starts
from app.bootstrap.task_loader import discover_task_specs
from app.extensions import scheduler
from app.bootstrap.execution_state import FAILURE_SQL, is_failure
from app.bootstrap.run_summary import failure_rank
from app.bootstrap.snapshot_cache import cached
from app.settings import WFS_ENABLE_SCHEDULER, WFS_SCHEDULER_CONTROL_URL
MAX_PAGE_SIZE = 100
LOG_PREVIEW_SQL = "CASE WHEN length(tasklog)>65536 THEN '[仅显示日志末尾。]' || chr(10) || right(tasklog,65536) ELSE tasklog END"
RECENT_HOURS = 24
CPU_TIMELINE_HOURS = 6

def _get_page_args():
    current_page = request.args.get('currentPage', 1, type=int)
    pagesize = request.args.get('pagesize', 10, type=int)
    return (max(1, current_page), min(MAX_PAGE_SIZE, max(1, pagesize)))

def _approx_total(current_page, pagesize, row_count, has_more):
    offset = (current_page - 1) * pagesize
    return offset + row_count + (1 if has_more else 0)

def _task_id_options():
    specs = discover_task_specs(TASK_DIR)
    ids = {spec.get('pid') or spec.get('folder_name') for spec in specs if spec.get('pid') or spec.get('folder_name')}
    names = {spec['pid']: spec.get('task_name') or spec.get('folder_name') or spec['pid'] for spec in specs}
    return [{'id': pid, 'name': names.get(pid, pid)} for pid in sorted(ids)]

def _build_task_log_filters(pid=None, taskstate=None, datetimeval=None, taskname=None):
    clauses = []
    params = []
    if pid:
        clauses.append('pid = ?')
        params.append(pid)
    if taskname:
        clauses.append("LOWER(taskname) LIKE ? ESCAPE '!'")
        escaped = taskname.lower().replace('!', '!!').replace('%', '!%').replace('_', '!_')
        params.append('%' + escaped + '%')
    if taskstate in ('成功', '鎴愬姛'):
        clauses.append('state = 0')
    elif taskstate in ('失败', '澶辫触'):
        clauses.append(FAILURE_SQL)
    elif taskstate in ('已停止', '重启中断', '超时/终止', '并发跳过', '已跳过', '错过调度'):
        clauses.append('state = ?')
        params.append({'已停止': -15, '重启中断': -1, '超时/终止': -9, '并发跳过': -10001, '已跳过': -10001, '错过调度': -10002}[taskstate])
    if datetimeval and len(datetimeval) >= 2:
        clauses.append('end_time >= ?')
        clauses.append('end_time <= ?')
        params.extend([datetimeval[0], datetimeval[1]])
    return (clauses, params)

# These are the listener's event markers. Keep unfamiliar/legacy messages as
# "other" and use the same classification for filtering and display.
_SYSTEM_EVENT_KIND = """CASE
    WHEN system_info = 'APScheduler EVENT_JOB_MISSED' THEN 'missed'
    WHEN system_info = 'APScheduler EVENT_JOB_ERROR' THEN 'error'
    WHEN system_info LIKE 'Execution of job:%maximum number of running instances%' THEN 'concurrency'
    ELSE 'other' END"""

def _build_system_log_filters(systemids=None, datetimeval=None, *, include_manual=False, kind=''):
    clauses = []
    params = []
    if systemids and include_manual:
        # Manual jobs have a per-request UUID. Do not match similarly named tasks
        # or let a literal underscore in the task ID become a wildcard.
        clauses.append("(pid = ? OR (LEFT(pid, -32) = ? AND RIGHT(pid, 32) ~ '^[0-9a-f]{32}$'))")
        params.extend([systemids, 'manual_' + systemids + '_'])
    elif systemids:
        clauses.append('pid = ?')
        params.append(systemids)
    if kind:
        if kind not in ('missed', 'error', 'concurrency', 'other'):
            raise ValueError('未知的平台事件类型。')
        clauses.append(_SYSTEM_EVENT_KIND + ' = ?')
        params.append(kind)
    if datetimeval and len(datetimeval) >= 2:
        clauses.append('datetime_info >= ?')
        clauses.append('datetime_info <= ?')
        params.extend([datetimeval[0], datetimeval[1]])
    return (clauses, params)

def _scheduler_control_enabled():
    return not WFS_ENABLE_SCHEDULER and bool(WFS_SCHEDULER_CONTROL_URL)

def _shared_runtime():
    if _scheduler_control_enabled():
        from app.bootstrap.runtime_snapshot import read_snapshot
        return read_snapshot()
    return None

def _local_runtime_index():
    return {job.id: job for job in scheduler.get_jobs()}, runnings.counts_by_task()

def _view_specs(shared):
    if shared and shared.get('catalog_revision'):
        return discover_task_specs(TASK_DIR, revision=shared['catalog_revision'])
    return discover_task_specs(TASK_DIR)

def _task_invalid(spec, snapshot):
    # The scheduler and Web task catalogs may have refreshed at different times.
    return bool(spec.get('error') or spec.get('main_file_error') or snapshot.get('state') == 'invalid')

def _last_run_failed(job_stats, pid):
    return is_failure((job_stats.get(pid) or {}).get('last_status'))

def _task_runtime(spec, shared=None, *, local=None):
    pid = spec.get('pid') or spec.get('folder_name')
    if shared is not None:
        value = shared.get(pid, {})
        # Older snapshots may only carry the pending flag.
        active = bool(value.get('running_instances', value.get('pending')))
        result = {**value, 'state': value.get('state', 'false'), 'pending': active,
                  'running_instances': value.get('running_instances', 0), 'next_run_time': value.get('next_run_time', '')}
    else:
        if local is None:
            job, instances = scheduler.get_job(pid), runnings.count(pid)
        else:
            jobs, counts = local
            job, instances = jobs.get(pid), counts.get(pid, 0)
        next_time = getattr(job, 'next_run_time', None)
        result = {'state': 'pause' if pid in ignores else 'true' if job else 'false', 'pending': bool(instances), 'running_instances': instances, 'next_run_time': next_time.strftime('%Y-%m-%d %H:%M:%S') if next_time else ''}
    if _task_invalid(spec, result):
        result['state'] = 'invalid'
    return result

def _internal_auth_headers():
    headers = {}
    if request.headers.get('Cookie'):
        headers['Cookie'] = request.headers['Cookie']
    if request.headers.get('X-CSRF-Token'):
        headers['X-CSRF-Token'] = request.headers['X-CSRF-Token']
    return headers

def _proxy_scheduler_resource(resource_path):
    g.audit_forwarded = True
    url = urljoin(WFS_SCHEDULER_CONTROL_URL.rstrip('/') + '/', resource_path.lstrip('/'))
    headers = _internal_auth_headers()
    try:
        response = requests.request(method=request.method, url=url, headers=headers, params=request.args, json=request.get_json(silent=True), timeout=30)
    except requests.RequestException as exc:
        return error_msg('scheduler control unavailable: {}'.format(exc))
    try:
        payload = response.json()
    except ValueError:
        return error_msg('scheduler control returned non-json response')
    return (payload, response.status_code)

_failure_totals_cache = {}
_failure_totals_expiry = 0
_failure_totals_lock = threading.Lock()

def _failure_totals():
    global _failure_totals_cache, _failure_totals_expiry
    with _failure_totals_lock:
        if time.monotonic() >= _failure_totals_expiry:
            from app.bootstrap.failure_totals import load_totals
            rows = load_totals()
            _failure_totals_cache = {row[0]: int(row[1]) for row in rows}
            _failure_totals_expiry = time.monotonic() + 60
        return dict(_failure_totals_cache)

def _load_job_stats(last_status_only=False, pids=None, *, report_unavailable=False):
    if pids is not None and not pids:
        return {}
    try:
        with GaussDB() as db:
            columns = 'pid,last_status' if last_status_only else 'pid,group_name,folder_name,last_status,failed_times,last_sms_alarm'
            if last_status_only and report_unavailable:
                columns += ',failed_times'
            query = f'SELECT {columns} FROM wfs_job_stats'
            if pids is not None:
                query += ' WHERE pid IN (' + ','.join('?' for _ in pids) + ')'
            rows = db.execute_query_sql(query, return_json=True, params=pids)
    except Exception:
        if report_unavailable:
            logging.getLogger(__name__).warning('Dashboard job status unavailable', exc_info=True)
            return None
        return {}
    if not last_status_only and rows:
        try:
            totals = _failure_totals()
            for row in rows:
                row['total_failures'] = totals.get(row['pid'], 0)
        except Exception:
            logging.getLogger(__name__).warning('Cumulative task failure counts could not be loaded', exc_info=True)
    return {row['pid']: row for row in rows}

def _load_recent_run_stats():
    return cached('recent-statistics', 10, _recent_run_stats, mutable=False)

def _recent_run_stats():
    since = business_now().replace(minute=0, second=0, microsecond=0) - datetime.timedelta(hours=RECENT_HOURS - 1)
    try:
        with GaussDB() as db:
            rank = failure_rank(db, since)
            latest = db.execute_query_sql('SELECT id AS run_id,pid,taskname,state,start_time,end_time,group_name,folder_name FROM wfs_run_history ORDER BY end_time DESC,id DESC LIMIT 8', return_json=True)
        names = {spec['pid']: spec.get('task_name') or spec['folder_name'] for spec in discover_task_specs()} if rank else {}
        return {'failure_rank': [{'id': pid, 'name': names.get(pid, pid), 'count': int(count)} for pid, count in rank], 'recent_runs': [dict(row, id=row['pid'], name=row['taskname'] or row['pid'], start_time=str(row['start_time']), end_time=str(row['end_time'])) for row in latest]}
    except Exception:
        logging.getLogger(__name__).warning('Recent dashboard execution statistics could not be loaded', exc_info=True)
        return {'failure_rank': [], 'recent_runs': []}

def _format_datetime_value(value):
    if isinstance(value, datetime.datetime):
        return value.isoformat(' ', timespec='seconds')[:19]
    if hasattr(value, 'strftime'):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    text = str(value or '').strip()
    if not text:
        return ''
    return text.replace('T', ' ')[:19]

def _parse_datetime_value(value):
    text = _format_datetime_value(value)
    if not text:
        return None
    try:
        # Restrict the fast path to local YYYY-MM-DD HH:MM:SS. ISO parsing
        # also accepts shorter times with an offset, which cannot be compared here.
        if len(text) == 19 and text[7] == '-' and text[10] == ' ' and text[13] == text[16] == ':':
            return datetime.datetime.fromisoformat(text)
        return datetime.datetime.strptime(text, '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return None

def _same_task_marker(left, right):
    if (left.get('id') or '') != (right.get('id') or ''):
        return False
    left_start = _parse_datetime_value(left.get('start_time'))
    right_start = _parse_datetime_value(right.get('start_time'))
    if not left_start or not right_start:
        return False
    if abs((left_start - right_start).total_seconds()) > 2:
        return False
    left_end = _parse_datetime_value(left.get('end_time')) or left_start
    right_end = _parse_datetime_value(right.get('end_time')) or right_start
    overlap = min(left_end, right_end) >= max(left_start, right_start) - datetime.timedelta(seconds=1)
    similar_end = abs((left_end - right_end).total_seconds()) <= 5
    return overlap or similar_end

def _merge_task_marker(left, right):
    left_start = _parse_datetime_value(left.get('start_time'))
    right_start = _parse_datetime_value(right.get('start_time'))
    left_end = _parse_datetime_value(left.get('end_time'))
    right_end = _parse_datetime_value(right.get('end_time'))
    preferred = right if right.get('source') == 'history' else left
    start_time = min([item for item in (left_start, right_start) if item])
    merged = dict(left)
    merged.update(preferred)
    merged['start_time'] = _format_datetime_value(start_time)
    if left_end or right_end:
        merged['end_time'] = _format_datetime_value(max([item for item in (left_end, right_end) if item]))
        merged['source'] = preferred.get('source') or 'history'
    else:
        merged['end_time'] = ''
        merged['source'] = 'running'
    if left.get('state') not in (None, '') and right.get('state') in (None, ''):
        merged['state'] = left.get('state')
    return merged

def _dedupe_task_markers(items):
    merged = []
    candidates = deque()
    current_pid = None
    for item in sorted(items, key=lambda value: (value.get('id') or '', _parse_datetime_value(value.get('start_time')) or datetime.datetime.min, 0 if value.get('source') == 'history' else 1)):
        start_time = _format_datetime_value(item.get('start_time'))
        if not start_time or not item.get('id'):
            continue
        normalized = dict(item)
        normalized['start_time'] = start_time
        normalized['end_time'] = _format_datetime_value(item.get('end_time'))
        if normalized['id'] != current_pid:
            candidates.clear()
            current_pid = normalized['id']
        parsed_start = _parse_datetime_value(start_time)
        # Sorted starts only match the same task within two seconds. Once outside
        # that window, an earlier marker cannot match this or any later item.
        if parsed_start is not None:
            while candidates and (parsed_start - candidates[0][1]).total_seconds() > 2:
                candidates.popleft()
        for index, _ in candidates:
            existing = merged[index]
            if _same_task_marker(existing, normalized):
                merged[index] = _merge_task_marker(existing, normalized)
                break
        else:
            if parsed_start is not None:
                candidates.append((len(merged), parsed_start))
            merged.append(normalized)
    return merged

def _history_task_start_markers(hours):
    since = business_now() - datetime.timedelta(hours=hours)
    markers = []
    try:
        with GaussDB() as db:
            try:
                rows = db.execute_query_sql('\n                    SELECT pid, taskname, state, start_time, end_time, group_name, folder_name\n                    FROM wfs_run_history\n                    WHERE start_time >= ?\n                    ORDER BY start_time DESC\n                    LIMIT 1000\n                    ', return_json=True, params=(since,))
            except Exception as err:
                if 'group_name' not in str(err).lower() and 'folder_name' not in str(err).lower():
                    raise
                rows = db.execute_query_sql("\n                    SELECT pid, taskname, state, start_time, end_time, '' AS group_name, '' AS folder_name\n                    FROM wfs_run_history\n                    WHERE start_time >= ?\n                    ORDER BY start_time DESC\n                    LIMIT 1000\n                    ", return_json=True, params=(since,))
        for row in rows:
            markers.append({'id': row.get('pid'), 'name': row.get('taskname') or row.get('pid'), 'state': row.get('state'), 'group_name': row.get('group_name') or '', 'folder_name': row.get('folder_name') or '', 'start_time': _format_datetime_value(row.get('start_time')), 'end_time': _format_datetime_value(row.get('end_time')), 'source': 'history'})
    except Exception:
        markers = []
    return markers


def _load_task_start_markers(hours=CPU_TIMELINE_HOURS, live_markers=None):
    # History contains only scalar fields. Deduplication copies each row before
    # normalizing it, so readers can share the unmodified cached list.
    markers = cached(('overview-start-markers', hours), 5, lambda: _history_task_start_markers(hours),
                     copy_result=False)
    since = business_now() - datetime.timedelta(hours=hours)
    live = recent_task_starts(since) if live_markers is None else live_markers
    return sorted(_dedupe_task_markers(markers + live), key=lambda item: _parse_datetime_value(item.get('start_time')) or datetime.datetime.min)

def _log_content(value):
    if value in (None, ''):
        return ' '
    return str(value)

def _latest_log_marker():
    try:
        with GaussDB() as db:
            rows = db.execute_query_sql('''
                SELECT end_time, MAX(id), COUNT(*) FROM wfs_run_history
                WHERE end_time = (SELECT MAX(end_time) FROM wfs_run_history)
                GROUP BY end_time
                ''')
        if not rows:
            return {'latest_end_time': '', 'count': 0}
        end_time, run_id, count = rows[0]
        return {'latest_end_time': str(end_time or ''), 'latest_id': run_id, 'count': int(count)}
    except Exception as exc:
        return {'latest_end_time': '', 'count': 0, 'error': str(exc)}

def _task_revision(rows):
    # Stable across Web workers and scheduler restarts. Only the digest is public.
    encoded = json.dumps(rows, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.blake2s(encoded.encode('utf-8'), digest_size=16).hexdigest()

def _event_snapshot(specs=None):
    if specs is None:
        specs = discover_task_specs(TASK_DIR)
    local = _local_runtime_index()
    tasks, catalog = [], []
    for spec in sorted(specs, key=lambda item: item.get('pid') or item.get('folder_name') or ''):
        pid = spec.get('pid') or spec.get('folder_name')
        runtime = _task_runtime(spec, local=local)
        if runtime['state'] != 'true':
            runtime['next_run_time'] = ''
        task = dict(runtime, id=pid, max_instances=spec.get('max_instances') or 1,
                    schedule_configured=spec.get('schedule_configured'), schedule_enabled=spec.get('schedule_enabled'))
        tasks.append(task)
        # Invalidate the Web catalog after a rename or deployment, not every time a job starts.
        catalog.append((pid, spec.get('task_release'), (spec.get('config_record') or {}).get('version'),
                        spec.get('task_name'), spec.get('group_name'), spec.get('folder_name'),
                        spec.get('main_file'), spec.get('error') or spec.get('main_file_error'),
                        task['max_instances'], task['schedule_configured'], task['schedule_enabled']))
    catalog_revision = _task_revision(catalog)
    return {'server_time': business_now().strftime('%Y-%m-%d %H:%M:%S'), 'tasks': tasks,
            'catalog_revision': catalog_revision, 'task_revision': _task_revision((catalog_revision, tasks)),
            'logs': _latest_log_marker(),
            'scheduler': {'enabled': WFS_ENABLE_SCHEDULER, 'job_count': len(local[0]) if WFS_ENABLE_SCHEDULER else 0}}

def _event_payload(snapshot, scope):
    if scope == 'logs':
        return {'logs': snapshot['logs']}
    if scope == 'tasks':
        # The previous scheduler version publishes tasks without a revision.
        revision = snapshot.get('task_revision') or _task_revision(snapshot['tasks'])
        return {'task_revision': revision, 'logs': snapshot['logs']}
    return {key: snapshot[key] for key in ('server_time', 'tasks', 'logs', 'scheduler')}

class Events(Resource):

    def get(self):
        scope = request.args.get('scope')
        if _scheduler_control_enabled():
            shared = _shared_runtime()
            if shared is not None:
                try:
                    return success_msg(_event_payload(shared, scope))
                except (KeyError, TypeError):
                    # A partial snapshot must not hide a working control service.
                    pass
            return _proxy_scheduler_resource('/api/taskinfo/events')
        try:
            if scope == 'logs':
                return success_msg({'logs': _latest_log_marker()})
            return success_msg(_event_payload(_event_snapshot(), scope))
        except Exception as exc:
            return (error_msg(str(exc)), 503)

class Dashboard(Resource):

    def get(self):
        if 'trend_days' in request.args:
            from app.bootstrap.dashboard_trend import daily_trend
            days = request.args.get('trend_days')
            if days not in ('7', '30'):
                return error_msg('仅支持近 7 天或 30 天。'), 400
            try:
                return success_msg({'days': int(days), 'trend': daily_trend(business_now(), int(days))})
            except Exception:
                logging.getLogger(__name__).warning('Daily execution trend unavailable', exc_info=True)
                return error_msg('暂时无法读取每日执行趋势。'), 503
        shared = _shared_runtime()
        if _scheduler_control_enabled() and shared is None:
            return _proxy_scheduler_resource('/api/taskinfo/dashboard')
        specs = _view_specs(shared)
        runtime = {item['id']: item for item in shared['tasks']} if shared is not None else None
        local = _local_runtime_index() if runtime is None else None
        compact = request.args.get('compact') == 'true'
        insights = DashboardInsights(business_now()) if compact and request.args.get('insights') == 'true' else None
        job_stats = _load_job_stats(last_status_only=True, report_unavailable=insights is not None)
        counters = {'total': len(specs), 'running': 0, 'pending': 0, 'paused': 0, 'stopped': 0, 'invalid': 0, 'failed_jobs': 0}
        active_instances = 0
        for spec in specs:
            pid = spec.get('pid') or spec.get('folder_name')
            task_state = _task_runtime(spec, runtime, local=local)
            if task_state['state'] == 'invalid':
                counters['invalid'] += 1
            elif task_state['state'] == 'pause':
                counters['paused'] += 1
            elif task_state['state'] == 'true':
                counters['running'] += 1
            else:
                counters['stopped'] += 1
            # Each card counts tasks. An invalid schedule can still have live
            # instances and a failed previous result, just like the list filters.
            if task_state['pending']:
                counters['pending'] += 1
                instances = task_state.get('running_instances')
                if active_instances is not None:
                    active_instances = active_instances + instances if isinstance(instances, int) and instances > 0 else None
            failed = job_stats is not None and _last_run_failed(job_stats, pid)
            if failed:
                counters['failed_jobs'] += 1
            if insights:
                insights.add(pid, spec, task_state, job_stats[pid]['last_status'] if failed else None)
        if compact:
            if request.args.get('resource_history') == 'true':
                from app.bootstrap.resource_peaks import TIMELINE_HOURS, chart_timeline
                current = chart_timeline(cpu_monitor_snapshot(hours=TIMELINE_HOURS))
                latest = shared.get('resource_usage') if shared is not None else None
                if latest is not None:
                    current.update(current=latest['current'], current_memory=latest['current_memory'])
                    current['warning'] = current['warning'] or latest['warning']
            elif shared is None:
                current = cpu_monitor_current()
            else:
                current = shared.get('resource_usage')
                if current is None:
                    # Older schedulers publish runtime state without the current sample.
                    metrics = cpu_monitor_snapshot(hours=0)
                    current = {key: metrics[key] for key in ('current', 'current_memory', 'warning')}
            data = {'summary': counters, 'cpu_timeline': current}
            if insights:
                if job_stats is None:
                    counters['failed_jobs'] = None
                data['insights'] = insights.payload(job_stats is not None)
                if request.args.get('overview') == 'true':
                    from app.bootstrap.dashboard_insights import dispatch_counts
                    data['insights']['activity'] = dict(active=active_instances, **(dispatch_counts() or {}))
                    for failure in data['insights']['failures'] or []:
                        failure['failed_times'] = job_stats[failure['pid']].get('failed_times')
            return success_msg(data)
        recent = _load_recent_run_stats()
        cpu_metrics = cpu_monitor_snapshot(hours=CPU_TIMELINE_HOURS, after=request.args.get('after', '')[:19])
        data = {'summary': counters, 'failure_rank': recent['failure_rank'], 'recent_runs': recent['recent_runs'], 'cpu_timeline': {'samples': cpu_metrics['samples'], 'cursor': cpu_metrics['cursor'], 'incremental': cpu_metrics['incremental'], 'markers': _load_task_start_markers(CPU_TIMELINE_HOURS, shared['task_starts'] if shared is not None else None), 'current': cpu_metrics['current'], 'current_memory': cpu_metrics['current_memory'], 'sample_interval_seconds': cpu_metrics['sample_interval_seconds'], 'retention_hours': cpu_metrics['retention_hours'], 'warning': cpu_metrics['warning']}}
        return success_msg(data)

class ResourcePeak(Resource):

    def get(self):
        from app.bootstrap.resource_peaks import executions_at, sample_window
        try:
            since, at = sample_window(request.args.get('at'), request.args.get('from'))
        except ValueError as exc:
            return error_msg(str(exc)), 400
        try:
            return success_msg(executions_at(at, since))
        except Exception:
            logging.getLogger(__name__).warning('Resource peak execution lookup failed', exc_info=True)
            return error_msg('峰值时的执行记录暂时无法读取。'), 503

class State(Resource):

    def get(self):
        shared = _shared_runtime()
        if _scheduler_control_enabled() and shared is None:
            return _proxy_scheduler_resource('/api/taskinfo/state')
        runtime = {item['id']: item for item in shared['tasks']} if shared is not None else None
        current_page, pagesize = _get_page_args()
        taskgroup = request.args.get('taskgroup')
        taskname = request.args.get('taskname')
        taskid = request.args.get('taskid')
        owner = request.args.get('owner', '').lower()
        tag = request.args.get('tag', '').strip().casefold()
        from app.bootstrap.task_schema import tags_all
        task_tags = tags_all() if tag else {}
        selected_ids = set(request.args.getlist('ids[]'))
        status_filter = request.args.get('status')
        filter_runtime = status_filter in ('active', 'enabled', 'paused')
        local = _local_runtime_index() if filter_runtime and runtime is None else None
        start = (current_page - 1) * pagesize
        matched = 0
        page = []
        last_status = _load_job_stats(last_status_only=True) if status_filter == 'failed' else {}
        if status_filter == 'streak':
            # Use the same counter as the task list, before paginating the catalog.
            with GaussDB() as db:
                streaks = {row[0] for row in db.execute_query_sql(
                    'SELECT pid FROM wfs_job_stats WHERE failed_times >= 2')}
        for spec in _view_specs(shared):
            if taskgroup and taskgroup != spec.get('group_name'):
                continue
            display_name = spec.get('task_name') or spec.get('folder_name')
            display_pid = spec.get('pid') or spec.get('folder_name')
            if taskname and taskname not in display_name:
                continue
            if taskid and taskid not in display_pid:
                continue
            if selected_ids and display_pid not in selected_ids:
                continue
            if owner and owner not in str((spec.get('schedule_form') or {}).get('owner', '')).lower():
                continue
            labels = task_tags.get(display_pid, {}).get('tags', [])
            if tag and (not any((tag in label.casefold() for label in labels))):
                continue
            if status_filter == 'failed' and not _last_run_failed(last_status, display_pid):
                continue
            if status_filter == 'streak' and display_pid not in streaks:
                continue
            config_error = spec.get('error') or spec.get('main_file_error')
            if status_filter == 'invalid':
                snapshot = runtime.get(display_pid, {}) if runtime is not None else {}
                if not _task_invalid(spec, snapshot):
                    continue
            task_runtime = _task_runtime(spec, runtime, local=local) if filter_runtime else None
            if status_filter == 'active' and not task_runtime['pending']:
                continue
            if status_filter == 'enabled' and task_runtime['state'] != 'true':
                continue
            if status_filter == 'paused' and task_runtime['state'] != 'pause':
                continue
            if start <= matched < start + pagesize:
                page.append((spec, display_name, display_pid, task_runtime, config_error))
            matched += 1
        pids = tuple(item[2] for item in page)
        if not pids:
            return success_msg({'items': [], 'total': matched})
        if not tag:
            task_tags = tags_all(pids)
        job_stats = _load_job_stats(pids=pids)
        placeholders = ','.join('?' for _ in pids)
        with GaussDB() as db:
            rows = db.execute_query_sql(
                f'SELECT pid,version,status,message FROM wfs_config_application WHERE pid IN ({placeholders})',
                params=pids, return_json=True)
        applications = {row['pid']: row for row in rows}
        state_list = []
        for spec, display_name, display_pid, task_runtime, config_error in page:
            labels = task_tags.get(display_pid, {}).get('tags', [])
            stats = job_stats.get(display_pid) or {}
            task_state = {'id': display_pid, 'tags': labels, 'name': display_name, 'dirname': spec.get('dir_name'), 'group_name': spec.get('group_name') or stats.get('group_name') or '', 'folder_name': spec.get('folder_name') or stats.get('folder_name') or '', 'main_file': spec.get('main_file') or '', 'schedule_configured': bool(spec.get('schedule_configured')), 'schedule_enabled': bool(spec.get('schedule_enabled')), 'last_status': stats.get('last_status'), 'failed_times': stats.get('failed_times') or 0, 'last_sms_alarm': str(stats.get('last_sms_alarm') or ''), 'max_instances': spec.get('max_instances') or 1, 'total_failures': stats.get('total_failures') or 0, 'owner': (spec.get('schedule_form') or {}).get('owner', ''), 'application': applications.get(display_pid, {})}
            task_state.update(task_runtime if task_runtime is not None else _task_runtime(spec, runtime))
            if config_error:
                task_state['config_error'] = config_error
                task_state['group_name'] = spec.get('group_name') or ''
                task_state['folder_name'] = spec.get('folder_name') or ''
            state_list.append(task_state)
        return success_msg({'items': state_list, 'total': matched})

class Schedule(Resource):

    def get(self):
        if _scheduler_control_enabled():
            return _proxy_scheduler_resource('/api/taskinfo/schedule')
        pid = request.args.get('pid')
        if not pid:
            return error_msg('missing task pid')
        try:
            return success_msg(load_schedule(pid))
        except Exception as exc:
            return error_msg(str(exc))

    def post(self):
        if _scheduler_control_enabled():
            return _proxy_scheduler_resource('/api/taskinfo/schedule')
        payload = request.get_json(silent=True) or {}
        try:
            return success_msg({'preview': preview_schedule(form=payload)})
        except Exception as exc:
            return error_msg(str(exc))

    def put(self):
        if _scheduler_control_enabled():
            return _proxy_scheduler_resource('/api/taskinfo/schedule')
        payload = request.get_json(silent=True) or {}
        pid = payload.get('pid') or request.args.get('pid')
        if not pid:
            return error_msg('missing task pid')
        try:
            payload['updated_by'] = g.identity['username']
            if 'version' not in payload:
                return (error_msg('缺少配置版本，请重新打开配置。'), 409)
            data = save_schedule(pid, payload, allow_legacy_owner=False)
            if data.get('pid') != pid:
                return error_msg('schedule save pid mismatch: request {}, response {}'.format(pid, data.get('pid')))
            from app.api.operations import _apply
            return success_msg(_apply(pid, data))
        except Exception as exc:
            return error_msg(str(exc))

class Action(Resource):

    def post(self):
        if _scheduler_control_enabled():
            return _proxy_scheduler_resource('/api/taskinfo/editTask')
        req_data = request.args
        pid = req_data.get('id')
        state = req_data.get('state')
        try:
            spec = resolve_task_spec(pid=pid)
            pid = spec.get('pid')
            if state == 'pause':
                set_schedule_enabled(pid, False, actor=g.identity['username'])
                ignores.add(pid)
                if scheduler.get_job(pid):
                    scheduler.remove_job(pid)
                msg = 'task paused'
            elif state == 'kill':
                set_schedule_enabled(pid, False, actor=g.identity['username'])
                ignores.add(pid)
                if scheduler.get_job(pid):
                    scheduler.remove_job(pid)
                self.kill(pid)
                msg = 'task stopped'
            elif state == 'start':
                set_schedule_enabled(pid, True, actor=g.identity['username'])
                ignores.remove(pid)
                aps_start(task_pid=pid, action='start')
                msg = 'task started'
            elif state == 'refresh':
                ignores.remove(pid)
                aps_start(task_pid=pid, action='refresh')
                msg = 'task refreshed'
            else:
                return error_msg('unsupported state action')
            from app.bootstrap.schedule_config import record_application
            saved = load_schedule(pid)
            record_application(pid, saved.get('version', 0), 'applied')
            return success_msg(msg)
        except Exception as exc:
            if pid and state in ('start', 'refresh'):
                from app.bootstrap.schedule_config import record_application
                saved = load_schedule(pid)
                record_application(pid, saved.get('version', 0), 'failed', str(exc))
            return error_msg(str(exc))

    def kill(self, pid):
        for process_id in runnings.cancel(pid):
            kill_process(process_id)

class TaskLogs(Resource):

    def todict(self, data):
        return {'logid': data[0], 'id': data[1], 'name': data[2], 'dirname': data[3], 'group_name': data[4], 'folder_name': data[5], 'state': data[6], 'datetime': f'{data[7]}', 'starttime': f'{data[8]}', 'times': f'{data[9]}'}

    def post(self):
        current_page, pagesize = _get_page_args()
        pid = request.args.get('taskid')
        taskname = (request.args.get('taskname') or '')[:200]
        taskstate = request.args.get('taskstate')
        datetimeval = request.args.getlist('datetimeval[]')
        try:
            from app.bootstrap.history import date_range, page
            dates = date_range(datetimeval)
            scope = request.args.get('scope', 'online')
            cursor = request.args.get('cursor', '')
            if current_page > 1 and (not cursor):
                raise ValueError('请通过下一页继续查询，或重新搜索。')
            clauses, params = _build_task_log_filters(pid=pid, taskstate=taskstate, datetimeval=dates, taskname=taskname)
            val, has_more, next_cursor = page(clauses, params, pagesize, scope, cursor, [pid, taskname, taskstate, dates, scope, pagesize])
            data = {'total': _approx_total(current_page, pagesize, len(val), has_more), 'has_more': has_more, 'total_exact': False, 'next_cursor': next_cursor, 'date_range': [str(value) for value in dates], 'data': list(map(self.todict, val))}
            return success_msg(data)
        except ValueError as err:
            return (error_msg(str(err)), 400)
        except Exception as err:
            return error_msg(str(err))

class SystemLogs(Resource):

    def todict(self, data):
        return {'id': data[0], 'name': data[1], 'systeminfo': data[2], 'datetime': f'{data[3]}',
                'logid': data[4], 'kind': data[5]}

    def post(self):
        current_page, pagesize = _get_page_args()
        systemids = request.args.get('systemids')
        datetimeval = request.args.getlist('datetimeval[]')
        try:
            clauses, params = _build_system_log_filters(
                systemids, datetimeval, include_manual=request.args.get('include_manual') == '1',
                kind=request.args.get('kind', ''))
            where_sql = ''
            if clauses:
                where_sql = ' AND ' + ' AND '.join(clauses)
            sql = f"""SELECT pid, taskname, system_info, datetime_info, id, {_SYSTEM_EVENT_KIND}
                      FROM wfs_schedule_history
                      WHERE 1=1{where_sql} ORDER BY datetime_info DESC, id DESC LIMIT ? OFFSET ?"""
            limit = pagesize + 1
            offset = (current_page - 1) * pagesize
            with GaussDB() as db:
                rows = db.execute_query_sql(sql=sql, return_json=False, params=tuple(params + [limit, offset]))
            has_more = len(rows) > pagesize
            val = rows[:pagesize]
            data = {'total': _approx_total(current_page, pagesize, len(val), has_more), 'has_more': has_more, 'total_exact': False, 'data': list(map(self.todict, val))}
            return success_msg(data)
        except ValueError as err:
            return (error_msg(str(err)), 400)
        except Exception as err:
            return error_msg(str(err))

class TaskIds(Resource):

    def post(self):
        return success_msg(_task_id_options())

class Groups(Resource):

    def post(self):
        groups = sorted({spec.get('group_name') for spec in discover_task_specs(TASK_DIR)})
        return success_msg(groups)

class DetailLog(Resource):

    def post(self):
        try:
            pid = request.args.get('id')
            sql = 'SELECT ' + LOG_PREVIEW_SQL + ' FROM wfs_run_history where pid=? order by end_time desc limit 1'
            with GaussDB() as db:
                res = db.execute_query_sql(sql=sql, return_json=False, params=(pid,))
        except Exception as exc:
            return error_msg('log read failed: ' + str(exc))
        return success_msg(_log_content(res[0][0]) if res else ' ')

class TaskLogDetail(Resource):

    def post(self):
        try:
            log_id = request.args.get('id')
            end_time = request.args.get('end_time')
            pid = request.args.get('pid')
            if log_id and end_time:
                sql = 'SELECT ' + LOG_PREVIEW_SQL + ',id,pid FROM wfs_run_history WHERE id=? AND end_time=? LIMIT 1'
                with GaussDB() as db:
                    res = db.execute_query_sql(sql=sql, return_json=False, params=(log_id, end_time))
                    if not res:
                        res = db.execute_query_sql(sql=sql.replace('wfs_run_history', 'wfs_run_history_archive'), return_json=False, params=(log_id, end_time))
            elif pid:
                sql = 'SELECT ' + LOG_PREVIEW_SQL + ',id,pid FROM wfs_run_history WHERE pid=? ORDER BY end_time DESC LIMIT 1'
                with GaussDB() as db:
                    res = db.execute_query_sql(sql=sql, return_json=False, params=(pid,))
            else:
                return error_msg('missing log id')
        except Exception as exc:
            return error_msg('log read failed: ' + str(exc))
        content = _log_content(res[0][0]) if res else ' '
        if res:
            # New history rows contain only a small summary. Preserve the existing
            # bounded detail preview when a full retained execution file exists.
            try:
                from app.bootstrap.operations import read_log
                detail = read_log(res[0][1], 'tail')
                record = detail['record']
                # A capped or failed file write can omit the error captured from the live pipe.
                prefer_summary = (record.get('status') in ('failed', 'timed_out')
                                  and (record.get('log_truncated') or record.get('log_error'))
                                  and bool(content.strip()))
                if record['pid'] == res[0][2] and not detail['log_unavailable'] and not prefer_summary:
                    content = detail['content']
                    if detail['start_offset']:
                        content = '[仅显示日志末尾。]\n' + content
            except (ValueError, OSError):
                pass
        return success_msg(content)

class CallTask(Resource):

    def post(self):
        if _scheduler_control_enabled():
            return _proxy_scheduler_resource('/api/taskinfo/call_task')
        from app.bootstrap.admission import manual_request, RetryConflict
        try:
            pid = request.args.get('pid')
            if not pid:
                return error_msg('missing task pid')
            import uuid
            actor = g.identity['username']
            key = (request.get_json(silent=True) or {}).get('request_id') or uuid.uuid4().hex
            result = manual_request(actor, pid, key,
                                    lambda: call_task_once(pid, actor=actor, context={'request_id': key}),
                                    direct=True)
        except RetryConflict as exc:
            return error_msg(str(exc)), 400
        except Exception as exc:
            return (error_msg('任务启动未确认：' + str(exc)), 409)
        return success_msg(result)
