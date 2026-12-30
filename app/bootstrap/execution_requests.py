"""Explicit, durable execution requests; ambiguous dispatch is never replayed."""
import datetime as dt
from contextlib import nullcontext
import hashlib
import json
import logging
import threading
import time
import uuid

from app.bootstrap import admission, coordination, schedule_spool
from app.bootstrap.dispatch_spec import TaskInvocation, dispatch_group
from app.bootstrap.invocation_resolver import historical_invocation, release_invocation, scheduled_invocation
from app.bootstrap.operational_policy import load
from app.bootstrap.timebase import business_now
from app.bootstrap.runtime_metrics import capacity_event
from app.shared.errors import CapacityUnavailable, MaintenanceClosed, PlanCancelled
from app.shared.parameters import parameters

logger = logging.getLogger(__name__)
_started = False
_dispatch_lock = threading.Lock()
_dispatch_failed = False
_next_queue_prune = 0.0
_wakeup = threading.Event()
_MIN_DISPATCH_INTERVAL = 0.1


def wake():
    """Coalesce local notifications. Cross-process submissions rely on the 1s tick."""
    _wakeup.set()


def snapshot(pid=None):
    with admission.store() as db:
        rows = db.execute('SELECT id,pid,kind,status,payload,created_at,due_at,run_id,message,expires_at FROM work_requests ' + ('WHERE pid=? ' if pid else '') + 'ORDER BY created_at DESC LIMIT 100', (pid,) if pid else ()).fetchall()
    items = [dict(zip(('id', 'pid', 'kind', 'status', 'context', 'created_at', 'due_at', 'run_id', 'message', 'expires_at'), r)) for r in rows]
    for item in items:
        if item['status'] == 'expired':
            item['exit_cause'] = 'downtime' if item['kind'] == 'missed' else 'queue_timeout'
        if item['kind'] == 'missed' and item['status'] == 'expired':
            item['confirmable'] = json.loads(item['context']).get('confirmable', False)
    return items

def enqueue(pid, kind, context, actor, identifier=None, delay=0):
    """先持久化请求及到期时间；入队成功不等同于业务进程已经启动。"""
    policy = load('task', pid)
    if kind not in ('trial', 'backfill', 'manual', 'retry'):
        raise ValueError('执行类型无效。')
    if kind in ('backfill', 'retry') and not policy['idempotent']:
        raise ValueError('此任务未声明可安全重复执行，不能重试或补跑。')
    if kind != 'retry' and admission.maintenance()['enabled']:
        raise RuntimeError('维护期间不能提交新的执行请求。')
    context = dict(context)
    context['parameters'] = parameters(context.get('parameters', policy['parameters']))
    context.update(source=kind, actor=actor)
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
    with admission.store(write_scope='queue') as db:
        encoded = json.dumps(context, ensure_ascii=False)
        db.execute('BEGIN')
        existing = db.execute('SELECT pid,kind,payload FROM work_requests WHERE id=?', (identifier,)).fetchone()
        if existing:
            # An HTTP retry must keep the original server-selected entry, including
            # receipts written before it was recorded independently of the version.
            if existing[2] != encoded and kind in ('manual', 'trial', 'backfill'):
                previous = json.loads(existing[2])
                if 'entry' in previous:
                    context['entry'] = previous['entry']
                else:
                    context.pop('entry', None)
                encoded = json.dumps(context, ensure_ascii=False)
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
    if due <= now:
        wake()
    return identifier


def retry_result(record):
    if (record['status'] != 'failed' or record.get('source') == 'trial' or record.get('replay_of')
            or record.get('exit_cause', 'script_error') != 'script_error'
            or not (record.get('code_version') or {}).get('task_release')):
        return
    policy = load('task', record['pid'])
    attempt = int(record.get('retry_attempt', 0))
    if not policy['idempotent'] or not policy['retry_enabled'] or attempt >= policy['retry_limit']:
        return
    # 同一次失败只能生成一个后继重试；指数延迟避免持续失败的任务挤占队列。
    key = 'retry_' + record['run_id']
    with admission.store() as db:
        if db.execute('SELECT 1 FROM work_requests WHERE id=?', (key,)).fetchone():
            return
    code = record['code_version']
    context = dict(version=code['task_release'], retry_of=record['run_id'], retry_attempt=attempt + 1,
                   business_date=record.get('business_date', ''), parameters=record.get('parameters', policy['parameters']))
    if code.get('entry'):
        context['entry'] = code['entry']
    enqueue(record['pid'], 'retry', context, 'automatic-retry', identifier=key, delay=policy['retry_delay'] * 2 ** attempt)

def _full(db, pid, policy, replacing=0):
    # A tracked synchronous submission occupies no waiting-queue slot.
    count, task_count = db.execute("""
        SELECT COUNT(*), COUNT(CASE WHEN pid=? THEN 1 END)
        FROM work_requests
        WHERE status IN ('pending','dispatching') AND kind<>'direct'
    """, (pid,)).fetchone()
    return count - replacing >= policy['max_pending'] or task_count - replacing >= policy['max_pending_per_task']


def _merge_candidates(db, pid, context, now):
    """Caller holds the admission transaction. Compare original, not retry-adjusted, due times."""
    row = db.execute('SELECT payload FROM settings WHERE key=?', ('task:' + pid,)).fetchone()
    current = json.loads(row[0]) if row else {}
    if not current.get('merge_pending') or current.get('revision') != context['merge_revision']:
        return []
    result = []
    rows = db.execute("SELECT id,payload FROM work_requests WHERE pid=? AND kind='scheduled' "
                      "AND status='pending' AND expires_at>?", (pid, str(now)))
    for key, raw in rows:
        other = json.loads(raw)
        if other.get('merge_key') == context['merge_key'] and other['merge_after'] <= str(now):
            result.append((other['scheduled_time'], key))
    return result


def _merge_notice(planned):
    return '已合并到同一任务的较新计划 ' + planned + '，本次不再执行。'


def _mark_merged(db, rows, planned):
    # Keep the number of round trips small while holding the admission lock.
    for offset in range(0, len(rows), 100):
        keys = [key for _, key in rows[offset:offset+100]]
        marks = ','.join('?' for _ in keys)
        db.execute("UPDATE work_requests SET status='merged',message=? "
                   f"WHERE status='pending' AND kind='scheduled' AND id IN ({marks})",
                   (_merge_notice(planned), *keys))


def _claim(db, identifier, pid, kind, context):
    if kind == 'scheduled' and context.get('merge_key'):
        # Staggered requests may only supersede earlier ones once eligible.
        db.execute('BEGIN')
        candidates = _merge_candidates(db, pid, context, business_now())
        if len(candidates) > 1:
            latest = max(candidates)
            _mark_merged(db, [row for row in candidates if row != latest], latest[0])
    return db.execute("UPDATE work_requests SET status='dispatching',message=NULL "
                      "WHERE id=? AND status='pending'", (identifier,)).rowcount

def enqueue_scheduled(job, planned):
    """Persist one automatic firing, with bounded backlog and deterministic identity."""
    from app.bootstrap.timebase import business_time
    item = dict(args=list(job.args), limits=job.kwargs.get('limits') or {},
                planned=str(business_time(planned)), grace=job.misfire_grace_time)
    return schedule_spool.submit(item, _persist_scheduled)


def _unverified_policy(db, pid, planned, policy):
    # The first read failed. Never substitute settings changed after the firing.
    row = db.execute('SELECT payload FROM settings WHERE key=?', ('task:' + pid,)).fetchone()
    stored = json.loads(row[0]) if row else {}
    if stored.get('revision', 0) != policy['revision']:
        return True
    return bool(stored and (not stored.get('updated_at') or stored['updated_at'] > planned))


def _newer_dispatch(db, pid, planned):
    # Only on recovery. Older installations may already have dispatched a later firing.
    for raw, status in db.execute(
            "SELECT payload,status FROM work_requests WHERE pid=? AND kind='scheduled' "
            "AND status IN ('accepted','dispatching','unknown','reviewed') AND created_at>=?",
            (pid, planned)):
        other = json.loads(raw)
        if other.get('scheduled_time', '') > planned:
            return other, status
    return None


def _persist_scheduled(item, *, recovering):
    from app.bootstrap.release_files import storage_root
    from pathlib import Path
    args, limits = item['args'], item['limits']
    invocation = TaskInvocation.from_args(args)
    pid = invocation.pid
    planned = dt.datetime.fromisoformat(item['planned'])
    identifier = schedule_spool.identifier(item)
    policy = load('dispatch')
    unresolved = recovering and 'window' not in item
    if unresolved:
        # A failed verification must not turn reconstructed values into a saved snapshot.
        item = dict(item)
    if 'window' not in item:
        task_policy = load('task', pid)
        window = policy['max_wait_seconds']
        if item['grace'] is not None:
            window = min(window, item['grace'])
        item.update(window=window, stagger=task_policy['stagger_seconds'], parameters=task_policy['parameters'])
        if task_policy.get('merge_pending'):
            item['merge_revision'] = task_policy['revision']
    expiry = planned + dt.timedelta(seconds=min(item['window'], policy['max_wait_seconds']))
    stagger = item['stagger']
    offset = int(hashlib.sha256(pid.encode()).hexdigest(), 16) % (stagger + 1) if stagger else 0
    due = planned + dt.timedelta(seconds=offset)
    version = ''
    try:
        parts = Path(invocation.main_file_path).resolve().relative_to(storage_root().resolve()).parts
        if len(parts) >= 5 and parts[1] == 'releases' and (parts[3] == 'code'):
            version = parts[2]
    except ValueError:
        pass
    context = dict(source='scheduled', actor='scheduler', scheduled_time=str(planned), version=version,
                   schedule_revision=limits.get('_schedule_revision', 0), parameters=item['parameters'],
                   scheduled_args=args, scheduled_limits=limits)
    if 'merge_revision' in item:
        # Different days, releases, arguments, limits or policy revisions never replace one another.
        identity = dict(context, scheduled_time=str(planned.date()), merge_revision=item['merge_revision'])
        context.update(merge_revision=item['merge_revision'], merge_after=str(due),
                       merge_key=hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest())
    # Dual-write after computing the existing merge identity. Rollback readers
    # still see the exact same scheduled_args, limits, entry and version.
    if len(args) == 9:
        context['invocation'] = invocation.snapshot(version)
    if version:
        # Keep the merge identity compatible with snapshots from before the
        # upgrade. It already includes the absolute scheduled path.
        context['entry'] = '/'.join(parts[4:])
    # APScheduler calls this while holding its job-store lock. Serialize with
    # set_maintenance in the same admission-store transaction, so this thread
    # never waits for a process lock held by a caller of scheduler.add_job().
    with admission.store() as db:
        db.execute('BEGIN')
        # Both keys are unique. Read them together under the admission lock,
        # and skip the queue scan for duplicates and terminal decisions.
        existing, maintenance = db.execute("""
            SELECT (SELECT 1 FROM work_requests WHERE id=?),
                   (SELECT payload FROM settings WHERE key='maintenance')
        """, (identifier,)).fetchone()
        if existing is not None:
            return identifier
        now = business_now()
        maintenance = json.loads(maintenance) if maintenance else {}
        status, message = ('pending', '等待错峰时间。' if offset else '等待执行名额。')
        if now >= expiry:
            status, message = ('expired', '错过允许启动的时间，未执行。')
        elif due >= expiry:
            status, message = ('rejected', '错峰偏移超过允许启动窗口，请调整任务错峰设置。')
        elif maintenance.get('enabled') or (recovering and (maintenance.get('updated_at') or '') >= item['planned']):
            status, message = ('cancelled', '维护期间的自动计划不补跑。')
        elif unresolved and _unverified_policy(db, pid, item['planned'], task_policy):
            context.pop('parameters', None)
            status, message = 'rejected', '无法确认触发时的运行参数，已阻止自动补交。请核对原计划后手动补跑。'
        elif recovering and (newer := _newer_dispatch(db, pid, item['planned'])):
            later, later_status = newer
            if later_status == 'accepted' and context.get('merge_key') and later.get('merge_key') == context['merge_key']:
                status, message = 'merged', _merge_notice(later['scheduled_time'])
            else:
                status, message = 'rejected', '已有更新计划派发或待核对，已阻止旧计划逆序执行。请核对后手动补跑。'
        else:
            candidates = _merge_candidates(db, pid, context, now) if context.get('merge_key') and due <= now else []
            if candidates and max(candidates)[0] > str(planned):
                status, message = 'merged', _merge_notice(max(candidates)[0])
            elif _full(db, pid, policy, len(candidates)):
                status, message = ('rejected', '执行队列已满，此次计划未接收；请核对业务是否需要补跑。')
            elif candidates:
                _mark_merged(db, candidates, str(planned))
                message = f'已合并 {len(candidates)} 次较早计划，等待执行名额。'
        db.execute('INSERT INTO work_requests(id,pid,kind,status,payload,created_at,due_at,expires_at,message) VALUES(?,?,?,?,?,?,?,?,?)', (identifier, pid, 'scheduled', status, json.dumps(context, ensure_ascii=False), str(now), str(due), str(expiry), message))
    capacity_event('planned', business_at=planned)
    if status == 'expired':
        capacity_event('expired', business_at=now)
    if status == 'merged':
        return identifier
    if status != 'pending':
        logger.warning('scheduled request %s %s: %s', identifier, status, message)
    elif due <= now:
        wake()
    return identifier

def dispatch(recover=False, *, sweep=True):
    global _dispatch_failed
    if not _dispatch_lock.acquire(blocking=False):
        return
    try:
        now = business_now()
        if recover or sweep or _dispatch_failed:
            _sweep(now, recover, _dispatch_failed)
            _dispatch_failed = False
        _dispatch(now)
    except Exception:
        # A failed commit can leave the claim durable but its outcome unknown.
        # Check on the next pass even if it was triggered by a local wakeup.
        _dispatch_failed = True
        raise
    finally:
        _dispatch_lock.release()

def _sweep(now, recover, recheck):
    global _next_queue_prune
    prune = time.monotonic() >= _next_queue_prune
    interrupted = []
    # A direct HTTP call may arrive while the scheduler's first pass is starting.
    with admission.lock if recover else nullcontext(), admission.store() as db:
        # The admission store serializes writers. Count and transition the same
        # rows in one transaction, independent of ODBC UPDATE rowcount support.
        db.execute('BEGIN')
        if recover or recheck or prune:
            # _dispatch_lock spans claim through completion, so no queued
            # dispatch can be live here. Direct HTTP requests run independently
            # and are only recovered at startup under admission.lock.
            where = " WHERE status=?" + ("" if recover else " AND kind<>'direct'")
            interrupted = db.execute('SELECT id FROM work_requests' + where + ' ORDER BY created_at LIMIT 25',
                                     ('dispatching',)).fetchall()
            if interrupted:
                message = ('重启前' if recover else '') + '派发未确认；请核对执行记录，不会自动重放。'
                db.execute("UPDATE work_requests SET status='unknown',message=?" + where, (message, 'dispatching'))
        expiry_filter = " WHERE status='pending' AND LENGTH(expires_at)>0 AND expires_at<=?"
        expiring = dict(db.execute('SELECT kind,COUNT(*) FROM work_requests' + expiry_filter + ' GROUP BY kind',
                                   (str(now),)).fetchall())
        if expiring:
            db.execute("UPDATE work_requests SET status='expired',message='已超过允许启动的时间，未派发；请核对业务是否需要补跑。'" + expiry_filter, (str(now),))
        if prune:
            db.execute("DELETE FROM work_requests WHERE id IN (SELECT id FROM work_requests WHERE status IN ('accepted','expired','rejected','cancelled','reviewed','merged') AND created_at<? LIMIT 1000)", (str(now - dt.timedelta(days=7)),))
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

def _wait_message(reason):
    return str(reason).replace('本次调度跳过', '等待名额').replace('本次计划跳过', '等待名额')


def _group_prefix(rows, group):
    """Only plain scheduled jobs in the existing queue order may share a wait."""
    now = str(business_now())
    for key, pid, kind, raw, expiry, _ in rows:
        if kind != 'scheduled' or not expiry or expiry <= now:
            break
        context = json.loads(raw)
        args = context.get('scheduled_args')
        if (context.get('source') != 'scheduled' or context.get('actor') != 'scheduler'
                or context.get('merge_key') or context.get('downtime') or context.get('replay_of')
                or not isinstance(args, list) or dispatch_group(pid, context) != group
                or not isinstance(context.get('version', ''), str)
                or not isinstance(context.get('scheduled_time'), str)
                or key != schedule_spool.identifier(dict(args=args, planned=context['scheduled_time']))):
            break
        yield key, pid, context, expiry


def _verified_prefix(batch):
    """Recheck the same configuration and pinned version as actual dispatch."""
    from app.bootstrap import task_loader, version_registry
    pairs = [(pid, ctx['version']) for _, pid, ctx, _ in batch if ctx.get('version')]
    releases = version_registry.release_records(pairs)
    for key, pid, context, expiry in batch:
        spec = task_loader.get_task_spec(pid)
        if not spec or spec.get('error') or spec.get('main_file_error'):
            break
        try:
            scheduled_invocation(pid, spec, context)
            if context.get('version'):
                data = releases[pid, context['version']]
                if data['version'] != context['version']:
                    break
                release_invocation(pid, data, context)
        except (PlanCancelled, ValueError, KeyError, TypeError, OSError):
            # Let the normal path record the precise terminal outcome.
            break
        yield key, pid, expiry


def _defer_group(batch, group):
    """After an actual rejection, defer only a verified prefix. Never admit here."""
    from app.bootstrap import dispatch_control
    from app.bootstrap.running_state import runnings
    from app.bootstrap.operational_policy import DISPATCH_DEFAULT, quota
    from app.bootstrap.receipt_retention import any_retired

    capacity = quota(group)
    if not capacity:
        return 0
    budget = dispatch_control.effective_max(load('dispatch'))
    if not runnings.group_wait_reason(group, capacity, set(), budget):
        return 0

    with coordination.configuration_lock, admission.lock:
        try:
            candidates = list(_verified_prefix(batch))
        except (ValueError, KeyError, TypeError, OSError):
            # Corrupt metadata is handled by the normal dispatch boundary.
            return 0
        if len(candidates) < 2:
            return 0
        keys = [key for key, _, _ in candidates]
        marks = ','.join('?' for _ in keys)
        with admission.store() as db:
            db.execute('BEGIN')
            # A receipt (including a tombstone) takes precedence over capacity.
            # Keep failure protection and long-task admission on their normal path.
            pending = db.execute(f"""
                SELECT q.id,s.payload FROM work_requests q
                LEFT JOIN receipts r ON r.actor='scheduler' AND r.key=q.id
                LEFT JOIN settings s ON s.key='task:' || q.pid
                WHERE q.status='pending' AND q.kind='scheduled' AND r.key IS NULL
                      AND q.id IN ({marks})
            """, keys).fetchall()
            try:
                if len(pending) != len(keys) or any_retired(db, 'scheduler', keys):
                    return 0
                for _, raw in pending:
                    policy = json.loads(raw) if raw else {}
                    if policy.get('failure_pause') or policy.get('long_task'):
                        return 0
            except (ValueError, TypeError):
                return 0
            # Cross-process changes and a slot released during validation
            # must be observed before deciding to postpone the entire prefix.
            current = {key: json.loads(raw) for key, raw in db.execute(
                "SELECT key,payload FROM settings WHERE key IN ('maintenance','groups:','dispatch:')")}
            limits = {**DISPATCH_DEFAULT, **current.get('dispatch:', {})}
            capacity = current.get('groups:', {}).get('quotas', {}).get(group, 0)
            if current.get('maintenance', {}).get('enabled') or dispatch_control.reason(limits, include_interval=False):
                return 0
            reason = runnings.group_wait_reason(group, capacity, {pid for _, pid, _ in candidates},
                                                dispatch_control.effective_max(limits))
            now = business_now()
            if not reason or any(expiry <= str(now) for _, _, expiry in candidates):
                return 0
            # Preserve ranked order even when original due times differ. No
            # dispatching state, receipt, or expiry extension for these rows.
            cases = ' '.join('WHEN ? THEN ?' for _ in keys)
            params = []
            for i, key in enumerate(keys):
                params.extend((key, str(now + dt.timedelta(seconds=1, microseconds=i))))
            db.execute(f"UPDATE work_requests SET due_at=CASE id {cases} END,message=? "
                       f"WHERE status='pending' AND id IN ({marks})",
                       (*params, _wait_message(reason), *keys))
        return len(keys)


def _dispatch(now):
    from app.bootstrap import dispatch_control
    if admission.maintenance()['enabled'] or dispatch_control.reason(include_interval=False):
        return
    budget = dispatch_control.available_slots()
    if not budget:
        return
    from app.bootstrap.running_state import runnings
    policy = load('dispatch')
    long_limit = policy.get('max_long_active', 0)
    exclude_long = bool(long_limit and runnings.long_count() >= long_limit)
    # Rank before LIMIT so a critical job can pass a deep backlog. After a
    # minute past due all classes use the original FIFO order to prevent starvation.
    filters = (" AND NOT EXISTS (SELECT 1 FROM settings t WHERE t.key='long_task:' || q.pid)"
                   if exclude_long else '')
    blocked = sorted(schedule_spool.blocked_tasks())
    if blocked:
        # Filter before LIMIT so an outage for one task cannot starve other tasks.
        placeholders = ','.join('?' for _ in blocked)
        filters += f" AND (q.kind<>'scheduled' OR q.pid NOT IN ({placeholders}))"
    with admission.store() as db:
        rows = db.execute("""
            SELECT q.id,q.pid,q.kind,q.payload,q.expires_at,q.created_at
            FROM work_requests q LEFT JOIN settings p ON p.key='queue_priority:' || q.pid
            WHERE q.status='pending' AND q.due_at<=?
            """ + filters + """
            ORDER BY CASE WHEN q.due_at<=? THEN 0 WHEN p.payload='1' THEN 1
                          WHEN p.payload='-1' THEN 3 ELSE 2 END,
                     q.due_at,q.created_at,q.id LIMIT 100
        """, (str(now), *blocked, str(now - dt.timedelta(seconds=60)))).fetchall()
    dispatched = 0
    # Keep bounded look-ahead for task/group fairness, but only dispatch the
    # available capacity. Global saturation must not rewrite every waiting row.
    deferred_until = examined_until = 0
    for index, (identifier, pid, kind, raw, expiry, created) in enumerate(rows):
        if index < deferred_until:
            continue
        if dispatched >= budget or not dispatch_control.available_slots() or dispatch_control.reason(include_interval=False):
            break
        context = json.loads(raw)
        if expiry and str(business_now()) >= expiry:
            continue
        with admission.store() as db:
            # 条件更新是领取请求的边界；状态已被取消或领取时跳过。
            if not _claim(db, identifier, pid, kind, context):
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
        except (CapacityUnavailable, MaintenanceClosed) as exc:
            # 明确未获准启动才退回 pending；稍后重试并继续寻找未受组配额阻挡的任务。
            with admission.store() as db:
                db.execute("UPDATE work_requests SET status='pending',due_at=?,message=? WHERE id=? AND status='dispatching'", (str(business_now() + dt.timedelta(seconds=1)), _wait_message(exc), identifier))
            if isinstance(exc, MaintenanceClosed) or not dispatch_control.available_slots():
                break
            group = dispatch_group(pid, context) if kind == 'scheduled' else ''
            if (group
                    and index + 1 >= examined_until and index + 2 < len(rows)):
                batch = list(_group_prefix(rows[index + 1:], group))
                # Only inspect a given prefix once, even if a guard forces fallback.
                examined_until = index + 1 + len(batch)
                if len(batch) >= 2:
                    deferred_until = index + 1 + _defer_group(batch, group)
            continue
        except PlanCancelled as exc:
            status, run_id, message = ('cancelled', None, str(exc)[:500])
        except Exception as exc:
            status, run_id, message = ('unknown', None, str(exc)[:500])
        with admission.store() as db:
            db.execute("UPDATE work_requests SET status=?,run_id=?,message=? WHERE id=? AND status='dispatching'", (status, run_id, message, identifier))

# Display order only. Use the same keys before pagination and after the settings
# joins. Dispatch still selects by priority and due time in the worker above.
_QUEUE_DISPLAY_ORDER = """
    ORDER BY CASE WHEN status='unknown' THEN 0
                  WHEN status='pending' AND LENGTH(expires_at)>0 THEN 1
                  WHEN status='pending' THEN 2
                  WHEN status IN ('expired','rejected') THEN 3 ELSE 4 END,
             CASE WHEN status='unknown' THEN created_at
                  WHEN status='pending' THEN expires_at END ASC,
             created_at DESC, id
"""


def _queue_window(end):
    return str(end - dt.timedelta(hours=24)), str(end)


def queue_status(status='', query='', page=1, include_names=False, pid='', window_end=''):
    from app.bootstrap import dispatch_control, queue_monitor
    valid = {'pending', 'dispatching', 'accepted', 'expired', 'rejected', 'unknown', 'reviewed', 'cancelled', 'merged'}
    if status and status not in valid:
        raise ValueError('未知队列状态。')
    if not isinstance(query, str) or len(query) > 200 or not isinstance(pid, str) or len(pid) > 200:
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
    if window_end:
        # Only accept a server-style business timestamp. Old status-only links
        # still search all retained records, including missed schedules.
        if status not in ('expired', 'rejected', 'merged'):
            raise ValueError('该队列状态不支持按近 24 小时筛选。')
        try:
            end = dt.datetime.fromisoformat(window_end)
            if end.tzinfo is not None or str(end) != window_end:
                raise ValueError
            params.extend(_queue_window(end))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError('队列统计时间无效。') from exc
        clauses.append('created_at BETWEEN ? AND ?')
    if pid:
        clauses.append('pid=?')
        params.append(pid)
    if query:
        matches = [pid for pid, name in names.items() if query.casefold() in name.casefold()]
        clauses.append('(POSITION(LOWER(?) IN LOWER(pid))>0'+(' OR pid IN ('+','.join('?' for _ in matches)+')' if matches else '')+')')
        params.extend((query,*matches))
    where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
    now = business_now()
    size = 25 if include_names else 100
    with admission.store() as db:
        counts = dict(db.execute("SELECT status,COUNT(*) FROM work_requests "
                                 "WHERE status IN ('pending','dispatching','unknown') "
                                 "OR created_at BETWEEN ? AND ? GROUP BY status", _queue_window(now)))
        oldest, occupied = db.execute("SELECT MIN(CASE WHEN status='pending' THEN created_at END),COUNT(*) "
                                      "FROM work_requests WHERE status IN ('pending','dispatching') AND kind<>'direct'").fetchone()
        total = db.execute('SELECT COUNT(*) FROM work_requests' + where, params).fetchone()[0]
        page = min(page, max(1, (total + size - 1) // size))
        rows = db.execute("""
            SELECT page_rows.*,priority.payload,workload.payload FROM (
                SELECT id,pid,kind,status,created_at,due_at,expires_at,message,run_id,
                       CASE WHEN kind='missed' AND status='expired' THEN payload ELSE NULL END AS missed
                FROM work_requests """ + where + _QUEUE_DISPLAY_ORDER + """
                LIMIT ? OFFSET ?
            ) page_rows
            LEFT JOIN settings priority ON priority.key='queue_priority:' || page_rows.pid
            LEFT JOIN settings workload ON workload.key='long_task:' || page_rows.pid
        """ + _QUEUE_DISPLAY_ORDER, (*params, size, (page - 1) * size)).fetchall()
    policy = load('dispatch')
    wait = max(0, int((now - dt.datetime.fromisoformat(oldest)).total_seconds())) if oldest else 0
    backlog = dict(queue_monitor.monitor.snapshot(), occupied=occupied, maximum=policy['max_pending'],
                   warning=queue_monitor.pressure(policy, occupied, wait))
    state = dispatch_control.snapshot()
    items = [dict(zip(('id', 'pid', 'kind', 'status', 'created_at', 'due_at', 'expires_at', 'message', 'run_id'), row)) for row in rows]
    for item, row in zip(items, rows):
        if item['status'] == 'expired':
            item['exit_cause'] = 'downtime' if item['kind'] == 'missed' else 'queue_timeout'
        if item['kind'] == 'missed' and row[9]:
            item['confirmable'] = json.loads(row[9]).get('confirmable', False)
        item.update(queue_priority=int(row[10] or 0), long_task=bool(row[11]))
        if (item['status'] == 'pending' and item['long_task'] and state['max_long_active']
                and state['long_active'] >= state['max_long_active'] and item['due_at'] <= str(now)):
            item['message'] = '等待长任务并发名额。'
        item['task_name'] = names.get(item['pid'], item['pid'])
        item['wait_seconds'] = max(0, int((now - dt.datetime.fromisoformat(item['created_at'])).total_seconds())) if item['status'] == 'pending' else None
    return dict(state, counts=counts, as_of=str(now), items=items, total=total, page=page, page_size=size,
                oldest_wait_seconds=wait, backlog=backlog)

def cancel(identifier):
    with admission.store() as db:
        result = db.execute("UPDATE work_requests SET status='cancelled' WHERE id=? AND status='pending'", (identifier,))
        if not result.rowcount:
            raise RuntimeError('请求已派发或状态改变，不能取消。')

def dispatch_ticks():
    """Yield True for the one-second sweep, False for coalesced local wakeups."""
    next_tick = 0.0
    while True:
        # Notifications received during a pass must remain visible after it.
        _wakeup.clear()
        started = time.monotonic()
        periodic = started >= next_tick
        if periodic:
            next_tick = started + 1
        yield periodic
        _wakeup.wait(max(0, next_tick - time.monotonic()))
        remaining = started + _MIN_DISPATCH_INTERVAL - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)


def _dispatch_loop():
    from app.bootstrap.dispatch_control import sample
    from app.bootstrap.scheduler_health import monitor
    monitor.watch('dispatch')
    recover = True
    for periodic in dispatch_ticks():
        try:
            if periodic:
                sample()
            try:
                if recover:
                    schedule_spool.index_pending()
                if periodic:
                    schedule_spool.recover(_persist_scheduled)
            except OSError:
                logger.exception('Scheduled receipts unavailable, retaining database dispatch')
            dispatch(recover, sweep=periodic)
            recover = False
            monitor.pulse('dispatch')
        except Exception:
            monitor.pulse('dispatch', success=False)
            logger.exception('execution request dispatch unavailable')
            time.sleep(1)


def start():
    global _started
    if _started:
        return
    _started = True

    threading.Thread(target=_dispatch_loop, name='wfs-execution-requests', daemon=True).start()
    from app.bootstrap import queue_monitor
    queue_monitor.start()
