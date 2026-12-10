"""Bounded resource timelines and executions overlapping a sampled instant."""
import datetime as dt
import json
import os
import re
from collections import deque

from app.bootstrap.database import GaussDB
from app.bootstrap.execution_state import MISSED, SKIPPED
from app.bootstrap.system_metrics import CPU_RETENTION_SECONDS
from app.bootstrap.timebase import business_now, business_time


TIMELINE_HOURS = 1
BUCKET_SECONDS = 40
SURGE_WINDOW = dt.timedelta(seconds=15)
SURGE_THRESHOLDS = {'cpu': 20, 'memory': 5}
SURGE_LIMIT = 24
RESULT_LIMIT = 30
ACTIVE_LIMIT = 200


def _metric_surges(points, metric, threshold, gap):
    recent = deque()
    previous = None
    strongest = None
    last_end = None
    for index, (at, row) in enumerate(points):
        value = row.get(metric)
        # A sizeable fall separates two rises even if their short windows overlap.
        reversed_rise = strongest is not None and value is not None and (
            points[strongest[2]][1][metric] - value >= threshold / 2
        )
        if value is None or reversed_rise or (previous is not None and at - previous >= gap):
            if strongest is not None:
                yield strongest
                strongest = last_end = None
            recent.clear()
        previous = at
        if value is None:
            continue
        while recent and at - points[recent[0]][0] > SURGE_WINDOW:
            recent.popleft()
        if recent:
            start = min(recent, key=lambda old: (points[old][1][metric], -old))
            increase = round(value - points[start][1][metric], 6)
            if increase >= threshold:
                if last_end is not None and start > last_end:
                    yield strongest
                    strongest = None
                if strongest is None or increase > strongest[0]:
                    strongest = (increase, start, index)
                last_end = index
        recent.append(index)
    if strongest is not None:
        yield strongest


def _surges(points, gap):
    qualified = [
        (end, increase, start, metric)
        for metric, threshold in SURGE_THRESHOLDS.items()
        for increase, start, end in _metric_surges(points, metric, threshold, gap)
    ]
    return sorted(qualified, reverse=True)[:SURGE_LIMIT]


def _chart_point(at, row):
    return {'time': at.isoformat(' ', timespec='seconds'), 'cpu': row.get('cpu'), 'memory': row.get('memory')}


def chart_timeline(snapshot, *, now=None):
    """Keep both peaks from each bucket and retain the real sample timestamps."""
    points = [(business_time(row['time']), row) for row in snapshot['samples']]
    now = now or business_now()
    cutoff = now - dt.timedelta(hours=TIMELINE_HOURS)
    points = sorted(((at, row) for at, row in points if cutoff <= at <= now), key=lambda point: point[0])
    buckets = {}
    bucket = dt.timedelta(seconds=BUCKET_SECONDS)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for index, (at, _) in enumerate(points):
        start = (at - midnight) // bucket
        buckets.setdefault(start, []).append(index)

    interval = snapshot['sample_interval_seconds']
    gap = dt.timedelta(seconds=2 * interval)
    selected = {0, len(points) - 1}
    # Keep interruptions of an individual metric even if the other metric
    # stays available and a later sample supplies the peak of this bucket.
    for index in range(1, len(points)):
        if (points[index][0] - points[index - 1][0] >= gap
                or any((points[index - 1][1].get(metric) is None) != (points[index][1].get(metric) is None)
                       for metric in ('cpu', 'memory'))):
            selected.update((index - 1, index))
    for indexes in buckets.values():
        for metric in ('cpu', 'memory'):
            valid = [index for index in indexes if points[index][1].get(metric) is not None]
            if valid:
                selected.add(max(valid, key=lambda index: points[index][1][metric]))

    surges = []
    for end, _, start, metric in _surges(points, gap):
        selected.update((start, end))
        sample = _chart_point(*points[end])
        surges.append({**sample, 'metric': metric,
                       'from': points[start][0].isoformat(' ', timespec='seconds'),
                       'before': points[start][1][metric], 'after': sample[metric]})
    samples = []
    for index, (at, row) in enumerate(points):
        if index not in selected:
            continue
        sample = _chart_point(at, row)
        if index and at - points[index - 1][0] >= gap:
            sample['gap_before'] = True
        samples.append(sample)
    return {key: snapshot[key] for key in ('current', 'current_memory', 'warning')} | {
        'samples': samples, 'sample_interval_seconds': interval, 'bucket_seconds': BUCKET_SECONDS,
        'surges': surges,
    }


def sample_instant(value):
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}', value or ''):
        raise ValueError('请选择有效的资源采样时间。')
    try:
        at = dt.datetime.fromisoformat(value)
    except ValueError:
        raise ValueError('请选择有效的资源采样时间。') from None
    now = business_now()
    if not now - dt.timedelta(seconds=CPU_RETENTION_SECONDS) <= at <= now:
        raise ValueError('所选时间超出资源采样保留范围。')
    return at


def sample_window(at, since):
    end = sample_instant(at)
    start = sample_instant(since) if since is not None else end
    if not dt.timedelta() <= end - start <= SURGE_WINDOW:
        raise ValueError('请选择 15 秒内的资源上升区间。')
    return start, end


def _record(payload):
    try:
        value = json.loads(payload) if payload else {}
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _on_sampled_node(record):
    if record.get('cluster_job'):
        return bool(record.get('execution_node')) and record['execution_node'] == os.getenv('WFS_ARTIFACT_NODE')
    return 'process_id' not in record or record['process_id'] is not None


def _live_interval(payload, since, at):
    record = _record(payload)
    if (not record.get('pid') or not record.get('start_time') or record.get('status') in ('queued', 'skipped', 'missed')
            or not _on_sampled_node(record)):
        return None
    try:
        start = business_time(record['start_time'])
        end = business_time(record['end_time']) if record.get('end_time') else None
    except (TypeError, ValueError):
        return None
    if start > at or (end is not None and end <= since):
        return None
    return record['pid'], record.get('task_name'), start, end


def _node_executions(db, node, since, at):
    # The journal includes short-lived trial Jobs as well as published runs.
    # Scope by the observed container interval before limiting crowded peaks.
    rows = db.execute_query_sql("""
        WITH placed AS (
            SELECT run_id,pid,status,CAST(payload AS json) AS record
            FROM wfs_state_journal_journal
            WHERE created_at<=? AND status NOT IN ('queued','skipped','missed')
        ), intervals AS (
            SELECT run_id,pid,record->>'task_name' AS name,status,record->>'cluster_pod_state' AS phase,
                CAST(NULLIF(record->>'cluster_started_at','') AS timestamp) AS started,
                CAST(COALESCE(NULLIF(record->>'cluster_finished_at',''),
                              NULLIF(record->>'end_time','')) AS timestamp) AS ended
            FROM placed WHERE record->>'execution_node'=?
        )
        SELECT run_id,pid,name,started,ended FROM intervals
        WHERE started<=? AND (ended>? OR (ended IS NULL AND status='running' AND phase='running'))
        ORDER BY started DESC,run_id DESC LIMIT ?
    """, params=(at.isoformat(' ', timespec='microseconds'), node, at, since, RESULT_LIMIT + 1))
    return {'items': [
        {'run_id': run_id, 'pid': pid, 'task_name': name or pid,
         'start_time': start.isoformat(' ', timespec='seconds'),
         'end_time': end.isoformat(' ', timespec='seconds') if end else ''}
        for run_id, pid, name, start, end in rows[:RESULT_LIMIT]
    ], 'truncated': len(rows) > RESULT_LIMIT}


def executions_at(at, since=None, *, node=None):
    since = at if since is None else since
    with GaussDB() as db:
        if node is not None:
            return _node_executions(db, node, since, at)
        # Read before history so a completion racing the two reads appears in at least one.
        active = db.execute_query_sql("""
            SELECT run_id,payload FROM wfs_state_journal_journal
            WHERE created_at<=? AND (status='running' OR
                (pending=1 AND status NOT IN ('queued','skipped','missed')))
            ORDER BY created_at DESC,run_id DESC LIMIT ?
        """, params=(at.isoformat(' ', timespec='microseconds'), ACTIVE_LIMIT + 1))
        results = {}
        for run_id, payload in active[:ACTIVE_LIMIT]:
            if interval := _live_interval(payload, since, at):
                results[run_id] = (*interval, False)
        truncated = len(active) > ACTIVE_LIMIT
        for table in ('wfs_run_history', 'wfs_run_history_archive'):
            rows = db.execute_query_sql(f"""
                SELECT h.id,h.pid,h.taskname,h.start_time,h.end_time,j.payload
                FROM {table} h LEFT JOIN wfs_state_journal_journal j ON j.run_id=h.id
                WHERE h.start_time<=? AND h.end_time>?
                    AND (h.state IS NULL OR h.state NOT IN (?,?))
                ORDER BY h.start_time DESC,h.id DESC LIMIT ?
            """, params=(at, since, SKIPPED, MISSED, RESULT_LIMIT + 1))
            truncated |= len(rows) > RESULT_LIMIT
            for run_id, pid, name, start, end, payload in rows:
                record = _record(payload)
                if not _on_sampled_node(record):
                    continue
                if run_id not in results or not results[run_id][4]:
                    results[run_id] = (pid, name, business_time(start), business_time(end), True)

    sorted_runs = sorted(results, key=lambda run_id: (results[run_id][2], run_id), reverse=True)
    items = []
    for run_id in sorted_runs[:RESULT_LIMIT]:
        pid, name, start, end, historical = results[run_id]
        item = {'run_id': run_id, 'pid': pid, 'task_name': name or pid,
                'start_time': start.isoformat(' ', timespec='seconds'),
                'end_time': end.isoformat(' ', timespec='seconds') if end else ''}
        if historical:
            item['history'] = {'logid': run_id, 'id': pid, 'name': name or pid, 'datetime': end.isoformat(' ')}
        items.append(item)
    return {'items': items, 'truncated': truncated or len(sorted_runs) > RESULT_LIMIT}
