"""Single scheduler process: admission smoothing plus a final process-start gate."""
import math
import threading
import time
import shutil
import uuid
from app.bootstrap.launch_pacing import AdaptivePacing, STALE_SECONDS, ample_headroom, high_load
from app.bootstrap.operational_policy import effective_max, load
from app.shared.errors import LaunchCancelled, LaunchExpired

_lock=threading.Lock()
_next_start=0.0
_last_start = None
_last_adaptive = False
_pacing = AdaptivePacing()
_MAX_LAUNCH_WAIT = 0.1
_sample_at=0.0
_high_samples=0
_low_samples=0
_blocked=False
_cpu=None
_memory=None
_error=''
_last_times=None
_disk_free_mb = None
_disk_at = 0
_disk_blocked = False
_disk_good = 0
_disk_limit = 0
_resource_incident = ''


def _measure():
    global _last_times
    from app.bootstrap.system_metrics import _read_cpu_times, _read_memory_percent
    current=_read_cpu_times();memory=_read_memory_percent()
    previous=_last_times;_last_times=current
    if not current or not previous or memory is None: raise RuntimeError('等待采样基线')
    idle,total=current;old_idle,old_total=previous
    if total<=old_total: raise RuntimeError('无有效采样增量')
    cpu=max(0.0,min(100.0,100*(1-(idle-old_idle)/(total-old_total))))
    return round(cpu,1),memory


def _interval(policy, now):
    if policy.get('interval_mode') == 'adaptive':
        return _pacing.current(policy, now)
    return policy['start_interval_ms'], ''


def _extend_wait(policy, interval):
    # An earlier promise still applies after changing modes. Slowdowns apply
    # to workers already waiting, including a switch back to a long fixed gap.
    global _next_start
    if _last_start is not None and (_last_adaptive or policy.get('interval_mode') == 'adaptive'):
        _next_start = max(_next_start, _last_start + interval / 1000)


def sample():
    """Update feedback once per dispatcher tick. Never perform I/O under the gate lock."""
    global _cpu, _memory, _sample_at, _error, _blocked, _high_samples, _low_samples
    from app.bootstrap.runtime_metrics import capacity_event
    policy = load('dispatch')
    adaptive = policy.get('interval_mode') == 'adaptive'
    try:
        cpu, memory = _measure()
        if not all(math.isfinite(value) and 0 <= value <= 100 for value in (cpu, memory)):
            raise ValueError('invalid load')
    except Exception:
        cpu = memory = None
    pool_busy = False
    if adaptive:
        from app.bootstrap.platform_pool import launch_pressure
        pool_busy = launch_pressure(time.monotonic())
    with _lock:
        now = time.monotonic()
        if cpu is None:
            _error = '负载采样不可用或正在预热'
            _high_samples = _low_samples = 0
        else:
            _cpu, _memory, _sample_at, _error = cpu, memory, now, ''
            high = high_load(policy, cpu, memory)
            low = ample_headroom(policy, cpu, memory)
            _high_samples = _high_samples + 1 if high else 0
            _low_samples = _low_samples + 1 if low else 0
            if _high_samples >= 3:
                _blocked = True
            if _low_samples >= 3:
                _blocked = False
        blocked = bool(_observe_resource(policy))
        if adaptive:
            _pacing.observe(policy, now, cpu, memory, blocked=blocked, pool_busy=pool_busy)
        interval, explanation = _interval(policy, now)
        _extend_wait(policy, interval)
    limits = dict(start_interval_ms=interval, max_active=effective_max(policy))
    if adaptive:
        limits.update(interval_mode='adaptive', adaptive_min_ms=policy['adaptive_min_ms'],
                      interval_reason=explanation)
    capacity_event('observe', limits=limits)


def sample_disk(limit):
    """Sample the data volume off the dispatcher. Never perform I/O under the gate lock."""
    global _disk_free_mb, _disk_at, _disk_blocked, _disk_good, _disk_limit
    from app.bootstrap.global_vars import DATA_DIR
    try:
        free = shutil.disk_usage(DATA_DIR).free // (1024 * 1024)
    except OSError:
        free = None
    with _lock:
        _disk_free_mb, _disk_at = free, time.monotonic()
        if limit != _disk_limit:
            _disk_limit, _disk_blocked, _disk_good = limit, False, 0
        if limit and (free is None or free < limit):
            _disk_blocked, _disk_good = True, 0
        elif _disk_blocked:
            _disk_good += 1
            if _disk_good >= 3:
                _disk_blocked = False


def _resource_reason(policy):
    if policy.get('disk_min_mb'):
        if _disk_free_mb is None or time.monotonic() - _disk_at > 10:
            return '等待有效的数据盘空间采样。'
        if _disk_free_mb < policy['disk_min_mb']:
            return '数据盘剩余空间低于保护阈值，暂缓启动。'
        if _disk_blocked and _disk_limit == policy['disk_min_mb']:
            return '等待数据盘剩余空间连续 3 次达标。'
    if policy['load_protection']:
        if _error or time.monotonic()-_sample_at>STALE_SECONDS: return '等待有效的主机负载采样。'
        if _blocked: return '主机负载持续偏高，暂缓启动；恢复后继续派发。'
    return ''


def _observe_resource(policy):
    """Called under _lock. Separate episodes even when no dashboard was open."""
    global _resource_incident
    blocked = _resource_reason(policy)
    if not blocked:
        _resource_incident = ''
    elif not _resource_incident:
        _resource_incident = uuid.uuid4().hex
    return blocked


def reason(policy=None,include_interval=True):
    policy=policy or load('dispatch')
    with _lock:
        blocked = _resource_reason(policy)
        if blocked: return blocked
        if include_interval and time.monotonic()<_next_start: return '等待启动间隔。'
    return ''


def reserve_launch():
    """在单调时钟上原子占用下一个启动时刻，与执行并发名额分开控制。"""
    global _next_start, _last_start, _last_adaptive
    policy = load('dispatch')
    with _lock:
        if _resource_reason(policy):
            return False
        now = time.monotonic()
        interval, _ = _interval(policy, now)
        # Re-evaluate stale data and policy changes at the final, atomic check.
        _extend_wait(policy, interval)
        if now < _next_start:
            _pacing.demand_at = now
            return False
        _last_start = now
        _last_adaptive = policy.get('interval_mode') == 'adaptive'
        _next_start = now + interval / 1000
        return True


def available_slots(policy=None):
    """返回单个调度进程的剩余名额；仍受部署环境设置的硬上限约束。"""
    from app.bootstrap.running_state import runnings
    return max(0, effective_max(policy or load('dispatch')) - runnings.count())


def snapshot():
    policy=load('dispatch')
    from app.bootstrap.running_state import runnings
    with _lock:
        interval, explanation = _interval(policy, time.monotonic())
        value=dict(interval_mode=policy.get('interval_mode', 'fixed'), start_interval_ms=interval,
                   interval_reason=explanation, cpu_percent=_cpu,memory_percent=_memory,sample_error=_error,
                   disk_free_mb=_disk_free_mb if time.monotonic()-_disk_at <= 10 else None,
                   disk_min_mb=policy.get('disk_min_mb', 0), resource_reason=_observe_resource(policy),
                   resource_incident=_resource_incident)
    return dict(value,reason=reason(policy),active=runnings.count(),
                max_active=effective_max(policy), long_active=runnings.long_count(),
                max_long_active=policy.get('max_long_active', 0))


def _interval_wait():
    """Recheck long waits in slices and sleep only the remainder near a launch."""
    with _lock:
        now = time.monotonic()
        if now < _next_start:
            _pacing.demand_at = now
        return min(_MAX_LAUNCH_WAIT, max(0.0, _next_start - now))


def wait_for_launch(reservation,deadline='',launch=lambda:None):
    """Do not hold admission lock while waiting; maintenance/cancellation remain responsive."""
    from app.bootstrap import admission
    from app.bootstrap.running_state import runnings
    from app.bootstrap.timebase import business_now
    while True:
        admission.ensure_open()
        if runnings.is_cancelled(reservation): raise LaunchCancelled('启动前已取消。')
        if deadline and str(business_now())>=deadline: raise LaunchExpired('已超过允许启动的时间，未启动业务进程。')
        # Don't contend for the maintenance writer's lock while the gate is closed.
        delay = _interval_wait()
        if not delay and not reason(include_interval=False):
            with admission.lock:
                # A competing worker may have reserved this turn while we waited.
                delay = _interval_wait()
                if not delay:
                    admission.ensure_open(fresh=True)
                    if runnings.is_cancelled(reservation): raise LaunchCancelled('启动前已取消。')
                    if deadline and str(business_now())>=deadline: raise LaunchExpired('已超过允许启动的时间，未启动业务进程。')
                    # The atomic reservation rechecks both load and spacing.
                    if reserve_launch(): return launch()
                    delay = _interval_wait()
        time.sleep(delay or _MAX_LAUNCH_WAIT)
