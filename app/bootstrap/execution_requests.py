"""Explicit, durable execution requests; ambiguous dispatch is never replayed."""
import datetime as dt
from contextlib import nullcontext
import hashlib
import json
import logging
import threading
import time
import uuid
from app.bootstrap import admission
from app.bootstrap.operational_policy import load, parameters
from app.bootstrap.timebase import business_now
from app.bootstrap.runtime_metrics import capacity_event
logger = logging.getLogger(__name__)
_started = False
_dispatch_lock = threading.Lock()
_next_queue_prune = 0.0

def snapshot(pid=None):
    with admission.store() as db:
        rows = db.execute('SELECT id,pid,kind,status,payload,created_at,due_at,run_id,message,expires_at FROM work_requests ' + ('WHERE pid=? ' if pid else '') + 'ORDER BY created_at DESC LIMIT 100', (pid,) if pid else ()).fetchall()
    return [dict(zip(('id', 'pid', 'kind', 'status', 'context', 'created_at', 'due_at', 'run_id', 'message', 'expires_at'), r)) for r in rows]

def enqueue(pid, kind, context, actor, identifier=None, delay=0):
    """先持久化请求及到期时间；入队成功不等同于业务进程已经启动。"""
    policy = load('task', pid)
    if kind not in ('trial', 'backfill', 'manual', 'retry', 'replay'):
        raise ValueError('执行类型无效。')
    if kind in ('backfill', 'retry', 'replay') and (not policy['idempotent']):
        raise ValueError('此任务未声明可安全重复执行，不能重试或补跑。')
    if kind != 'retry' and admission.maintenance()['enabled']:
        raise RuntimeError('维护期间不能提交新的执行请求。')
    context = dict(context)
    context['parameters'] = parameters(context.get('parameters', policy['parameters']))
    context.update(source='trial' if kind == 'replay' and 'test_connections' in context else kind, actor=actor)
    if kind == 'backfill':
        try:
            day = dt.date.fromisoformat(context.get('business_date', ''))
        except (ValueError, TypeError):
            raise ValueError('请提供 YYYY-MM-DD 业务日期。') from None
        if day > business_now().date():
            raise ValueError('补跑日期不能在未来。')
    identifier = identifier or uuid.uuid4().hex
    if not isinstance(identifier, str) or not identifier or len(identifier) > 100:
        raise ValueError('请求编号无效。')
    now = business_now()
    dispatch_policy = load('dispatch')
    with admission.store() as db:
        encoded = json.dumps(context, ensure_ascii=False)
        db.execute('BEGIN')
        existing = db.execute('SELECT pid,kind,payload FROM work_requests WHERE id=?', (identifier,)).fetchone()
        if existing:
            if existing != (pid, kind, encoded):
                raise RuntimeError('请求编号已被其他内容使用。')
            return identifier
        from app.bootstrap.receipt_retention import EXPIRED_MESSAGE, retired
        if retired(db, actor, identifier):
            raise RuntimeError(EXPIRED_MESSAGE)
        if _full(db, pid, dispatch_policy):
            raise ValueError('执行队列已满，请处理积压后重试。')
        due = now + dt.timedelta(seconds=delay)
        db.execute('INSERT INTO work_requests(id,pid,kind,status,payload,created_at,due_at,expires_at) VALUES(?,?,?,?,?,?,?,?)', (identifier, pid, kind, 'pending', encoded, str(now), str(due), str(due + dt.timedelta(seconds=dispatch_policy['max_wait_seconds']))))
    return identifier


def replay_context(run_id):
    from app.bootstrap.operations import read_run, TERMINAL
    from app.bootstrap.task_packages import task
    record = read_run(run_id)
    if record['status'] not in TERMINAL or not record.get('start_time'):
        raise ValueError('请选择已结束且实际启动过的执行。')
    pid = record['pid']
    if task(pid).get('deleted_at') or not load('task', pid)['idempotent']:
        raise ValueError('任务已删除或未声明可安全重复执行。')
    code = record.get('code_version') or {}
    if not all(code.get(key) for key in ('task_release', 'entry', 'entry_sha256')) or 'parameters' not in record:
        raise ValueError('此执行没有完整的历史版本或参数记录。')
    context = {
        'replay_of': run_id,
        'version': code['task_release'],
        'entry': code['entry'],
        'entry_sha256': code['entry_sha256'],
        'parameters': parameters(record['parameters']),
        'business_date': record.get('business_date') or '',
        'original_source': record.get('original_source') or record['source'],
    }
    if record['source'] == 'trial':
        if 'test_connections' not in record:
            raise ValueError('此试运行没有记录原测试连接映射。')
        context['test_connections'] = record['test_connections']
    if context.get('test_connections'):
        from app.bootstrap.connection_settings import business_profile
        for identifier in context['test_connections'].values():
            profile = business_profile(identifier)
            if not profile or not profile.get('enabled', True):
                raise ValueError('原测试连接不可用：' + identifier)
    historical_invocation(pid, context)
    return dict(pid=pid, **context)


def historical_invocation(pid, context):
    from app.bootstrap.task_loader import resolve_main_file
    from app.bootstrap.task_packages import release, release_dir
    version = context['version']
    data = release(pid, version)
    root = release_dir(pid, version)
    if data['status'] not in ('ready', 'applied'):
        raise ValueError('历史版本未就绪或已经清理。')
    try:
        entry = resolve_main_file(root / 'code', context['entry'])
        python = root / data['python']
        with entry.open('rb') as stream:
            checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
    except OSError as exc:
        raise ValueError('历史版本文件不可读取。') from exc
    if not python.is_file() or checksum != context['entry_sha256']:
        raise ValueError('历史入口或运行环境不可用，或入口校验值已变化。')
    return entry, python

def retry_result(record):
    if record['status'] != 'failed' or record.get('source') == 'trial' or record.get('replay_of'):
        return
    policy = load('task', record['pid'])
    attempt = int(record.get('retry_attempt', 0))
    if record['status'] != 'failed' or record.get('source') == 'trial' or (not policy['idempotent']) or (not policy['retry_enabled']) or (attempt >= policy['retry_limit']) or (not record.get('code_version', {}).get('task_release')):
        return
    # 同一次失败只能生成一个后继重试；指数延迟避免持续失败的任务挤占队列。
    key = 'retry_' + record['run_id']
    with admission.store() as db:
        if db.execute('SELECT 1 FROM work_requests WHERE id=?', (key,)).fetchone():
            return
    enqueue(record['pid'], 'retry', dict(version=record['code_version']['task_release'], retry_of=record['run_id'], retry_attempt=attempt + 1, business_date=record.get('business_date', ''), parameters=record.get('parameters', policy['parameters'])), 'automatic-retry', identifier=key, delay=policy['retry_delay'] * 2 ** attempt)

def _full(db, pid, policy):
    # A tracked synchronous submission occupies no waiting-queue slot.
    waiting = " WHERE status IN ('pending','dispatching') AND kind<>'direct'"
    count = db.execute('SELECT COUNT(*) FROM work_requests' + waiting).fetchone()[0]
    task_count = db.execute('SELECT COUNT(*) FROM work_requests' + waiting + ' AND pid=?', (pid,)).fetchone()[0]
    return count >= policy['max_pending'] or task_count >= policy['max_pending_per_task']

def enqueue_scheduled(job, planned):
    """Persist one automatic firing, with bounded backlog and deterministic identity."""
    from app.bootstrap.timebase import business_time
    from app.bootstrap.task_packages import storage_root
    from pathlib import Path
    pid = job.args[1]
    planned = business_time(planned)
    # 任务与计划时刻共同确定身份，重收同一次计划不会产生第二个请求。
    identifier = 'schedule_' + hashlib.sha256((pid + '|' + str(planned)).encode()).hexdigest()
    policy = load('dispatch')
    task_policy = load('task', pid)
    window = policy['max_wait_seconds']
    if job.misfire_grace_time is not None:
        window = min(window, job.misfire_grace_time)
    expiry = planned + dt.timedelta(seconds=window)
    stagger = task_policy['stagger_seconds']
    # 稳定偏移让任务跨重启保持错峰；不使用每次变化的随机数。
    offset = int(hashlib.sha256(pid.encode()).hexdigest(), 16) % (stagger + 1) if stagger else 0
    due = planned + dt.timedelta(seconds=offset)
    now = business_now()
    version = ''
    try:
        parts = Path(job.args[0]).resolve().relative_to(storage_root().resolve()).parts
        if len(parts) >= 5 and parts[1] == 'releases' and (parts[3] == 'code'):
            version = parts[2]
    except ValueError:
        pass
    context = dict(source='scheduled', actor='scheduler', scheduled_time=str(planned), version=version, schedule_revision=(job.kwargs.get('limits') or {}).get('_schedule_revision', 0), parameters=task_policy['parameters'], scheduled_args=list(job.args), scheduled_limits=job.kwargs.get('limits') or {})
    # APScheduler calls this while holding its job-store lock. Serialize with
    # set_maintenance in the same admission-store transaction, so this thread
    # never waits for a process lock held by a caller of scheduler.add_job().
    with admission.store() as db:
        db.execute('BEGIN')
        if db.execute('SELECT 1 FROM work_requests WHERE id=?', (identifier,)).fetchone():
            return identifier
        maintenance = db.execute("SELECT payload FROM settings WHERE key='maintenance'").fetchone()
        status, message = ('pending', '等待错峰时间。' if offset else '等待执行名额。')
        if now >= expiry:
            status, message = ('expired', '错过允许启动的时间，未执行。')
        elif due >= expiry:
            status, message = ('rejected', '错峰偏移超过允许启动窗口，请调整任务错峰设置。')
        elif maintenance and json.loads(maintenance[0])['enabled']:
            status, message = ('cancelled', '维护期间的自动计划不补跑。')
        elif _full(db, pid, policy):
            status, message = ('rejected', '执行队列已满，此次计划未接收；请核对业务是否需要补跑。')
        db.execute('INSERT INTO work_requests(id,pid,kind,status,payload,created_at,due_at,expires_at,message) VALUES(?,?,?,?,?,?,?,?,?)', (identifier, pid, 'scheduled', status, json.dumps(context, ensure_ascii=False), str(now), str(due), str(expiry), message))
    capacity_event('planned', business_at=planned)
    if status == 'expired':
        capacity_event('expired', business_at=now)
    if status != 'pending':
        logger.warning('scheduled request %s %s: %s', identifier, status, message)
    return identifier

def dispatch(recover=False):
    if not _dispatch_lock.acquire(blocking=False):
        return
    try:
        _dispatch(recover)
    finally:
        _dispatch_lock.release()

def _dispatch(recover=False):
    global _next_queue_prune
    from app.bootstrap import dispatch_control
    now = business_now()
    interrupted = []
    # A direct HTTP call may arrive while the scheduler's first pass is starting.
    # Only persisted dispatches from a prior process need recovery.
    with admission.lock if recover else nullcontext(), admission.store() as db:
        # The admission store serializes writers. Count and transition the same
        # rows in one transaction, independent of ODBC UPDATE rowcount support.
        db.execute('BEGIN')
        if recover:
            # dispatching 可能已经启动业务，重启后只能标为待核对，不能重放。
            interrupted = db.execute("SELECT id FROM work_requests WHERE status='dispatching' ORDER BY created_at LIMIT 25").fetchall()
            db.execute("UPDATE work_requests SET status='unknown',message='重启前派发未确认；请核对执行记录，不会自动重放。' WHERE status='dispatching'")
        expiry_filter = " WHERE status='pending' AND LENGTH(expires_at)>0 AND expires_at<=?"
        expiring = dict(db.execute('SELECT kind,COUNT(*) FROM work_requests' + expiry_filter + ' GROUP BY kind',
                                   (str(now),)).fetchall())
        if expiring:
            db.execute("UPDATE work_requests SET status='expired',message='已超过允许启动的时间，未派发；请核对业务是否需要补跑。'" + expiry_filter, (str(now),))
        prune = time.monotonic() >= _next_queue_prune
        if prune:
            db.execute("DELETE FROM work_requests WHERE id IN (SELECT id FROM work_requests WHERE status IN ('accepted','expired','rejected','cancelled','reviewed') AND created_at<? LIMIT 1000)", (str(now - dt.timedelta(days=7)),))
    if prune:
        _next_queue_prune = time.monotonic() + 60
    if expiring.get('scheduled'):
        capacity_event('expired', business_at=now, count=expiring['scheduled'])
    for (identifier,) in interrupted:
        from app.bootstrap.dispatch_reconciliation import reconcile
        try:
            reconcile(identifier, 'scheduler')
        except Exception:
            logger.exception('interrupted dispatch retained for manual review: %s', identifier)
    if admission.maintenance()['enabled'] or dispatch_control.reason(include_interval=False):
        return
    budget = dispatch_control.available_slots()
    if not budget:
        return
    with admission.store() as db:
        rows = db.execute("SELECT id,pid,kind,payload,expires_at,created_at FROM work_requests WHERE status='pending' AND due_at<=? ORDER BY due_at,created_at,id LIMIT 100", (str(now),)).fetchall()
    dispatched = 0
    # Keep bounded look-ahead for task/group fairness, but only dispatch the
    # available capacity. Global saturation must not rewrite every waiting row.
    for identifier, pid, kind, raw, expiry, created in rows:
        if dispatched >= budget or not dispatch_control.available_slots() or dispatch_control.reason(include_interval=False):
            break
        context = json.loads(raw)
        if expiry and str(business_now()) >= expiry:
            continue
        with admission.store() as db:
            # 条件更新是领取请求的边界；状态已被取消或领取时跳过。
            cursor = db.execute("UPDATE work_requests SET status='dispatching',message=NULL WHERE id=? AND status='pending'", (identifier,))
            if not cursor.rowcount:
                continue
        try:
            if kind == 'retry':
                policy = load('task', pid)
                if not policy['retry_enabled'] or not policy['idempotent'] or context['retry_attempt'] > policy['retry_limit']:
                    raise ValueError('重试策略已停用或改变。')
            from app.bootstrap.core import call_task_once
            result = admission.manual_request(context['actor'], pid, identifier, lambda: call_task_once(pid, actor=context['actor'], context={**context, 'request_id': identifier, 'expires_at': expiry}))
            status, run_id, message = ('accepted', result['run_id'], None)
            dispatched += 1
            from app.bootstrap.runtime_metrics import record_delay
            record_delay('queue:dispatch_wait', created, business_now())
        except (admission.CapacityUnavailable, admission.MaintenanceClosed) as exc:
            # 明确未获准启动才退回 pending；稍后重试并继续寻找未受组配额阻挡的任务。
            with admission.store() as db:
                db.execute("UPDATE work_requests SET status='pending',due_at=?,message=? WHERE id=?", (str(business_now() + dt.timedelta(seconds=1)), str(exc).replace('本次调度跳过', '等待名额').replace('本次计划跳过', '等待名额'), identifier))
            if isinstance(exc, admission.MaintenanceClosed) or not dispatch_control.available_slots():
                break
            continue
        except admission.PlanCancelled as exc:
            status, run_id, message = ('cancelled', None, str(exc)[:500])
        except Exception as exc:
            status, run_id, message = ('unknown', None, str(exc)[:500])
        with admission.store() as db:
            db.execute('UPDATE work_requests SET status=?,run_id=?,message=? WHERE id=?', (status, run_id, message, identifier))

def queue_status(status='', query='', page=1, include_names=False):
    from app.bootstrap import dispatch_control
    valid = {'pending', 'dispatching', 'accepted', 'expired', 'rejected', 'unknown', 'reviewed', 'cancelled'}
    if status and status not in valid:
        raise ValueError('未知队列状态。')
    if not isinstance(query, str) or len(query) > 200:
        raise ValueError('搜索条件过长。')
    if type(page) is not int or not 1 <= page <= 100000:
        raise ValueError('队列页码无效。')
    names = {}
    if include_names or query:
        from app.bootstrap.task_loader import discover_task_specs
        names = {s['pid']: s.get('task_name') or s['pid'] for s in discover_task_specs()}
    clauses = []
    params = []
    if status:
        clauses.append('status=?')
        params.append(status)
    if query:
        matches = [pid for pid, name in names.items() if query.casefold() in name.casefold()]
        clauses.append('(POSITION(LOWER(?) IN LOWER(pid))>0'+(' OR pid IN ('+','.join('?' for _ in matches)+')' if matches else '')+')')
        params.extend((query,*matches))
    where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
    now = business_now()
    size = 25 if include_names else 100
    with admission.store() as db:
        counts = dict(db.execute("SELECT status,COUNT(*) FROM work_requests WHERE status IN ('pending','dispatching','unknown') OR created_at>=? GROUP BY status", (str(now - dt.timedelta(hours=24)),)))
        oldest = db.execute("SELECT MIN(created_at) FROM work_requests WHERE status='pending'").fetchone()[0]
        total = db.execute('SELECT COUNT(*) FROM work_requests' + where, params).fetchone()[0]
        page = min(page, max(1, (total + size - 1) // size))
        rows = db.execute('SELECT id,pid,kind,status,created_at,due_at,expires_at,message,run_id FROM work_requests' + where + " ORDER BY CASE WHEN status='pending' THEN 0 WHEN status IN ('expired','rejected','unknown') THEN 1 ELSE 2 END,created_at DESC,id LIMIT ? OFFSET ?", (*params, size, (page - 1) * size)).fetchall()
    items = [dict(zip(('id', 'pid', 'kind', 'status', 'created_at', 'due_at', 'expires_at', 'message', 'run_id'), row)) for row in rows]
    for item in items:
        item['task_name'] = names.get(item['pid'], item['pid'])
        item['wait_seconds'] = max(0, int((now - dt.datetime.fromisoformat(item['created_at'])).total_seconds())) if item['status'] == 'pending' else None
    return dict(dispatch_control.snapshot(), counts=counts, items=items, total=total, page=page, page_size=size, oldest_wait_seconds=max(0, int((now - dt.datetime.fromisoformat(oldest)).total_seconds())) if oldest else 0)

def cancel(identifier):
    with admission.store() as db:
        result = db.execute("UPDATE work_requests SET status='cancelled' WHERE id=? AND status='pending'", (identifier,))
        if not result.rowcount:
            raise RuntimeError('请求已派发或状态改变，不能取消。')

def start():
    global _started
    if _started:
        return
    _started = True

    def loop():
        recover = True
        while True:
            try:
                from app.bootstrap.dispatch_control import sample
                sample()
                dispatch(recover)
                recover = False
            except Exception:
                logger.exception('execution request dispatch unavailable')
            time.sleep(1)
    threading.Thread(target=loop, name='wfs-execution-requests', daemon=True).start()
