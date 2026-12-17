"""Single-scheduler backlog sampling. No network delivery or sampling in submission paths."""
from collections import deque
import datetime as dt
import json
import logging
import os
import threading
import time
import uuid

from app.bootstrap import admission, dispatch_control
from app.bootstrap.helpers import get_runtime_env
from app.bootstrap.operational_policy import load
from app.bootstrap.timebase import business_now

logger = logging.getLogger(__name__)
_KEY = 'queue:incident'
_INTERVAL = 10


def pressure(policy, count, oldest):
    reasons = []
    percent = policy['backlog_percent']
    if percent and count * 100 >= policy['max_pending'] * percent:
        reasons.append(f"排队容量已用 {count}/{policy['max_pending']}，达到 {percent}% 预警线")
    seconds = policy['backlog_wait_seconds']
    if seconds and oldest >= seconds:
        reasons.append(f"最长等待 {oldest} 秒，达到 {seconds} 秒预警线")
    return '。'.join(reasons)


def _notify(db, incident, opening, message, now):
    if get_runtime_env() != 'production':
        return
    kind = 'backlog' if opening else 'backlog_recovery'
    for channel in ('email', 'sms'):
        receiver = os.environ.get('WFS_QUEUE_ALERT_' + channel.upper() + '_RECEIVER', '').strip()
        if not receiver:
            continue
        payload = json.dumps(dict(receiver=receiver, task_name='全局执行队列', output=message), ensure_ascii=False)
        db.execute_sql("INSERT INTO wfs_notifications(id,pid,channel,status,attempts,created_at,due_at,payload,message,kind,incident) "
                       "VALUES(?,?,?,'pending',0,?,?,?,'',?,?)",
                       params=(incident+':'+channel+':'+kind, 'scheduler-queue', channel, now, now, payload, kind, incident))


def _transition(db, active, message, now):
    # Lock only on a transition. Persist the incident and its outbox entries together.
    db.execute('BEGIN')
    row = db.execute('SELECT payload FROM settings WHERE key=?', (_KEY,)).fetchone()
    current = json.loads(row[0]) if row else {}
    if bool(current) == active:
        return current
    if active:
        current = dict(id=uuid.uuid4().hex, since=str(now))
        db.replace('settings', ('key','payload'), (_KEY, json.dumps(current)))
    else:
        db.execute('DELETE FROM settings WHERE key=?', (_KEY,))
    _notify(db.database, current['id'], active, message or '执行队列积压已恢复至预警线以下。', now)
    return current if active else {}


class Monitor:
    def __init__(self):
        self.samples = deque(maxlen=100)
        self._latest = None
        self._high = self._low = 0
        self._revision = None

    def sample(self, policy):
        at, now = time.monotonic(), business_now()
        if (self._revision != policy['revision'] or
                self.samples and at - self.samples[-1][0] > 2 * _INTERVAL):
            self._high = self._low = 0
            self.samples.clear()
            self._revision = policy['revision']
        with admission.store() as db:
            count, first, raw = db.execute("""
                SELECT COUNT(*), MIN(CASE WHEN status='pending' THEN created_at END),
                       (SELECT payload FROM settings WHERE key=?)
                FROM work_requests WHERE status IN ('pending','dispatching') AND kind<>'direct'
            """, (_KEY,)).fetchone()
            oldest = max(0, int((now - dt.datetime.fromisoformat(first)).total_seconds())) if first else 0
            message = pressure(policy, count, oldest)
            incident = json.loads(raw) if raw else {}
            self._high = self._high + 1 if message else 0
            self._low = 0 if message else self._low + 1
            if (self._high >= 3 and not incident) or (self._low >= 3 and incident):
                incident = _transition(db, bool(message), message, now)
        self.samples.append((at, count))
        baseline = next((value for ts, value in reversed(self.samples) if at-ts >= 300), None)
        peak = max(value for ts, value in self.samples if at-ts <= 900)
        self._latest = (at, dict(incident=incident, growth_5m=None if baseline is None else count-baseline,
                                 peak=peak, sampled_at=str(now), observed_seconds=int(at-self.samples[0][0])))

    def snapshot(self):
        latest = self._latest
        if latest is None or time.monotonic() - latest[0] > 3 * _INTERVAL:
            return {'live':False}
        return dict(latest[1], live=True)


monitor = Monitor()


def _loop():
    next_check = 0
    while True:
        try:
            policy = load('dispatch')
            dispatch_control.sample_disk(policy['disk_min_mb'])
            if time.monotonic() >= next_check:
                next_check = time.monotonic() + _INTERVAL
                monitor.sample(policy)
        except Exception:
            logger.exception('Queue monitoring unavailable')
        time.sleep(2)


def start():
    try:
        threading.Thread(target=_loop, name='wfs-queue-monitor', daemon=True).start()
    except RuntimeError:
        logger.exception('Queue monitoring could not start')
