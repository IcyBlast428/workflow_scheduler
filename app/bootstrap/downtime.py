"""Reconcile known future firings from the previous scheduler, never infer old deployments."""
import datetime as dt
import hashlib
import json
import logging
import threading
import time

from app.bootstrap import admission, recovery_files, schedule_spool
from app.bootstrap.connection_settings import _cipher
from app.bootstrap.operational_policy import load
from app.bootstrap.schedule_config import build_scheduler_trigger
from app.bootstrap.timebase import BUSINESS_TZ, business_now, business_time

logger = logging.getLogger(__name__)
_WINDOW = dt.timedelta(days=7)
_MAX_AUTO = 20
_KEY = hashlib.sha256(b'next-schedules').hexdigest()[:32]
_scan_failed = False
_checkpoint_failed = False


def needs_review():
    return _scan_failed or _checkpoint_failed


def _checkpoint():
    from app.bootstrap.operations import _directory
    return _directory / 'schedule-state'


def capture(jobs):
    from app.bootstrap.execution import execute_py
    return {job.id: dict(next=str(business_time(job.next_run_time)),
                         revision=(job.kwargs.get('limits') or {}).get('_schedule_revision', 0),
                         entry=job.args[0])
            for job in jobs if job.func is execute_py and job.next_run_time}


def save(plans):
    token = _cipher('schedule-state').encrypt(json.dumps(plans).encode()).decode()
    recovery_files.write_json(_checkpoint(), _KEY, {'token': token})


def previous():
    try:
        with recovery_files.open_shared_read(_checkpoint() / (_KEY + '.json')) as stream:
            token = json.load(stream)['token']
        return json.loads(_cipher('schedule-state').decrypt(token.encode()))
    except FileNotFoundError:
        return {}


def firings(spec, first, until):
    trigger = build_scheduler_trigger(spec['trigger'], spec['schedule_rules'])
    lower = until - _WINDOW
    current = BUSINESS_TZ.localize(first)
    if first < lower:
        if spec['trigger'] == 'interval':
            trigger.start_date = current
        current = trigger.get_next_fire_time(None, BUSINESS_TZ.localize(lower))
    # The schedule editor allows at most one firing per minute.
    for _ in range(7 * 1440 + 1):
        if current is None or not lower <= business_time(current) < until:
            return
        yield business_time(current)
        current = trigger.get_next_fire_time(current, current)
    raise ValueError('停机检查超出每分钟一次的计划上限。')


def _request_id(pid, planned):
    return schedule_spool.identifier({'args': [None, pid], 'planned': str(planned)})


def _check(db, pid, policy, planned):
    row = db.execute("SELECT payload FROM settings WHERE key='maintenance'").fetchone()
    maintenance = json.loads(row[0]) if row else {}
    if maintenance.get('enabled') or (maintenance.get('updated_at') or '') >= str(planned):
        return False
    row = db.execute('SELECT payload FROM settings WHERE key=?', ('task:' + pid,)).fetchone()
    revision = json.loads(row[0])['revision'] if row else 0
    return revision == policy['revision'] and (policy.get('updated_at') or '') <= str(planned)


def _insert(db, pid, planned, info, policy, dispatch, actor, delay):
    from app.bootstrap.execution_requests import _full
    identifier = _request_id(pid, planned)
    if (db.execute('SELECT 1 FROM work_requests WHERE id=?', (identifier,)).fetchone()
            or db.execute('SELECT 1 FROM receipts WHERE actor=? AND key=?', ('scheduler', identifier)).fetchone()
            or (schedule_spool.directory() / (identifier[-32:] + '.json')).exists()
            or _full(db, pid, dispatch)):
        return None
    now = business_now()
    due = now + dt.timedelta(seconds=delay)
    expiry = due + dt.timedelta(seconds=dispatch['max_wait_seconds'])
    context = dict(info, scheduled_time=str(planned), business_date=str(planned)[:10], source='backfill',
                   parameters=policy['parameters'], actor=actor)
    db.execute("INSERT INTO work_requests(id,pid,kind,status,payload,created_at,due_at,expires_at,message) "
               "VALUES(?,?,'backfill','pending',?,?,?,?,?)",
               (identifier, pid, json.dumps(context), str(now), str(due), str(expiry), '停机补跑，原计划 ' + str(planned)))
    return identifier


def reconcile(spec, plan, until, budget, *, spooled=None):
    """One summary per task and outage. Compute candidates outside the admission lock."""
    pid = spec['pid']
    if (not spec.get('start_enabled') or spec.get('error') or spec.get('main_file_error')
            or (spec.get('config_record') or {}).get('version', 0) != plan['revision']
            or str(spec.get('main_file_path')) != plan['entry']):
        return 0
    first = dt.datetime.fromisoformat(plan['next'])
    if first >= until:
        return 0
    key = 'gap_' + _request_id(pid, first)
    with admission.store() as db:
        seen = {row[0] for row in db.execute("SELECT id FROM work_requests WHERE pid=? AND created_at>=?",
                                            (pid, str(until - _WINDOW)))}
    if key in seen:
        return 0
    if spooled is None:
        spooled = set(recovery_files.recovery_ids(schedule_spool.directory(), None))
    missing = []
    for planned in firings(spec, first, until):
        identifier = _request_id(pid, planned)
        if identifier not in seen and identifier[-32:] not in spooled:
            missing.append(planned)
    if not missing:
        return 0
    policy = load('task', pid)
    dispatch = load('dispatch')
    mode = policy['missed_policy']
    version = spec.get('task_release')
    info = dict(downtime=mode, schedule_revision=plan['revision'], policy_revision=policy['revision'],
                version=version, missed_count=len(missing), scheduled_time=str(missing[-1]))
    count = 0
    with admission.store() as db:
        db.execute('BEGIN')
        if db.execute('SELECT 1 FROM work_requests WHERE id=?', (key,)).fetchone():
            return 0
        allowed = version and policy['idempotent'] and _check(db, pid, policy, missing[0])
        if allowed and mode in ('latest', 'daily'):
            by_day = {value.date(): value for value in missing}
            limit = min(budget, 1 if mode == 'latest' else policy['missed_limit'])
            candidates = list(by_day.values())[-limit:] if limit else []
            for planned in candidates:
                if _insert(db, pid, planned, info, policy, dispatch, 'scheduler', count * 2):
                    count += 1
        info['confirmable'] = bool(mode == 'confirm' and allowed)
        message = f'停机期间错过 {len(missing)} 次，最近计划 {missing[-1]}。'
        if count:
            message += f'已提交 {count} 次补跑。'
        elif info['confirmable']:
            message += '请在任务运行策略中确认是否补跑最近一次。'
        else:
            message += '仅记录，未自动补跑。'
        now = str(business_now())
        db.execute("INSERT INTO work_requests(id,pid,kind,status,payload,created_at,due_at,expires_at,message) "
                   "VALUES(?,?,'missed','expired',?,?,?,?,?)",
                   (key, pid, json.dumps(info), now, str(missing[-1]), now, message))
    return count


def check_maintenance(planned):
    state = admission.maintenance(fresh=True)
    if state['enabled'] or (state.get('updated_at') or '') >= planned:
        raise admission.PlanCancelled('停机补跑已跨过维护切换，取消旧请求。')


def verify(spec, info, policy):
    from app.bootstrap.global_vars import ignores
    if (not spec or spec['pid'] in ignores or not spec.get('start_enabled') or not policy['idempotent']
            or policy['revision'] != info['policy_revision'] or policy['missed_policy'] != info['downtime']
            or (spec.get('config_record') or {}).get('version') != info['schedule_revision']
            or spec.get('task_release') != info['version']):
        raise admission.PlanCancelled('停机补跑的任务、版本或运行策略已改变，已取消。')


def confirm(pid, key, actor):
    from app.bootstrap.task_loader import get_task_spec
    if not isinstance(key, str) or not key.startswith('gap_schedule_'):
        raise ValueError('停机记录编号无效。')
    spec = get_task_spec(pid)
    policy, dispatch = load('task', pid), load('dispatch')
    with admission.store() as db:
        db.execute('BEGIN')
        row = db.execute("SELECT payload,status FROM work_requests WHERE id=? AND pid=? AND kind='missed'",
                         (key, pid)).fetchone()
        if not row:
            raise ValueError('未找到停机记录。')
        info = json.loads(row[0])
        if not info.get('confirmable') or info['downtime'] != 'confirm':
            raise ValueError('此计划未开启人工确认补跑或未声明幂等。')
        planned = dt.datetime.fromisoformat(info['scheduled_time'])
        if row[1] == 'reviewed':
            return _request_id(pid, planned)
        try:
            verify(spec, info, policy)
        except admission.PlanCancelled as exc:
            raise ValueError(str(exc)) from None
        if row[1] != 'expired' or planned < business_now() - _WINDOW or not _check(db, pid, policy, planned):
            raise ValueError('维护状态、计划期限或策略已变化，请核对后处理。')
        result = _insert(db, pid, planned, info, policy, dispatch, actor, 0)
        if not result:
            raise ValueError('已有计划凭据或队列已满，未重复提交。')
        db.execute("UPDATE work_requests SET status='reviewed',message=? WHERE id=?",
                   ('已确认补跑最近计划 ' + str(planned), key))
        return result


def monitor(until):
    global _scan_failed, _checkpoint_failed
    from app.extensions import scheduler
    from app.bootstrap.task_loader import discover_task_specs
    from app.bootstrap.core import _should_process_in_dev
    try:
        plans = previous()
    except Exception:
        logger.exception('Invalid schedule checkpoint, no automatic catch-up')
        _scan_failed = True
        plans = {}
    budget = _MAX_AUTO
    last = None
    attempts = {}
    while True:
        try:
            if plans:
                specs = {item['pid']: item for item in discover_task_specs(max_age=30)}
                spooled = set(recovery_files.recovery_ids(schedule_spool.directory(), None))
                for pid, plan in list(plans.items())[:25]:
                    try:
                        if pid in specs and _should_process_in_dev(pid):
                            budget -= reconcile(specs[pid], plan, until, budget, spooled=spooled)
                    except Exception:
                        logger.exception('Cannot reconcile previous schedule for %s', pid)
                        attempts[pid] = attempts.get(pid, 0) + 1
                        if attempts[pid] < 3:
                            plans[pid] = plans.pop(pid)
                            continue
                        _scan_failed = True
                    del plans[pid]
            if not plans:
                current = capture(scheduler.get_jobs())
                if current != last:
                    save(current)
                    last = current
                _checkpoint_failed = False
        except Exception:
            _checkpoint_failed = True
            logger.exception('Schedule checkpoint or downtime reconciliation deferred')
        time.sleep(1 if plans else 5)


def start(until):
    global _scan_failed
    try:
        threading.Thread(target=monitor, args=(until,), name='wfs-downtime', daemon=True).start()
    except RuntimeError:
        _scan_failed = True
        logger.exception('Downtime monitor unavailable')
