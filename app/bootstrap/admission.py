"""Persistent single-host admission policy and conservative request receipts.

A pending receipt is never automatically replayed after a crash: callers must
inspect execution records. This provides duplicate prevention, not exactly-once
business side effects. All scheduling processes must share WFS_DATA_DIR.
"""
from collections import OrderedDict
from copy import deepcopy
import json
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from app.bootstrap import coordination
from app.bootstrap.timebase import business_now
from app.shared.errors import CapacityUnavailable, InvalidRequestKey, MaintenanceClosed, PlanCancelled, RetryConflict

lock = threading.RLock()
_policy_lock = threading.RLock()
_policy_cache = OrderedDict()
_policy_inflight = {}
_policy_generation = 0
_POLICY_TTL_SECONDS = 5
_POLICY_CACHE_LIMIT = 512


def check_downtime_maintenance(planned):
    state = maintenance(fresh=True)
    if state['enabled'] or (state.get('updated_at') or '') >= planned:
        raise PlanCancelled('停机补跑已跨过维护切换，取消旧请求。')


def _policy_marker():
    from app.bootstrap.global_vars import DATA_DIR
    return Path(os.environ.get('WFS_DATA_DIR', DATA_DIR)) / 'policy-cache.version'


def _policy_version(path):
    try:
        # A small shared token gives all Web/Scheduler processes immediate
        # invalidation after a successful save, without a database round trip.
        from app.bootstrap.recovery_files import open_shared_read
        with open_shared_read(path) as source:
            return source.read(128)
    except FileNotFoundError:
        return ''
    except (OSError, UnicodeError):
        # If the shared invalidation channel cannot be read, bypass the cache.
        return None


def clear_policy_cache():
    global _policy_generation
    with _policy_lock:
        _policy_generation += 1
        _policy_cache.clear()


def invalidate_policy_cache():
    """Call after a committed settings change; share no settings or secrets."""
    clear_policy_cache()
    path = _policy_marker()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('x', encoding='ascii') as target:
            target.write(uuid.uuid4().hex)
        from app.bootstrap.recovery_files import replace_recovery
        replace_recovery(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _reset_policy_after_fork():
    global lock, _policy_lock, _policy_cache, _policy_inflight, _policy_generation
    lock = threading.RLock()
    _policy_lock = threading.RLock()
    _policy_cache = OrderedDict()
    _policy_inflight = {}
    _policy_generation = 0


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_reset_policy_after_fork)

@contextmanager
def store(*, write_scope=None):
    from app.bootstrap.auxiliary_store import gauss_store
    with gauss_store('admission', write_scope=write_scope) as db:
        yield db

def _read_policy(key):
    from app.bootstrap.auxiliary_store import read_setting
    raw = read_setting(key)
    return json.loads(raw) if raw is not None else None


def policy(key, default, *, fresh=False):
    """读取运行策略；fresh 用于启动边界，绕过缓存与同键合并读取。"""
    # Authorization grants, notification delivery and other mutable receipts
    # always go straight to the database. Only operational settings are cached.
    cached_key = key == 'maintenance' or key.startswith(('dispatch:', 'task:', 'groups:', 'release:'))
    if not cached_key:
        value = _read_policy(key)
        return default if value is None else value
    path = _policy_marker()
    cache_key = (str(path), key)
    pending = None
    while True:
        version = _policy_version(path)
        with _policy_lock:
            entry = _policy_cache.get(cache_key)
            if not fresh and version is not None and entry and entry[0] == version and entry[1] > time.monotonic():
                _policy_cache.move_to_end(cache_key)
                return deepcopy(default if entry[2] is None else entry[2])
            # 进程内代次防止 clear/save 与慢查询交错后重新填入过期值。
            generation = _policy_generation
            if fresh:
                break
            pending = _policy_inflight.get(cache_key)
            if pending is None:
                pending = _policy_inflight[cache_key] = (threading.Event(), threading.get_ident())
                break
            if pending[1] == threading.get_ident():
                raise RuntimeError('recursive operational policy read')
        # Only requests for this key wait. Other settings and invalidations
        # remain available while the database is slow.
        pending[0].wait()
    try:
        value = _read_policy(key)
        # A save during this read must not publish the old value as fresh.
        unchanged = version is not None and _policy_version(path) == version
        with _policy_lock:
            if unchanged and generation == _policy_generation:
                _policy_cache[cache_key] = (version, time.monotonic() + _POLICY_TTL_SECONDS, deepcopy(value))
                _policy_cache.move_to_end(cache_key)
                while len(_policy_cache) > _POLICY_CACHE_LIMIT:
                    _policy_cache.popitem(last=False)
        return deepcopy(default if value is None else value)
    finally:
        if not fresh:
            with _policy_lock:
                _policy_inflight.pop(cache_key, None)
                pending[0].set()


def maintenance(*, fresh=False):
    return policy('maintenance', dict(enabled=False, revision=0, reason='', actor='', updated_at=''), fresh=fresh)


def set_maintenance(enabled, revision, reason, actor):
    if not isinstance(enabled, bool) or not isinstance(reason, str) or len(reason) > 500:
        raise ValueError('维护状态或原因无效。')
    with lock:
        with store() as db:
            db.execute('BEGIN')
            row = db.execute("SELECT payload FROM settings WHERE key='maintenance'").fetchone()
            current = json.loads(row[0]) if row else {'revision': 0}
            if revision != current['revision']:
                raise RuntimeError('维护状态已变化，请刷新。')
            value = dict(enabled=enabled, revision=revision + 1, reason=reason.strip(), actor=actor, updated_at=str(business_now()))
            db.replace('settings', ('key', 'payload'), ('maintenance', json.dumps(value)))
        invalidate_policy_cache()
    return value


def _check_manual_retry(db, pid):
    # Check the journal first. The retry worker inserts the queue row before
    # clearing retry_pending, including when the queue was previously full.
    records = db.execute("SELECT payload FROM wfs_state_journal_journal "
                         "WHERE pid=? AND status='failed' AND pending=1", (pid,))
    if any(json.loads(raw).get('retry_pending') for raw, in records):
        raise RetryConflict('任务失败后的自动重试尚在处理，请稍后核对执行队列。')
    if db.execute(
            "SELECT 1 FROM work_requests q WHERE q.pid=? AND q.kind='retry' AND "
            "(q.status IN ('pending','dispatching','unknown') OR (q.status='accepted' AND EXISTS "
            "(SELECT 1 FROM wfs_state_journal_journal j WHERE j.run_id=q.run_id "
            "AND j.status IN ('queued','running')))) LIMIT 1", (pid,)).fetchone():
        raise RetryConflict('任务已有自动重试，请先核对执行队列和执行记录，避免重复处理。')


def ensure_open(*, fresh=False):
    if maintenance(fresh=fresh)['enabled']:
        raise MaintenanceClosed('平台处于维护模式，暂不接受新的执行。')

def manual_request(actor, pid, key, submit, *, direct=False):
    """用调用者提供的请求号防重复提交，不承诺业务副作用恰好一次。"""
    if not isinstance(key, str) or not re.fullmatch('[A-Za-z0-9_-]{16,100}', key):
        raise InvalidRequestKey('执行请求编号无效，请刷新后重试。')
    # submit() also uses the configuration lock to register the execution.
    # Acquire it first, in the same order as release activation and cleanup.
    # Queue submissions already own a row. A synchronous HTTP submission gets
    # its own tracking ID because receipt keys are scoped to the caller.
    tracking_id = 'direct:' + uuid.uuid4().hex if direct else None
    with coordination.configuration_lock, lock:
        # 先取策略再打开回执事务，避免持有一个连接时嵌套借取另一个连接。
        closed = maintenance()['enabled']
        with store(write_scope='queue') as db:
            db.execute('BEGIN')
            from app.bootstrap.receipt_retention import lookup
            row = lookup(db, actor, key)
            if row:
                if row[0] != pid:
                    raise RuntimeError('请求编号已用于其他任务。')
                if row[1] == 'accepted':
                    return dict(run_id=row[2], replayed=True, message='已找到原执行记录')
                raise RuntimeError(row[3] or '原请求结果待核对，请查看执行记录；不会重复启动。')
            created = str(business_now())
            maintenance_message = '平台处于维护模式，暂不接受新的执行。'
            if direct and not closed:
                _check_manual_retry(db, pid)
            if direct:
                db.execute('INSERT INTO work_requests(id,pid,kind,status,payload,created_at,due_at,expires_at,message) '
                           'VALUES(?,?,?,?,?,?,?,?,?)',
                           (tracking_id, pid, 'direct', 'rejected' if closed else 'dispatching',
                            json.dumps({'actor': actor, 'request_id': key}, ensure_ascii=False),
                            created, created, created, maintenance_message if closed else None))
            # No execution ID exists before submit. GaussDB A mode treats '' as
            # NULL, so these optional fields must be nullable in every backend.
            if not closed:
                db.execute('INSERT INTO receipts VALUES(?,?,?,?,?,?,?)', (actor, key, pid, 'pending', None, None, created))
        if closed:
            raise MaintenanceClosed(maintenance_message)
        try:
            run_id = submit()
            if not isinstance(run_id, str) or not run_id.strip():
                raise RuntimeError('未返回执行编号，请核对执行记录；不会自动重复启动。')
        # 只有明确尚未接收的拒绝才释放请求号；结果不明确时必须保留证据。
        except (CapacityUnavailable, MaintenanceClosed, PlanCancelled) as exc:
            with store(write_scope='queue') as db:
                db.execute('DELETE FROM receipts WHERE actor=? AND key=?', (actor, key))
                if direct:
                    db.execute("UPDATE work_requests SET status='rejected',message=? WHERE id=?", (str(exc)[:500], tracking_id))
            raise
        except Exception:
            with store(write_scope='queue') as db:
                message = '执行未确认，请先核对原执行记录。'
                db.execute("UPDATE receipts SET status='unknown',message=? WHERE actor=? AND key=?", (message, actor, key))
                if direct:
                    db.execute("UPDATE work_requests SET status='unknown',message=? WHERE id=?", (message, tracking_id))
            raise
        with store(write_scope='queue') as db:
            db.execute("UPDATE receipts SET status='accepted',run_id=? WHERE actor=? AND key=?", (run_id, actor, key))
            if direct:
                db.execute("UPDATE work_requests SET status='accepted',run_id=? WHERE id=?", (run_id, tracking_id))
        return dict(run_id=run_id, replayed=False, message='任务已排队')

def grant(pid):
    return policy('connections:' + pid, dict(mode='restricted', connections=[], revision=0))

def save_grant(pid, form, actor):
    from app.bootstrap.connection_settings import profiles
    ids = form.get('connections', [])
    mode = form.get('mode')
    if mode not in ('restricted',) or not isinstance(ids, list) or len(ids) > 100 or any((not isinstance(i, str) for i in ids)):
        raise ValueError('连接授权格式无效。')
    available = profiles()
    if any((i == 'platform' or i not in available for i in ids)):
        raise ValueError('请选择已配置的业务连接。')
    with store() as db:
        db.execute('BEGIN')
        row = db.execute('SELECT payload FROM settings WHERE key=?', ('connections:' + pid,)).fetchone()
        old = json.loads(row[0]) if row else {'revision': 0}
        if form.get('revision') != old['revision']:
            raise RuntimeError('授权已变化，请刷新。')
        value = dict(mode=mode, connections=sorted(set(ids)), revision=old['revision'] + 1, actor=actor, updated_at=str(business_now()))
        db.replace('settings', ('key', 'payload'), ('connections:' + pid, json.dumps(value)))
    return value

def connection_environment(pid):
    """只导出获授权连接的运行快照；返回值含凭据，不应记录到日志。"""
    access = grant(pid)
    from app.bootstrap.connection_settings import business_profile
    selected = {}
    for identifier in access['connections']:
        profile = business_profile(identifier)
        if not profile:
            raise ValueError('任务授权连接已不存在：' + identifier)
        selected[identifier] = profile
    payload = json.dumps(selected, ensure_ascii=True)
    if len(payload) > 60000:
        raise ValueError('任务授权连接信息过多，请减少授权范围。')
    return payload
