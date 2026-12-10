<template>
  <div class="dashboard-overview">
    <LoadingStatus v-if="dashboard.loading && !dashboard.loaded" :active="dashboard.loading" label="正在读取总览…" />
    <div v-if="dashboard.error" class="error-state" role="alert">{{ dashboard.error }}</div>
    <template v-if="!dashboard.error || dashboard.loaded">
      <DashboardSummary :loaded="dashboard.loaded" :summary="dashboard.summary" @tasks="$emit('tasks', $event)" />
      <ClusterOverview v-if="dashboard.cluster"
        :cluster="dashboard.cluster" :stale="Boolean(dashboard.error)"
        @execution="(runId, history) => $emit('execution', runId, history)" />
      <ResourcePeakReview v-else-if="dashboard.loaded"
        :metrics="dashboard.cpu_timeline"
        :loaded="dashboard.loaded"
        @execution="(runId, history) => $emit('execution', runId, history)"
      />
    </template>
  </div>
</template>

<script setup>
import DashboardSummary from '../components/DashboardSummary.vue';
import ClusterOverview from '../components/ClusterOverview.vue';
import LoadingStatus from '../components/LoadingStatus.vue';
import ResourcePeakReview from '../components/ResourcePeakReview.vue';

defineProps({
  dashboard: { type: Object, required: true },
});
defineEmits(['tasks', 'execution']);
</script>

<style scoped>
.dashboard-overview { display: grid; gap: 12px; }
</style>
