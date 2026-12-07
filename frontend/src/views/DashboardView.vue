<template>
  <div class="dashboard-overview">
    <LoadingStatus v-if="dashboard.loading && !dashboard.loaded" :active="dashboard.loading" label="正在读取总览…" />
    <div v-if="dashboard.error" class="error-state" role="alert">{{ dashboard.error }}</div>
    <template v-if="!dashboard.error || dashboard.loaded">
      <DashboardSummary :loaded="dashboard.loaded" :summary="dashboard.summary" @tasks="$emit('tasks', $event)" />
      <section class="surface-card dashboard-resources" aria-labelledby="dashboard-resources-heading">
        <h2 id="dashboard-resources-heading">资源使用</h2>
        <dl>
          <div><dt>CPU</dt><dd>{{ percent(dashboard.cpu_timeline.current) }}</dd></div>
          <div><dt>内存</dt><dd>{{ percent(dashboard.cpu_timeline.current_memory) }}</dd></div>
        </dl>
        <span v-if="dashboard.cpu_timeline.warning" class="tag warning" role="status">资源采样异常</span>
      </section>
    </template>
    <RuntimeOverview
      :can-manage="canManage"
      @detail="$emit('detail', $event)"
      @execution="$emit('execution', $event)"
      @admin="$emit('admin')"
      @queue="$emit('queue')"
    />
  </div>
</template>

<script setup>
import DashboardSummary from '../components/DashboardSummary.vue';
import LoadingStatus from '../components/LoadingStatus.vue';
import RuntimeOverview from '../components/RuntimeOverview.vue';

defineProps({
  dashboard: { type: Object, required: true },
  canManage: Boolean,
});
defineEmits(['detail', 'execution', 'admin', 'tasks', 'queue']);

function percent(value) {
  return value == null || !Number.isFinite(Number(value)) ? '—' : `${Number(value).toFixed(1)}%`;
}
</script>

<style scoped>
.dashboard-overview { display: grid; gap: 12px; }
.dashboard-resources {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px 24px;
  padding: 12px var(--panel-padding);
}
.dashboard-resources h2 { font-size: 14px; margin: 0; }
.dashboard-resources dl, .dashboard-resources dl div {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px;
  margin: 0;
}
.dashboard-resources dl { column-gap: 20px; }
.dashboard-resources dt { color: var(--muted); font-size: 13px; }
.dashboard-resources dd { margin: 0; font-weight: 600; font-variant-numeric: tabular-nums; }
</style>
