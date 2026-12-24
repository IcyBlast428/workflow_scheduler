"""Minute counters for automatic scheduling. No task identifiers leave the process."""
import math

MINUTES = 15
# The fastest supported start interval is 100 ms (600 starts per minute).
DELAY_LIMIT = 640
COUNTERS = ('planned', 'started', 'expired')


def add(buckets, now, event, at, count=1, delay=None, limits=None):
    minute = int(at // 60)
    floor = int(now // 60) - MINUTES + 1
    for old in tuple(buckets):
        if old < floor:
            del buckets[old]
    if not floor <= minute <= int(now // 60):
        return
    row = buckets.setdefault(minute, dict(planned=0, started=0, expired=0, delays=[]))
    if event == 'observe':
        row['observed_at'] = now
        row['limits'] = limits
    elif event in COUNTERS:
        row[event] += count
        if event == 'started' and delay is not None and math.isfinite(delay) and delay >= 0:
            if len(row['delays']) >= DELAY_LIMIT:
                del row['delays'][0]
            row['delays'].append(round(delay, 2))


def export(buckets):
    # The collector releases its lock before writing JSON.
    return [dict(row, minute=minute, delays=list(row['delays'])) for minute, row in buckets.items()]


def aggregate(payloads, now):
    """Merge counters by event minute and pool raw delay samples before taking P95.

    A heartbeat distinguishes an observed idle minute from an unobserved one.
    Older workers may publish runtime metrics without the optional capacity key.
    """
    from app.bootstrap.runtime_metrics import summarize
    end = int(now // 60)
    rows = {m: dict(minute=m, observed=False, planned=0, started=0, expired=0, delays=[])
            for m in range(end - MINUTES + 1, end + 1)}
    limits = None
    latest = None
    invalid = False
    for payload in payloads:
        items = payload.get('capacity', [])
        if not isinstance(items, list):
            invalid = True
            continue
        for item in items[:MINUTES]:
            if not isinstance(item, dict) or type(item.get('minute')) is not int:
                invalid = True
                continue
            row = rows.get(item['minute'])
            if row is None:
                continue
            if (any(type(item.get(k)) is not int or item[k] < 0 for k in COUNTERS)
                    or not isinstance(item.get('delays'), list)):
                invalid = True
                continue
            for k in COUNTERS:
                row[k] += item[k]
            row['delays'].extend(d for d in item['delays'][:DELAY_LIMIT]
                                 if type(d) in (float, int) and 0 <= d <= 1e15)
            at = item.get('observed_at')
            policy = item.get('limits')
            if (type(at) in (int, float) and 0 <= at <= now and int(at//60) == row['minute']
                    and isinstance(policy, dict)
                    and all(type(policy.get(k)) is int and policy[k] > 0 for k in ('max_active', 'start_interval_ms'))):
                row['observed'] = True
                if latest is None or at > latest:
                    latest = at
                    interval = policy['start_interval_ms']
                    limits = dict(max_active=policy['max_active'], start_interval_ms=interval,
                                  starts_per_minute=round(60000 / interval, 2))
                    if (policy.get('interval_mode') == 'adaptive'
                            and type(policy.get('adaptive_min_ms')) is int
                            and 0 < policy['adaptive_min_ms'] <= interval):
                        limits['interval_mode'] = 'adaptive'
                        limits['adaptive_min_ms'] = policy.get('adaptive_min_ms')
                        limits['interval_reason'] = str(policy.get('interval_reason') or '')[:80]
    totals = {k: sum(row[k] for row in rows.values()) for k in COUNTERS}
    all_delays = [d for row in rows.values() for d in row['delays']]
    for row in rows.values():
        data = summarize(row.pop('delays'))
        row['delay_p95_ms'] = data['p95_ms'] if data else None
    data = summarize(all_delays)
    return dict(rows=list(reversed(rows.values())), totals=totals, delay_p95_ms=data['p95_ms'] if data else None,
                delay_samples=len(all_delays), minutes=MINUTES, observed_minutes=sum(r['observed'] for r in rows.values()),
                live=latest is not None and now-latest <= 20, limits=limits, incomplete=invalid)
