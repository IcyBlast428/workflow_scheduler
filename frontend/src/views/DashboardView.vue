<template>
  <div class="dashboard-overview">
    <LoadingStatus v-if="dashboard.loading && !dashboard.loaded" :active="dashboard.loading" label="正在读取总览…" />
    <div v-if="dashboard.error" class="error-state" role="alert">{{ dashboard.error }}</div>
    <template v-if="!dashboard.error || dashboard.loaded">
      <DashboardSummary :loaded="dashboard.loaded" :summary="dashboard.summary" @tasks="$emit('tasks', $event)" />
      <ResourcePeakReview
        :metrics="dashboard.cpu_timeline"
        :loaded="dashboard.loaded"
        @execution="(runId, history) => $emit('execution', runId, history)"
      />
    </template>
  </div>
</template>

<script setup>
import DashboardSummary from '../components/DashboardSummary.vue';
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
