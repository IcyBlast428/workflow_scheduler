<template>
  <div class="dashboard-summary" :aria-busy="!loaded">
    <button v-for="item in cards" :key="item.key" type="button" class="metric-card surface-card"
      :class="[item.key, { attention: loaded && summary[item.key] > 0 }]"
      :disabled="!loaded" @click="$emit('tasks', item.filter)">
      <svg class="metric-icon" viewBox="0 0 24 24" aria-hidden="true">
        <path :d="item.icon" />
      </svg>
      <span>{{ item.label }}</span>
      <strong :class="{ placeholder: !loaded }">{{ loaded ? summary[item.key] ?? '—' : '—' }}</strong>
      <svg class="metric-arrow" viewBox="0 0 24 24" aria-hidden="true">
        <path d="m9 6 6 6-6 6" />
      </svg>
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
  {
    label: '任务总数', key: 'total', filter: '',
    icon: 'M3 7l9-4 9 4-9 4z M3 12l9 4 9-4 M3 17l9 4 9-4',
  },
  {
    label: '有活动实例', key: 'pending', filter: 'active',
    icon: 'M2 12h5l3.5-9 4 18 3-9H22',
  },
  {
    label: '最近结果异常', key: 'failed_jobs', filter: 'failed',
    icon: 'M10.3 4.5a2 2 0 0 1 3.4 0l8 13.4a1.8 1.8 0 0 1-1.6 2.6H3.9a1.8 1.8 0 0 1-1.6-2.6Z M12 9v4.2 M12 16.6v.1',
  },
  {
    label: '配置异常', key: 'invalid', filter: 'invalid',
    icon: 'M4 6h5m4 0h7M4 12h10m4 0h2M4 18h2m4 0h10 M13 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M18 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M10 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
  },
];
</script>

<style scoped>
.dashboard-summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--page-gap);
}
.metric-card {
  --icon-color: var(--brand);
  --icon-bg: var(--brand-soft);
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  column-gap: 16px;
  row-gap: 3px;
  padding-block: 14px;
  text-align: left;
  color: var(--ink-strong);
  font-variant-numeric: tabular-nums;
  background-image: linear-gradient(115deg, color-mix(in srgb, var(--icon-color) 5%, transparent), transparent 66%);
}
.pending { --icon-color: var(--active); --icon-bg: var(--active-soft); }
.failed_jobs { --icon-color: var(--danger); --icon-bg: var(--danger-soft); }
.invalid { --icon-color: var(--warning); --icon-bg: var(--warning-soft); }
.attention:not(.total) strong { color: var(--icon-color); }
.attention:is(.failed_jobs, .invalid) {
  border-color: color-mix(in srgb, var(--icon-color) 38%, var(--line));
}
.metric-card span { font-size: 13px; color: var(--muted-strong); }
.metric-card strong { font-size: 25px; line-height: 1.15; font-weight: 650; overflow-wrap: anywhere; }
.metric-card .placeholder {
  width: 46%; max-width: 72px; border-radius: 6px;
  background: var(--line-strong); color: transparent;
}
.metric-card svg {
  grid-row: 1 / 3;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.metric-icon {
  grid-column: 1;
  color: var(--icon-color);
  background: var(--icon-bg);
  width: 44px;
  height: 44px;
  padding: 10px;
  border-radius: 13px;
  box-shadow: inset 0 0 0 1px color-mix(in srgb, currentColor 16%, transparent);
}
.metric-arrow { grid-column: 3; width: 17px; height: 17px; color: var(--muted); }
.metric-card:enabled:is(:hover, :focus-visible) {
  border-color: var(--icon-color);
  box-shadow: var(--tooltip-shadow);
}
.metric-card:enabled:is(:hover, :focus-visible) .metric-arrow { color: var(--icon-color); transform: translateX(2px); }
@media (prefers-reduced-motion: no-preference) {
  .metric-card, .metric-arrow { transition: border-color var(--feedback), box-shadow var(--feedback), transform var(--feedback); }
  .metric-card strong { transition: color 250ms; }
  .metric-card .placeholder { animation: shimmer 1.4s ease-in-out infinite alternate; }
  @keyframes shimmer { to { opacity: .35; } }
}
@media (max-width: 1150px) {
  .metric-card { padding: 16px 12px; column-gap: 9px; }
  .metric-icon { width: 36px; height: 36px; padding: 8px; border-radius: 10px; }
}
@media (max-width: 800px) {
  .dashboard-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .metric-card strong { font-size: 24px; }
  .metric-card span { font-size: 12px; }
}
@media (max-width: 420px) {
  .metric-card { grid-template-columns: auto minmax(0, 1fr); }
  .metric-arrow { display: none; }
}
</style>
