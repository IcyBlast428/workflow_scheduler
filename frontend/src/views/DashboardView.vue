<template>
  <div class="dashboard-overview" @focusin="layoutPinned = true" @pointerdown="layoutPinned = true">
    <LoadingStatus v-if="dashboard.loading && !dashboard.loaded" :active="dashboard.loading" label="正在读取总览…" />
    <div v-if="dashboard.error" class="error-state" role="alert">{{ dashboard.error }}</div>
    <template v-if="!dashboard.error || dashboard.loaded">
      <DashboardSummary :loaded="dashboard.loaded" :summary="dashboard.summary" :insights="insights"
        :task-counts="legacy" :can-manage="canManage"
        @tasks="$emit('tasks', $event)" @logs="$emit('logs', $event)" @queue="$emit('queue')" />

      <template v-for="panel in panels" :key="panel">
        <div v-if="panel === 'chart'" class="dashboard-resources" role="region" :aria-label="resources ? '资源使用' : '执行趋势'">
          <div class="surface-card dashboard-chart">
            <header class="chart-head" :class="{ folded: hideTrend }">
              <h2 v-if="legacy">资源使用</h2>
              <div v-else class="dashboard-tabs" role="group" aria-label="总览图表">
                <button type="button" :aria-pressed="!resources" @click="selectTrend">执行趋势</button>
                <button :ref="el => resourcesTab = el" type="button" :aria-pressed="resources" @click="chart = 'resources'">资源使用</button>
              </div>
              <span v-if="resources" class="resource-period">
                <svg viewBox="0 0 16 16" aria-hidden="true">
                  <circle cx="8" cy="8" r="6.25" /><path d="M8 4.5V8l2.5 1.5" />
                </svg>
                最近 1 小时
              </span>
              <template v-else-if="insights?.trend?.length">
                <Transition name="trend-range">
                  <div v-if="!hideTrend" class="dashboard-tabs range" role="group" aria-label="趋势范围">
                    <button v-for="value in ranges" :key="value" type="button"
                      :aria-pressed="value === days" @click="days = value">{{ value ? value + ' 天' : '24 小时' }}</button>
                  </div>
                </Transition>
                <button type="button" class="btn subtle fold-chart"
                  :aria-expanded="!hideTrend" aria-controls="dashboard-trend" @click="folded = !hideTrend">
                  {{ hideTrend ? '展开趋势' : '收起趋势' }}<ActionIcon :name="hideTrend ? 'down' : 'up'" />
                </button>
              </template>
            </header>
            <ResourcePeakReview v-if="resources" :metrics="dashboard.cpu_timeline" :timeline="timeline" />
            <ExecutionTrend v-if="insights?.trend?.length" id="dashboard-trend" v-show="!resources && !hideTrend"
              :active="!resources && !hideTrend"
              :days="days" :hours="insights.trend" @logs="$emit('logs', $event)" />
            <p v-else-if="!resources" class="chart-placeholder" role="status">
              {{ dashboard.loaded ? '暂时无法读取执行趋势' : '正在读取执行趋势…' }}
            </p>
          </div>
          <ResourceRuns v-if="reviewing" :timeline="timeline" @clear="clearSelection"
            @execution="(runId, history) => $emit('execution', runId, history)" />
        </div>

        <DashboardInsights v-else-if="insights" v-show="!reviewing" :insights="insights" :summary="dashboard.summary"
          :has-distribution="hasDistribution" :can-manage="canManage && !dashboard.error"
          :pending-actions="pendingActions" @rerun="$emit('rerun', $event)"
          @record="$emit('record', $event)" @detail="$emit('detail', $event)"
          @tasks="$emit('tasks', $event)" @logs="$emit('logs', $event)" />
        <ScheduleDistribution v-else-if="hasDistribution" class="surface-card" :summary="dashboard.summary"
          @tasks="$emit('tasks', $event)" />
      </template>
    </template>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import ActionIcon from '../components/ActionIcon.vue';
import DashboardSummary from '../components/DashboardSummary.vue';
import DashboardInsights from '../components/DashboardInsights.vue';
import ExecutionTrend from '../components/ExecutionTrend.vue';
import ScheduleDistribution from '../components/ScheduleDistribution.vue';
import LoadingStatus from '../components/LoadingStatus.vue';
import ResourcePeakReview from '../components/ResourcePeakReview.vue';
import ResourceRuns from '../components/ResourceRuns.vue';
import { useResourceTimeline } from '../composables/useResourceTimeline.js';
import { useViewPreference } from '../composables/useViewPreference.js';

const props = defineProps({
  dashboard: { type: Object, required: true },
  canManage: Boolean, pendingActions: Object,
});
defineEmits(['tasks', 'execution', 'record', 'detail', 'logs', 'queue', 'rerun']);

const ranges = [0, 7, 30];
const days = useViewPreference('dashboard.days', 0, ranges);
const chart = useViewPreference('dashboard.chart', 'trend', ['trend', 'resources']);
const resourcesTab = ref(null);
const insights = computed(() => props.dashboard.insights);
// Keep DOM and keyboard order together. A new incident can take priority until
// the user starts inspecting the dashboard, including a cached previous visit.
const panels = ref(['chart', 'tasks']);
const folded = useViewPreference('dashboard.folded', null);
const autoFold = ref(false);
const layoutPinned = ref(false);
const hasIssues = computed(() => {
  const { failed_jobs, invalid } = props.dashboard.summary;
  return Boolean(insights.value && (failed_jobs || invalid || insights.value.failures?.length));
});
watch(hasIssues, priority => {
  if (layoutPinned.value) return;
  panels.value = priority ? ['tasks', 'chart'] : ['chart', 'tasks'];
  // A count can survive a failed preview read. Keep the usable chart open then.
  const hasPreview = Boolean(insights.value?.failures?.length || props.dashboard.summary.invalid);
  autoFold.value = priority && hasPreview && window.matchMedia('(max-width: 760px)').matches;
}, { immediate: true });
const legacy = computed(() => props.dashboard.loaded && !insights.value);
const resources = computed(() => legacy.value || chart.value === 'resources');
const hideTrend = computed(() => !resources.value && (folded.value ?? autoFold.value) && !!insights.value?.trend?.length);
function selectTrend() {
  // A second click opens the current chart. Switching tabs preserves its fold.
  if (!resources.value && hideTrend.value) folded.value = false;
  chart.value = 'trend';
}
const timeline = useResourceTimeline(computed(() => props.dashboard.cpu_timeline));
const reviewing = computed(() => resources.value && Boolean(timeline.selected));

function clearSelection() {
  timeline.clear();
  resourcesTab.value?.focus({ preventScroll: true });
}

// Older snapshots can lack the breakdown. Do not show missing counts as zeros.
const hasDistribution = computed(() => {
  const { total, running, paused, stopped, invalid } = props.dashboard.summary;
  const counts = [running, paused, stopped, invalid];
  return props.dashboard.loaded && counts.every(count => Number.isInteger(count) && count >= 0)
    && running + paused + stopped + invalid === total;
});
</script>

<style scoped>
.dashboard-overview {
  container: overview / inline-size;
  --chart-gold: #f3c36b;
  --overview-action-width: 110px;
  --resource-inset: clamp(218px, 23%, 310px);
  --resource-end: 18px;
  --cpu-line: var(--chart-gold);
  --memory-line: var(--resource-blue, #6bcff5);
  --chart-height: clamp(155px, 20vh, 255px);
  --dashboard-accent: var(--chart-gold);
  font-variant-numeric: tabular-nums;
}
html[data-theme='light'] .dashboard-overview {
  --chart-gold: inherit;
  --resource-blue: #087ca7;
  --dashboard-accent: var(--brand);
}
.dashboard-overview, .dashboard-resources {
  display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--page-gap); align-items: start;
}
.dashboard-chart { min-width: 0; }
.chart-head { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: start; gap: 8px 16px; margin-bottom: 16px; }
.chart-head.folded { margin-bottom: 0; }
.fold-chart, .resource-period { grid-column: -2; grid-row: 1; justify-self: end; }
.fold-chart { white-space: nowrap; }
h2 { font-size: 17px; margin: 0; }
.dashboard-overview :deep(.dashboard-tabs) { display: flex; flex-wrap: wrap; gap: 4px clamp(18px, 2vw, 36px); }
.dashboard-overview :deep(.dashboard-tabs button) {
  position: relative; background: none; border: none; font-size: clamp(16px, 1.2vw, 18px);
  min-height: 38px; padding: 0 0 9px; color: var(--muted-strong); white-space: nowrap;
}
.dashboard-overview :deep(.dashboard-tabs button[aria-pressed=true]) { font-weight: 600; color: var(--ink-strong); }
.dashboard-overview :deep(.dashboard-tabs button[aria-pressed=true]::after) {
  content: ''; position: absolute; inset: auto 0 0; height: 3px; border-radius: 1px; background: var(--dashboard-accent);
}
.dashboard-overview :deep(.dashboard-tabs button:hover),
.dashboard-overview .dashboard-tabs.range button[aria-pressed=true] { color: var(--dashboard-accent); }
.dashboard-overview .dashboard-tabs.range { grid-area: 1 / 2; justify-self: end; column-gap: 21px; flex-wrap: nowrap; }
.trend-range-enter-active, .trend-range-leave-active { transition: clip-path 150ms ease, opacity 150ms ease; }
.trend-range-enter-from, .trend-range-leave-to { clip-path: inset(0 0 0 100%); opacity: 0; }
.trend-range-leave-active { pointer-events: none; }
@media (prefers-reduced-motion: reduce) {
  .trend-range-enter-active, .trend-range-leave-active { transition: none; }
}
.dashboard-overview .dashboard-tabs.range button { font-size: 14px; }
.resource-period { display: flex; align-items: center; gap: 7px; color: var(--muted-strong); font-size: 13px; padding-bottom: 9px; }
.resource-period svg { width: 16px; height: 16px; stroke: currentColor; fill: none; stroke-width: 1.4; stroke-linecap: round; }
.chart-placeholder { color: var(--muted); font-size: 13px; padding: 28px 0; text-align: center; }
@media (max-width: 760px) {
  .dashboard-overview { --chart-height: 148px; }
  .dashboard-overview :deep(.dashboard-tabs) { column-gap: 14px; }
  .dashboard-overview :deep(.dashboard-tabs button) { font-size: 14px; }
  .dashboard-overview .dashboard-tabs.range button { font-size: 13px; }
  .chart-head { margin-bottom: 10px; }
  .resource-period { gap: 4px; font-size: 12px; }
}
@container overview (max-width: 720px) {
  .dashboard-resources { --resource-inset: 38px; --resource-end: 14px; }
}
@container overview (max-width: 515px) {
  .chart-head { grid-template-columns: minmax(0, 1fr) auto; column-gap: 8px; }
  .fold-chart { grid-row: 2; }
  .dashboard-overview .dashboard-tabs.range { grid-area: 2 / 1; column-gap: 14px; }
}
@media (max-width: 420px) {
  .dashboard-overview :deep(.dashboard-tabs) { column-gap: 12px; }
  .chart-head { column-gap: 8px; }
}
</style>
