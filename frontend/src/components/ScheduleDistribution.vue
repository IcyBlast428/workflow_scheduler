<template>
  <section class="distribution" aria-labelledby="schedule-distribution">
    <h2 id="schedule-distribution">调度状态分布</h2>
    <div class="distribution-body">
      <div class="ring" aria-hidden="true">
        <svg viewBox="0 0 120 120">
          <circle class="track" cx="60" cy="60" r="51" />
          <circle v-for="arc in arcs" :key="arc.key" cx="60" cy="60" r="51" pathLength="100"
            :class="arc.key" :stroke-dasharray="arc.length + ' 100'" :stroke-dashoffset="-arc.start" />
        </svg>
        <div>
          <strong>{{ summary.total }}</strong>
          <span>全部任务</span>
        </div>
      </div>
      <dl>
        <div v-for="item in categories" :key="item.key" :class="item.key">
          <dt>{{ item.label }}</dt>
          <dd>{{ summary[item.key] }} <span>{{ percent(summary[item.key]) }}</span></dd>
        </div>
      </dl>
    </div>
    <button type="button" class="btn" @click="$emit('tasks', summary.running ? 'enabled' : '')">
      {{ summary.running ? '查看已启用任务' : '查看全部任务' }}
      <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 10h14m-5-5 5 5-5 5" /></svg>
    </button>
  </section>
</template>

<script setup>
import { computed } from 'vue';

const props = defineProps({ summary: { type: Object, required: true } });
defineEmits(['tasks']);

// These states partition the catalog. Activity and last results may overlap them.
const categories = [
  { key: 'running', label: '调度已启用' },
  { key: 'paused', label: '已暂停' },
  { key: 'stopped', label: '未启用或已停止' },
  { key: 'invalid', label: '配置异常' },
];
function percent(count) {
  const total = props.summary.total;
  if (!total) return '—';
  const share = 100 * count / total;
  if (share > 0 && share < 0.1) return '<0.1%';
  return Number(share.toFixed(1)) + '%';
}
const arcs = computed(() => {
  const summary = props.summary;
  if (!summary.total) return [];
  let start = 0;
  return categories.filter(({ key }) => summary[key] > 0).map(({ key }) => {
    const length = 100 * summary[key] / summary.total;
    const arc = { key, start, length };
    start += length;
    return arc;
  });
});
</script>

<style scoped>
.distribution { min-width: 0; display: grid; gap: 10px; font-variant-numeric: tabular-nums; }
.distribution h2 { margin: 0; font-size: 16px; font-weight: 600; }
.distribution-body { display: grid; align-items: center; gap: 20px; }
.ring { display: grid; place-items: center; width: min(74%, 220px); margin: 6px auto; }
.ring > * { grid-area: 1 / 1; text-align: center; }
.ring svg { display: block; width: 100%; transform: rotate(-90deg); fill: none; stroke-width: 13; }
.ring circle { stroke: var(--tone, var(--line)); }
.ring strong { display: block; font-weight: 650; font-size: 30px; line-height: 1.25; color: var(--ink-strong); }
.ring span { color: var(--muted); font-size: 12px; }
.running { --tone: var(--chart-green); }
.paused { --tone: var(--chart-gold); }
.stopped { --tone: var(--chart-neutral); }
.invalid { --tone: var(--danger); }
dl, dd { margin: 0; }
dl > div, dt, dd { display: flex; align-items: center; gap: 9px; }
dl > div { justify-content: space-between; padding-block: 8px; }
dl > div + div { border-top: 1px solid var(--line); }
dt { color: var(--muted-strong); font-size: 13px; }
dt::before { content: ''; width: 9px; height: 9px; border-radius: 3px; background: var(--tone); }
dd { font-weight: 600; }
dd span { min-width: 52px; text-align: end; color: var(--muted); font-weight: 400; font-size: 12px; }
.btn { font-size: 13px; }
.btn svg { width: 16px; height: 16px; fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
.distribution:not(.surface-card) { border-top: 1px solid var(--line); padding: 16px 0 6px; margin-top: 10px; }
.distribution-body { grid-template-columns: minmax(0, 1fr) minmax(220px, 1.5fr); }
.ring { max-width: 152px; }
.btn { justify-self: end; }
@container overview (max-width: 510px) {
  .distribution-body { grid-template-columns: minmax(0, 1fr); gap: 6px; }
  .btn { justify-self: stretch; }
}
</style>
