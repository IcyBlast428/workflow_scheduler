<template>
  <div class="surface-card dashboard-summary" :aria-busy="!loaded">
    <button v-for="item in cards" :key="item.key" type="button" class="metric-card"
      :disabled="!loaded" @click="$emit('tasks', item.filter)">
      <span>{{ item.label }}</span>
      <strong>{{ loaded ? summary[item.key] ?? 0 : '—' }}</strong>
    </button>
  </div>
</template>

<script setup>
defineProps({
  loaded: Boolean,
  summary: { type: Object, default: () => ({}) },
});
defineEmits(['tasks']);

const cards = [
  { label: '任务总数', key: 'total', filter: '' },
  { label: '有活动实例', key: 'pending', filter: 'active' },
  { label: '最近结果异常', key: 'failed_jobs', filter: 'failed' },
  { label: '配置异常', key: 'invalid', filter: 'invalid' },
];
</script>

<style scoped>
.dashboard-summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 1px;
  padding: 0;
  background: var(--line);
  overflow: hidden;
}
.metric-card {
  display: grid;
  justify-items: start;
  gap: 4px;
  min-height: 0;
  padding: 12px var(--panel-padding);
  border: 0;
  border-radius: 0;
  background: var(--panel-soft);
  box-shadow: none;
  cursor: pointer;
  text-align: left;
}
.metric-card:disabled { cursor: default; }
.metric-card:enabled:hover { background: var(--panel); }
.metric-card:focus-visible { outline-offset: -3px; }
.metric-card strong { margin: 0; font-size: 24px; font-variant-numeric: tabular-nums; }
@media (max-width: 640px) {
  .dashboard-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
