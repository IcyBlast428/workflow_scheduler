<template>
  <section class="surface-card health-band" aria-label="运行概况">
    <div class="health" :class="health.tone" :title="status.message">
      <svg viewBox="0 0 28 28" aria-hidden="true">
        <path d="M14 2 24 6v7c0 6-5 10-10 13C9 23 4 19 4 13V6Z"/>
        <path v-if="health.tone === 'good'" d="m9 14 3 3 7-7"/>
        <path v-else d="M14 9v5m0 4v.2"/>
      </svg>
      <span>系统健康</span><strong>{{ health.label }}</strong>
    </div>
    <button type="button" :disabled="!today" title="查看今天已结束的执行记录" @click="$emit('logs', today.day)">
      <span>今日执行 ↗</span><strong>{{ today?.total?.toLocaleString('zh-CN') ?? '—' }}</strong>
    </button>
    <div title="今日成功次数 ÷ 今日成功与失败次数之和，跳过、取消等其他结果不计入">
      <span>今日成功率</span><strong :class="{ good: today?.rate === 100 }">{{ today?.rate == null ? '—' : today.rate.toFixed(2) + '%' }}</strong>
    </div>
    <button type="button" :disabled="activity.active == null" title="活动实例数 / 全局并发上限，点击查看有活动实例的任务" @click="$emit('tasks', 'active')">
      <span>运行实例 ↗</span>
      <strong class="active">{{ activity.active ?? '—' }} <small>/ {{ activity.maximum ?? '—' }}</small></strong>
    </button>
    <button type="button" :disabled="!canManage || activity.waiting == null" title="当前等待派发的请求数" @click="$emit('queue')">
      <span>等待派发{{ canManage ? ' ↗' : '' }}</span>
      <strong :class="{ waiting: activity.waiting > 0 }">{{ activity.waiting ?? '—' }}</strong>
    </button>
  </section>
</template>

<script setup>
import { computed } from 'vue';
import { successRate } from '../trendMetrics.js';

const props = defineProps({ status: Object, insights: Object, canManage: Boolean, stale: Boolean });
defineEmits(['logs', 'tasks', 'queue']);
const activity = computed(() => props.insights?.activity || {});
const health = computed(() => {
  const service = props.status;
  const states = Object.values(service.components || {}).map(item => item?.status);
  if (!service.reachable || states.includes('unavailable')) return { label: '异常', tone: 'bad' };
  if (props.stale) return { label: '数据未更新', tone: 'warn' };
  if (states.includes('degraded')) return { label: '降级', tone: 'warn' };
  if (service.ready && states.length && states.every(value => value === 'ready')) return { label: '正常', tone: 'good' };
  return { label: '待确认', tone: 'warn' };
});
const today = computed(() => {
  const day = props.insights?.as_of?.slice(0, 10);
  const hours = props.insights?.trend?.filter(row => row.hour.startsWith(day));
  if (!day || !hours?.length || hours[0].hour.slice(11, 13) !== '00') return null;
  let success = 0, failed = 0, other = 0;
  for (const row of hours) {
    success += row.success;
    failed += row.failed;
    other += row.other;
  }
  return { day, total: success + failed + other, rate: successRate({ success, failed }) };
});
</script>

<style scoped>
.health-band {
  display: grid; grid-template-columns: 1.15fr repeat(4, minmax(0, 1fr)); align-items: center;
  padding: 14px 8px; background: linear-gradient(105deg, var(--brand-soft), transparent 30%), var(--panel);
  font-variant-numeric: tabular-nums;
}
.health-band > * {
  min-width: 0; display: grid; align-items: center; gap: 3px 14px;
  padding: 2px clamp(12px, 2vw, 36px); border: 0; text-align: left; background: transparent;
}
.health-band > * + * { border-left: 1px solid var(--line); }
.health { grid-template-columns: auto 1fr; }
svg { grid-row: 1 / 3; width: 32px; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; fill: none; }
span, small { font-size: 13px; color: var(--muted-strong); font-weight: 500; }
strong { color: var(--ink-strong); font-size: clamp(19px, 1.55vw, 24px); line-height: 1.25; overflow-wrap: anywhere; }
.health strong { color: inherit; font-size: 19px; }
.good { color: var(--success); }
.warn { color: var(--warning); }
.bad { color: var(--danger); }
.active { color: var(--active); }
.waiting { color: var(--queued); }
button:enabled:hover span { color: var(--brand-strong); text-decoration: underline; }
button:disabled { opacity: 1; cursor: default; }
@media (max-width: 850px) {
  .health-band { grid-template-columns: repeat(4, minmax(0, 1fr)); padding-block: 10px; row-gap: 8px; }
  .health-band .health { grid-column: 1/-1; display: flex; gap: 8px; }
  .health strong { font-size: 15px; }
  svg { width: 20px; }
  .health + button { border: 0; }
}
@media (max-width: 560px) {
  .health-band { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .health-band > :nth-child(4) { border: 0; }
  span, small { font-size: 12px; }
}
</style>
