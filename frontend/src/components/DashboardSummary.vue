<template>
  <section class="metrics" :class="compact ? 'task-counts' : 'dashboard-summary'"
    :aria-label="taskCounts ? '任务统计' : '运行概况'" :aria-busy="!loaded">
    <component v-for="item in cards" :key="item.key" :is="item.action ? 'button' : 'div'"
      :type="item.action ? 'button' : undefined" :disabled="item.action ? !loaded || item.disabled : undefined"
      class="metric-card" :class="[item.key, { 'surface-card': !compact }]" :title="item.title" @click="item.action?.()">
      <span>{{ item.label }}</span>
      <strong :class="{ placeholder: !loaded }">
        {{ loaded ? item.value ?? '—' : '—' }}<small v-if="loaded && item.key === 'instances'"> / {{ activity.maximum ?? '—' }}</small>
      </strong>
      <svg class="metric-icon" viewBox="0 0 24 24" aria-hidden="true">
        <path :d="item.icon" />
      </svg>
      <span v-if="item.note" class="metric-note">{{ item.note }}</span>
    </component>
  </section>
</template>

<script setup>
import { computed } from 'vue';
import { successRate } from '../trendMetrics.js';

const props = defineProps({
  loaded: Boolean, summary: { type: Object, required: true }, insights: Object,
  canManage: Boolean, taskCounts: Boolean, compact: Boolean,
});
const emit = defineEmits(['tasks', 'logs', 'queue']);
const activity = computed(() => props.insights?.activity || {});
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
  return { day, total: success + failed + other, success, failed, rate: successRate({ success, failed }) };
});

const layers = 'M3 7l9-4 9 4-9 4z M3 12l9 4 9-4 M3 17l9 4 9-4';
const pulse = 'M2 12h5l3.5-9 4 18 3-9H22';
const filters = [
  { label: '任务总数', key: 'total', filter: '', icon: layers },
  { label: '有活动实例', key: 'pending', filter: 'active', icon: pulse },
  { label: '最近结果异常', key: 'failed_jobs', filter: 'failed',
    icon: 'M10.3 4.5a2 2 0 0 1 3.4 0l8 13.4a1.8 1.8 0 0 1-1.6 2.6H3.9a1.8 1.8 0 0 1-1.6-2.6Z M12 9v4.2 M12 16.6v.1' },
  { label: '配置异常', key: 'invalid', filter: 'invalid',
    icon: 'M4 6h5m4 0h7M4 12h10m4 0h2M4 18h2m4 0h10 M13 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M18 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M10 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0' },
];
const cards = computed(() => {
  if (props.taskCounts) return filters.map(item => ({
    ...item, value: props.summary[item.key], action: () => emit('tasks', item.filter),
  }));
  const day = today.value;
  return [
    { key: 'today', label: '今日执行', icon: layers, title: '查看今天已结束的执行记录',
      note: '按执行结束时间统计',
      value: day?.total.toLocaleString('zh-CN'), disabled: !day, action: () => emit('logs', day.day) },
    { key: 'rate', label: '今日成功率', icon: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0 M7.5 12l3 3 6-6',
      note: day ? `成功 ${day.success.toLocaleString('zh-CN')} · 失败 ${day.failed.toLocaleString('zh-CN')}` : '仅计成功和失败',
      value: day?.rate == null ? null : day.rate.toFixed(2) + '%', title: '今日成功次数 ÷ 今日成功与失败次数之和，跳过、取消等其他结果不计入' },
    { key: 'instances', label: '运行实例', icon: pulse, title: '活动实例数 / 全局并发上限，点击查看有活动实例的任务',
      note: '活动实例 / 并发上限',
      value: activity.value.active, disabled: activity.value.active == null, action: () => emit('tasks', 'active') },
    { key: 'waiting', label: '等待派发', icon: 'M5 3h14M5 21h14M6 3v3c0 3 6 5 6 6s-6 3-6 6v3M18 3v3c0 3-6 5-6 6s6 3 6 6v3',
      title: props.canManage ? '查看等待派发的请求' : undefined, value: activity.value.waiting,
      note: activity.value.waiting == null ? '暂无队列数据' : props.canManage ? '查看执行队列 →' : '已排队，尚未派发',
      disabled: !props.canManage || activity.value.waiting == null, action: () => emit('queue') },
  ];
});
</script>

<style scoped>
.metrics {
  display: grid; gap: var(--page-gap); grid-template-columns: repeat(4, minmax(0, 1fr));
}
.metric-card {
  --icon-color: var(--chart-gold);
  display: grid; grid-template-columns: minmax(0, 1fr) auto; align-content: center;
  gap: 5px 10px; text-align: left; color: var(--ink-strong); min-width: 0;
  font-variant-numeric: tabular-nums;
}
.metric-card:disabled { opacity: 1; cursor: default; }
.metric-card.rate { --icon-color: var(--success); }
.instances, .pending { --icon-color: var(--active); }
.waiting { --icon-color: var(--queued); }
.failed_jobs { --icon-color: var(--danger); }
.invalid { --icon-color: var(--warning); }
.metric-card span { font-size: clamp(14px, 1.08vw, 16px); color: var(--muted-strong); }
.metric-card strong {
  font-size: clamp(23px, 2.3vw, 37px); line-height: 1.2; font-weight: 650;
  overflow-wrap: anywhere; letter-spacing: -.02em;
}
.metric-card small { color: var(--muted); font-size: .78em; font-weight: 500; }
.placeholder { width: 46%; max-width: 72px; color: transparent; border-radius: 5px; background: var(--line); }
.metric-icon {
  grid-column: 2; grid-row: 1 / 3; align-self: center; width: clamp(25px, 2.35vw, 38px);
  fill: none; stroke: var(--icon-color); stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round;
}
.metrics .metric-note { grid-column: 1 / -1; font-size: 12px; color: var(--muted); overflow-wrap: anywhere; }
.waiting:enabled .metric-note { color: var(--queued); }
.task-counts { margin-top: var(--panel-padding); gap: var(--panel-padding); }
.task-counts .metric-card {
  padding: var(--panel-padding);
  border: 1px solid var(--line);
  border-radius: var(--panel-radius);
  background: var(--panel-soft);
  transition: background-color var(--feedback), border-color var(--feedback);
}
.task-counts strong { font-size: 23px; }
.task-counts svg { width: 24px; }
button.metric-card:is(:hover,:focus-visible):enabled {
  border-color: var(--icon-color);
  background: color-mix(in srgb, var(--icon-color) 5%, var(--panel));
}
.task-counts .metric-card:is(:hover, :focus-visible):enabled {
  background: color-mix(in srgb, var(--icon-color) 8%, var(--panel-soft));
}
@container overview (max-width: 840px) {
  .metric-card { gap: 4px; }
  .metric-card strong { font-size: 22px; }
  .metric-card span { font-size: 13px; }
  .metric-icon { width: 22px; }
}
@container overview (min-width: 691px) and (max-width: 790px) {
  .metric-icon { grid-row: 1; width: 19px; }
  .metric-card strong { grid-column: 1 / -1; }
}
@container overview (max-width: 690px) {
  .metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@container overview (max-width: 560px) {
  .dashboard-summary { grid-auto-rows: 1fr; }
  .metrics .metric-note { line-height: 1.4; }
}
@container overview (max-width: 370px) {
  .metric-icon { width: 18px; grid-row: 1; }
  .metric-card strong { grid-column: 1 / -1; font-size: 20px; }
  .task-counts svg { width: 18px; }
}
</style>
