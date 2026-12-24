<template>
  <div class="health" :class="health.tone" :title="status.message">{{ health.label }}</div>
</template>

<script setup>
import { computed } from 'vue';

const props = defineProps({ status: { type: Object, required: true }, stale: Boolean });
const health = computed(() => {
  const service = props.status;
  const states = Object.values(service.components || {}).map(item => item?.status);
  if (!service.reachable || states.includes('unavailable')) return { label: '系统异常', tone: 'bad' };
  if (props.stale) return { label: '数据未更新', tone: 'warn' };
  if (states.includes('degraded')) return { label: '系统降级', tone: 'warn' };
  if (service.ready && states.length && states.every(value => value === 'ready')) return { label: '系统正常', tone: 'good' };
  return { label: '待确认', tone: 'warn' };
});
</script>

<style scoped>
.health { display: inline-flex; align-items: center; gap: 8px; color: var(--muted-strong); font-size: 13px; white-space: nowrap; }
.health::before { content: ''; width: 8px; height: 8px; background: currentColor; border-radius: 50%; }
.good::before { background: var(--success); }
.warn { color: var(--warning-ink); }
.bad { color: var(--danger); }
@media (max-width: 480px) { .health { gap: 5px; font-size: 12px; } }
</style>
