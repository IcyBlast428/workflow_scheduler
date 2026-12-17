<template>
  <div class="dashboard-overview">
    <LoadingStatus v-if="dashboard.loading && !dashboard.loaded" :active="dashboard.loading" label="正在读取总览…" />
    <div v-if="dashboard.error" class="error-state" role="alert">{{ dashboard.error }}</div>
    <template v-if="!dashboard.error || dashboard.loaded">
      <DashboardHealth :status="status" :insights="dashboard.insights" :can-manage="canManage" :stale="Boolean(dashboard.error)"
        @tasks="$emit('tasks', $event)" @logs="$emit('logs', $event)" @queue="$emit('queue')" />
      <DashboardSummary :loaded="dashboard.loaded" :summary="dashboard.summary" @tasks="$emit('tasks', $event)" />
      <DashboardInsights v-if="dashboard.insights" :insights="dashboard.insights" :summary="dashboard.summary"
        :can-manage="canManage && !dashboard.error" :pending-actions="pendingActions" @rerun="$emit('rerun', $event)"
        @record="$emit('record', $event)" @detail="$emit('detail', $event)"
        @tasks="$emit('tasks', $event)" @logs="$emit('logs', $event)" />
      <div class="dashboard-panels" :class="{ 'with-distribution': hasDistribution }">
        <ResourcePeakReview
          :metrics="dashboard.cpu_timeline"
          :loaded="dashboard.loaded"
          @execution="(runId, history) => $emit('execution', runId, history)"
        />
        <ScheduleDistribution v-if="hasDistribution" :summary="dashboard.summary" @tasks="$emit('tasks', $event)" />
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed } from 'vue';
import DashboardSummary from '../components/DashboardSummary.vue';
import DashboardHealth from '../components/DashboardHealth.vue';
import DashboardInsights from '../components/DashboardInsights.vue';
import ScheduleDistribution from '../components/ScheduleDistribution.vue';
import LoadingStatus from '../components/LoadingStatus.vue';
import ResourcePeakReview from '../components/ResourcePeakReview.vue';

const props = defineProps({
  dashboard: { type: Object, required: true },
  status: Object, canManage: Boolean, pendingActions: Object,
});
defineEmits(['tasks', 'execution', 'record', 'detail', 'logs', 'queue', 'rerun']);

// Older snapshots can lack the breakdown. Do not show missing counts as zeros.
const hasDistribution = computed(() => {
  const { total, running, paused, stopped, invalid } = props.dashboard.summary;
  const counts = [running, paused, stopped, invalid];
  return props.dashboard.loaded && counts.every(count => Number.isInteger(count) && count >= 0)
    && running + paused + stopped + invalid === total;
});
</script>

<style scoped>
.dashboard-overview, .dashboard-panels { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--page-gap); align-items: start; }
@media (min-width: 1100px) {
  .with-distribution { grid-template-columns: minmax(0, 1fr) max(282px, calc((100% - 3 * var(--page-gap)) / 4)); }
}
</style>
