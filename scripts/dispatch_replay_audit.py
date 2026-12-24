"""Read-only reconciliation after a disposable dispatch replay has drained."""
from collections import Counter
from datetime import datetime
import json
import math

from app.bootstrap.execution_state import state_status
from app.bootstrap.runtime_metrics import summarize


def _payload(raw):
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def audit_replay(db, prefix, expected):
    """Verify one execution per planned firing. Return aggregate evidence only."""
    def read(columns, table):
        # Keep '_' literal and include all waves for this scenario.
        return db.execute_query_sql(f'SELECT {columns} FROM {table} WHERE LEFT(pid,?)=?',
                                    params=(len(prefix), prefix))

    requests = read('id,pid,run_id,kind,status,payload', 'wfs_state_admission_work_requests')
    receipts = read('key,pid,run_id,actor,status', 'wfs_state_admission_receipts')
    runs = read('run_id,pid,status,payload', 'wfs_executions')
    journals = read('run_id,pid,status,pending', 'wfs_state_journal_journal')
    history = read('id,pid,state,summary_version,end_time', 'wfs_run_history')
    summary = read('pid,status,executions,bucket', 'wfs_run_summary')
    accepted = {(key, pid, run): _payload(raw).get('scheduled_time')
                for key, pid, run, kind, status, raw in requests
                if kind == 'scheduled' and status == 'accepted' and run}
    acknowledged = {(key, pid, run) for key, pid, run, actor, status in receipts
                    if actor == 'scheduler' and status == 'accepted'}
    synced = {(run, pid) for run, pid, status, pending in journals if status == 'success' and pending == 0}
    committed = {(run, pid) for run, pid, state, version, _ in history if state == 0 and version == 1}
    # A correctly recorded missed firing must fail strict delivery but still
    # reconcile with the hourly summary of actual outcomes.
    expected_summary = Counter()
    for _, pid, state, _, ended in history:
        bucket = datetime.fromisoformat(str(ended)).replace(minute=0, second=0, microsecond=0)
        expected_summary[pid, state_status(state), bucket] += 1
    summarized = Counter()
    for pid, status, count, bucket in summary:
        summarized[pid, status, datetime.fromisoformat(str(bucket))] += count

    # The rolling telemetry sample can truncate large waves. Use all persisted
    # process launches, including children that started and subsequently failed.
    delays, firings, events = [], set(), []
    waves = {}
    duplicate_firings = 0
    started = succeeded = matched = 0
    for run, pid, status, raw in runs:
        record = _payload(raw)
        succeeded += status == 'success'
        process = record.get('process_id')
        if type(process) is not int or process <= 0:
            continue
        started += 1
        try:
            start = datetime.fromisoformat(record['start_time'])
            end = datetime.fromisoformat(record['end_time'])
            if start < end:
                events.extend(((start, 1), (end, -1)))
        except (KeyError, TypeError, ValueError):
            pass
        delay = record.get('start_delay_seconds')
        if type(delay) not in (int, float) or not 0 <= delay < math.inf:
            continue
        delays.append(delay * 1000)
        key, planned = record.get('request_id'), record.get('scheduled_time')
        if not isinstance(key, str) or not isinstance(planned, str) or not planned:
            continue
        # Compare each firing to its own plan, including the second minute
        # of a sustained backlog. Keep identifiers out of benchmark output.
        wave = waves.setdefault(planned, dict(starts=0, started_by_60s=0, ended_by_60s=0, last_start_s=0))
        wave['starts'] += 1
        wave['started_by_60s'] += delay <= 60
        wave['last_start_s'] = max(wave['last_start_s'], delay)
        try:
            elapsed = (datetime.fromisoformat(record['end_time']) - datetime.fromisoformat(planned)).total_seconds()
            wave['ended_by_60s'] += 0 <= elapsed <= 60
        except (KeyError, ValueError, TypeError):
            pass
        duplicate_firings += (pid, planned) in firings
        firings.add((pid, planned))
        link = (key, pid, run)
        if (status == 'success' and record.get('source') == 'scheduled'
                and record.get('run_id') == run and record.get('pid') == pid
                and accepted.get(link) == planned and link in acknowledged
                and (run, pid) in synced and (run, pid) in committed):
            matched += 1

    # History has a composite key (id, end_time), so check row counts as well
    # as linked IDs to catch duplicate completions and orphan rows.
    sizes = dict(requests=len(requests), receipts=len(receipts), executions=len(runs),
                 journals=len(journals), history=len(history))
    summary_matches = summarized == expected_summary
    verified = (expected > 0 and all(n == expected for n in sizes.values())
                and matched == len(firings) == expected and summary_matches)
    anomalies = dict(unmatched=max(0, expected - matched), unstarted=len(runs) - started,
                     missing_delay=started - len(delays), duplicate_firings=duplicate_firings,
                     duplicate_history=len(history) - len({row[0] for row in history}),
                     pending_journal=sum(row[3] != 0 for row in journals))
    active = peak = 0
    for _, change in sorted(events):  # End before start at a shared boundary.
        active += change
        peak = max(active, peak)
    return dict(verified=verified, expected=expected, **sizes, accepted=len(accepted),
                peak_active=peak, timed_executions=len(events) // 2,
                rejected=sum(row[4] == 'rejected' for row in requests),
                committed=sum(row[2] == 0 for row in history),
                started=started, succeeded=succeeded, matched=matched, unique_firings=len(firings),
                anomalies={name: count for name, count in anomalies.items() if count},
                summary_matches=summary_matches, start_delay=summarize(delays),
                waves=[waves[key] for key in sorted(waves)],
                started_by_60s=sum(ms <= 60_000 for ms in delays),
                started_by_120s=sum(ms <= 120_000 for ms in delays))
