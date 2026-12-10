"""A one-hour ring of node heartbeat samples in the shared admission database."""
import datetime as dt
import json

from app.bootstrap.resource_peaks import TIMELINE_HOURS, chart_timeline
from app.bootstrap.timebase import BUSINESS_TZ


BLOCK_SECONDS = 300
WINDOW_SECONDS = TIMELINE_HOURS * 3600
# The two partial blocks on either side of the hour must not share a slot.
SLOTS = WINDOW_SECONDS // BLOCK_SECONDS + 1
HEARTBEAT_SECONDS = 10


def _key(node, block):
    return f'cluster-metrics:{node}:{block % SLOTS}'


def wall_time(timestamp):
    return dt.datetime.fromtimestamp(int(timestamp), BUSINESS_TZ).replace(tzinfo=None)


def append_sample(db, node, at, resources):
    """Called under the same transaction lock that validates the agent session."""
    timestamp = int(at)
    block = timestamp // BLOCK_SECONDS
    key = _key(node, block)
    row = db.execute('SELECT payload FROM settings WHERE key=?', (key,)).fetchone()
    samples = json.loads(row[0]) if row else []
    if samples and samples[0][0] // BLOCK_SECONDS != block:
        samples = []
    point = [timestamp, resources['cpu'], resources['memory']]
    # Agents can send several readiness updates while installing releases.
    # Only the latest reading per five-second slot belongs in the trend.
    if samples and timestamp < samples[-1][0]:
        return
    if samples and samples[-1][0] // 5 == timestamp // 5:
        samples[-1] = point
    else:
        samples.append(point)
    db.replace('settings', ('key', 'payload'), (key, json.dumps(samples, separators=(',', ':'))))


def read_samples(db, nodes, observed_at):
    end = int(observed_at)
    start = end - WINDOW_SECONDS
    keys = {_key(node, block): node for node in nodes
            for block in range(start // BLOCK_SECONDS, end // BLOCK_SECONDS + 1)}
    placeholders = ','.join('?' for _ in keys)
    rows = db.execute(f'SELECT key,payload FROM settings WHERE key IN ({placeholders})', tuple(keys))
    result = {node: [] for node in nodes}
    for key, payload in rows:
        for stamp, cpu, memory in json.loads(payload):
            if start <= stamp <= end:
                result[keys[key]].append({'time': wall_time(stamp), 'cpu': cpu, 'memory': memory})
    return result


def timeline(samples, resources, end):
    return chart_timeline({
        'samples': samples, 'sample_interval_seconds': HEARTBEAT_SECONDS, 'warning': '',
        'current': (resources or {}).get('cpu'), 'current_memory': (resources or {}).get('memory'),
    }, now=end)
