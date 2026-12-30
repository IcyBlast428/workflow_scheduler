"""Persistent alerts with incident cooldown and conservative delivery recovery.

Once a network send starts, ambiguous failures are marked unknown; they are
never automatically resent. Failures before sending can be retried safely.
"""
from app.bootstrap.timebase import business_now
import datetime as dt
import html
import json
import logging
import os
import threading
import time
import uuid
from app.bootstrap.database import GaussDB
from app.bootstrap.execution_state import is_failure
from app.bootstrap.helpers import get_runtime_env
logger = logging.getLogger(__name__)
_lock = threading.RLock()
_started = False


def _alert_output(output, kind, limit):
    """Keep the failure reason and final error line under each channel's existing cap."""
    if kind != 'failure' or len(output) <= limit:
        return output[:limit]
    head = min(1024, limit // 4)
    gap = '\n…\n'
    return output[:head] + gap + output[-(limit - head - len(gap)):]


def enqueue_result(db, record, output):
    if get_runtime_env() != 'production':
        return
    pid, ended = (record['pid'], dt.datetime.fromisoformat(record['end_time']))
    if db.dialect == 'PostgreSQL':
        import hashlib
        key = int.from_bytes(hashlib.sha256(('wfs-alert:' + pid).encode()).digest()[:8], 'big', signed=True)
        db.execute_query_sql('SELECT pg_advisory_xact_lock(CAST(? AS BIGINT))', params=(key,))
    else:
        db.execute_sql('LOCK TABLE wfs_alert_incidents IN EXCLUSIVE MODE')
    previous = db.execute_query_sql('SELECT incident,last_alert_at,failures FROM wfs_alert_incidents WHERE pid=?', params=(pid,))
    critical = False
    if is_failure(record.get('state')):
        kind = 'failure'
        incident = previous[0][0] if previous else uuid.uuid4().hex
        cooldown = max(60, int(os.environ.get('WFS_ALERT_COOLDOWN_SECONDS', '1800')))
        thresholds = record.get('failure_thresholds')
        failures = previous[0][2] + 1 if previous else 1
        critical = bool(thresholds and failures >= thresholds[1])
        if previous and failures not in (thresholds or ()) and (ended - dt.datetime.fromisoformat(str(previous[0][1]))).total_seconds() < cooldown:
            db.execute_sql('UPDATE wfs_alert_incidents SET failures=failures+1 WHERE pid=?', params=(pid,))
            return
        if previous:
            db.execute_sql('UPDATE wfs_alert_incidents SET last_alert_at=?,failures=failures+1 WHERE pid=?', params=(ended, pid))
        else:
            db.execute_sql('INSERT INTO wfs_alert_incidents(pid,incident,opened_at,last_alert_at,failures) VALUES(?,?,?,?,1)', params=(pid, incident, ended, ended))
    elif record.get('state') == 0 and previous:
        kind, incident = ('recovery', previous[0][0])
        db.execute_sql('DELETE FROM wfs_alert_incidents WHERE pid=?', params=(pid,))
    else:
        return
    rows = db.execute_query_sql('SELECT sms_receiver,email_receiver FROM wfs_job_stats WHERE pid=?', params=(pid,))
    if not rows:
        return
    for channel, receiver in zip(('sms', 'email'), rows[0]):
        if not receiver:
            continue
        payload = json.dumps({'receiver': receiver, 'task_name': record['task_name'], 'critical': critical,
                              'output': _alert_output(output, kind, 64000)}, ensure_ascii=False)
        identifier = record['run_id'] + ':' + channel + ':' + kind
        if not db.execute_query_sql('SELECT 1 FROM wfs_notifications WHERE id=?', params=(identifier,)):
            db.execute_sql("INSERT INTO wfs_notifications(id,pid,channel,status,attempts,created_at,due_at,payload,message,kind,incident) VALUES(?,?,?,'pending',0,?,?,?,'',?,?)", params=(identifier, pid, channel, ended, ended, payload, kind, incident))

def _resolve(db, receiver, channel):
    from app.bootstrap.notification_recipients import getReceiverList
    return getReceiverList(receiver, 'telephone' if channel == 'sms' else 'email', db.get_connection())

def _send(channel, recipients, pid, payload, kind):
    label = '执行恢复' if kind == 'recovery' else '执行失败'
    if kind in ('backlog', 'backlog_recovery'):
        label = '积压预警' if kind == 'backlog' else '积压恢复'
    if payload.get('critical'):
        label = '严重连续失败'
    if channel == 'sms':
        from app.common.sms import send_sms
        if not send_sms(recipients, f"WFS任务 {pid} {label}。\n{_alert_output(payload['output'], kind, 200)}"):
            return False
    else:
        from app.common.mail import send_mail
        send_mail(to_receivers=recipients, subject=f"WFS任务 {payload['task_name'] or pid} {label}", body=f"PID: {html.escape(pid)}<br/><pre>{html.escape(payload['output'])}</pre>")
    return True

def _claim(identifier, attempts):
    """Commit the send boundary before contacting the gateway, even across workers."""
    with GaussDB() as db:
        db.begin_transaction()
        try:
            rows = db.execute_query_sql(
                "SELECT id FROM wfs_notifications WHERE id=? AND status='pending' AND attempts=? FOR UPDATE",
                params=(identifier, attempts))
            if rows:
                db.execute_sql("UPDATE wfs_notifications SET status='sending',attempts=attempts+1 WHERE id=?",
                               params=(identifier,))
            db.set_commit()
            return bool(rows)
        except Exception:
            db.set_rollback()
            raise


def _record_result(identifier, attempts, status, message):
    # A late gateway response cannot overwrite recovery or manual resolution.
    with GaussDB() as db:
        db.execute_sql("UPDATE wfs_notifications SET status=?,message=? "
                       "WHERE id=? AND status='sending' AND attempts=?",
                       params=(status, message, identifier, attempts))


def _deliver(identifier, pid, channel, raw, kind, attempts):
    try:
        payload = json.loads(raw)
        with GaussDB() as db:
            recipients = _resolve(db, payload['receiver'], channel)
        if not recipients:
            raise ValueError('没有可用的接收人')
    except Exception as exc:
        # No gateway call has started. Keep the original backoff and retry limit.
        due = business_now() + dt.timedelta(seconds=min(3600, 30 * 2 ** (attempts + 1)))
        with GaussDB() as db:
            db.execute_sql("UPDATE wfs_notifications SET attempts=attempts+1,status=?,due_at=?,message=? "
                           "WHERE id=? AND status='pending' AND attempts=?",
                           params=('failed' if attempts + 1 >= 5 else 'pending', due, str(exc)[:1000],
                                   identifier, attempts))
        return
    if not _claim(identifier, attempts):
        return
    try:
        accepted = _send(channel, recipients, pid, payload, kind)
        status, message = ('sent', '网关已接受') if accepted else ('unknown', '网关未确认；请核对发送记录后人工处理。')
    except Exception as exc:
        status, message = 'unknown', str(exc)[:1000]
    _record_result(identifier, attempts + 1, status, message)


def process_batch(limit=20, recover=False):
    with _lock:
        with GaussDB() as db:
            if recover:
                db.execute_sql("UPDATE wfs_notifications SET status='unknown',message='服务重启前发送未确认；请核对网关记录，系统不会自动重发。' WHERE status='sending'")
            rows = db.execute_query_sql(
                "SELECT id,pid,channel,payload,kind,attempts FROM wfs_notifications "
                "WHERE status='pending' AND due_at<=? ORDER BY due_at,id LIMIT ?",
                params=(business_now(), limit))
        for row in rows:
            _deliver(*row)
    return len(rows)


def start_notifications():
    global _started
    if get_runtime_env() != 'production' or _started:
        return
    _started = True

    def loop():
        recover = True
        while True:
            try:
                process_batch(recover=recover)
                recover = False
            except Exception:
                logger.exception('persistent notification delivery unavailable')
            time.sleep(5)
    threading.Thread(target=loop, name='wfs-notifications', daemon=True).start()
