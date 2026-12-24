"""Single-scheduler launch pacing. Mutated only under dispatch_control._lock."""
from dataclasses import dataclass

SAFE_MS = 1000
STEPS_MS = (500, 250, 100)
STALE_SECONDS = 5
HEALTHY_SAMPLES = 3


def high_load(policy, cpu, memory):
    return cpu >= policy['cpu_high'] or memory >= policy['memory_high']


def ample_headroom(policy, cpu, memory):
    return cpu < policy['cpu_high'] - 10 and memory < policy['memory_high'] - 5


@dataclass
class AdaptivePacing:
    interval: int = SAFE_MS
    reason: str = '等待有效采样'
    revision: int | None = None
    sampled_at: float | None = None
    demand_at: float | None = None
    healthy: int = 0

    def _slow(self, reason, interval=SAFE_MS):
        self.interval = interval
        self.reason = reason
        self.healthy = 0

    def observe(self, policy, now, cpu, memory, *, blocked=False, pool_busy=False):
        """Raise the interval immediately. Speed up one step per healthy window."""
        waiting = self.demand_at is not None and (
            self.sampled_at is None or self.demand_at > self.sampled_at)
        if (self.revision != policy['revision'] or self.sampled_at is None
                or now - self.sampled_at > STALE_SECONDS):
            self._slow('等待连续健康采样')
        self.revision = policy['revision']
        self.sampled_at = now
        if cpu is None or memory is None:
            return self._slow('负载采样不可用')
        if blocked:
            return self._slow('启动保护生效')
        if pool_busy:
            return self._slow('平台连接池繁忙')
        if high_load(policy, cpu, memory):
            return self._slow('主机负载偏高')
        if self.demand_at is None or now - self.demand_at > STALE_SECONDS:
            return self._slow('近期无启动等待')
        # Require the full recovery margin for fast steps. In the middle
        # band, allow only 500 ms after three below-threshold samples.
        ample = ample_headroom(policy, cpu, memory)
        minimum = policy['adaptive_min_ms'] if ample else STEPS_MS[0]
        reason = '已达最短间隔' if ample else '主机余量有限'
        if self.interval <= minimum:
            return self._slow(reason, minimum)
        if not waiting:
            return self._slow('等待新的启动需求', self.interval)
        self.healthy += 1
        self.reason = '等待连续健康采样'
        if self.healthy >= HEALTHY_SAMPLES:
            faster = next(step for step in STEPS_MS if step < self.interval)
            self._slow(reason if faster == minimum else '负载正常，逐档提速', faster)

    def current(self, policy, now):
        if (self.sampled_at is None or now - self.sampled_at > STALE_SECONDS
                or self.revision != policy['revision']):
            return SAFE_MS, '等待有效采样'
        return max(self.interval, policy['adaptive_min_ms']), self.reason
