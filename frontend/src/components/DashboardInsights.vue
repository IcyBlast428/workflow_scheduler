<template>
  <section class="surface-card dashboard-insights" :aria-label="current.label" @focusin="pinned = tab">
    <header>
      <div class="dashboard-tabs" role="group" aria-label="任务信息">
        <button v-for="item in tabs" :key="item.id" type="button" :aria-pressed="tab === item.id"
          @click="chosen = item.id">
          {{ item.label }}<span v-if="item.id === 'failures' && summary.failed_jobs" class="count">{{ summary.failed_jobs }}</span>
          <i v-if="item.id === 'failures' && summary.invalid" class="invalid" :title="summary.invalid + ' 个任务配置异常'" />
        </button>
      </div>
      <button v-if="tab === 'failures' && summary.failed_jobs" type="button" class="btn subtle more" @click="$emit('tasks', 'failed')">
        <ActionIcon name="list" />
        {{ summary.failed_jobs > insights.failures?.length ? '查看全部 ' + summary.failed_jobs + ' 项' : '异常列表' }}
      </button>
      <button v-else-if="tab === 'recent'" type="button" class="btn subtle more" @click="$emit('logs')">
        <ActionIcon name="history" />近 7 天记录
      </button>
      <button v-else-if="tab === 'upcoming'" type="button" class="btn subtle more" @click="$emit('tasks', summary.running ? 'enabled' : '')">
        <ActionIcon name="task" />
        {{ summary.running ? '已启用的任务' : '管理任务' }}
      </button>
    </header>

    <template v-if="tab === 'failures'">
      <ul v-if="insights.failures?.length">
        <li v-for="task in visibleFailures" :key="task.pid" class="failure-row">
          <button type="button" class="entry failure action-row" @click="inspect(task)">
            <span class="identity">
              <i class="marker" :class="exitClass(task.last_status)" aria-hidden="true">!</i>
              <span class="name" :title="task.name">{{ task.name }}</span>
            </span>
            <span class="description">
              {{ exitLabel(task.last_status) }}
              <b v-if="task.failed_times >= 2" class="streak">连败 {{ task.failed_times }} 次</b>
            </span>
            <time :title="displayDateTime(task.end_time)">{{ when(task.end_time) }}</time>
            <span class="btn subtle action">
              <ActionIcon :name="hasRecord(task) ? 'log' : 'task'" />{{ hasRecord(task) ? '查看日志' : '查看任务' }}
            </span>
          </button>
          <div v-if="hasRecord(task)" class="failure-actions">
            <button class="btn ghost icon-only" type="button" title="查看任务" aria-label="查看任务" @click="$emit('detail', task.pid)">
              <ActionIcon name="task" />
            </button>
            <button v-if="canManage" class="btn ghost icon-only" type="button" title="重新执行" aria-label="重新执行"
              :disabled="pendingActions?.[task.pid]" @click="$emit('rerun', task)">
              <ActionIcon name="retry" />
            </button>
          </div>
        </li>
        <li v-if="insights.failures.length > previewLimit" class="more-failures">
          <button type="button" class="btn ghost" :aria-expanded="showAll" @click="showAll = !showAll">
            {{ showAll ? '收起' : '再看 ' + (insights.failures.length - previewLimit) + ' 项异常' }}
            <ActionIcon :name="showAll ? 'up' : 'down'" />
          </button>
        </li>
      </ul>
      <p v-else-if="!confirmedClear || !summary.invalid" class="empty">
        <svg v-if="confirmedClear" viewBox="0 0 20 20" aria-hidden="true">
          <circle cx="10" cy="10" r="8" /><path d="m6 10 3 3 5-6" />
        </svg>
        {{ confirmedClear ? '暂无执行异常的任务' : '暂时无法读取异常任务' }}
      </p>
      <button v-if="summary.invalid" type="button" class="config action-row" @click="$emit('tasks', 'invalid')">
        <span class="identity"><i class="marker warning" aria-hidden="true">!</i>{{ summary.invalid }} 个任务配置异常</span>
        <span class="btn subtle action"><ActionIcon name="list" />查看列表</span>
      </button>
    </template>

    <template v-else-if="tab === 'recent'">
      <ul v-if="insights.recent?.length">
        <li v-for="run in insights.recent" :key="run.run_id + run.end_time">
          <button type="button" class="entry run action-row" @click="$emit('record', run)">
            <span class="identity">
              <i class="marker" :class="exitClass(run.last_status)" aria-hidden="true"></i>
              <span class="name" :title="run.name">{{ run.name }}</span>
            </span>
            <span class="description" :class="exitClass(run.last_status)">{{ exitLabel(run.last_status) }}</span>
            <time :title="displayDateTime(run.end_time)">{{ when(run.end_time) }}</time>
            <span class="btn subtle action"><ActionIcon name="log" />查看日志</span>
          </button>
        </li>
      </ul>
      <p v-else class="empty">{{ insights.recent ? '暂无已结束的执行记录' : '暂时无法读取最近执行' }}</p>
    </template>

    <template v-else-if="tab === 'upcoming'">
      <ul v-if="insights.upcoming?.length">
        <li v-for="task in insights.upcoming" :key="task.pid">
          <button type="button" class="entry schedule action-row" @click="$emit('detail', task.pid)">
            <span class="identity">
              <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="8" /><path d="M10 5v5l3 2" /></svg>
              <span class="name" :title="task.name">{{ task.name }}</span>
            </span>
            <span class="description">{{ until(task.next_run_time) }}</span>
            <time :title="displayDateTime(task.next_run_time)">{{ when(task.next_run_time) }}</time>
            <span class="btn subtle action"><ActionIcon name="task" />查看任务</span>
          </button>
        </li>
      </ul>
      <p v-else class="empty">{{ !insights.upcoming ? '暂时无法读取计划' : summary.running ? '暂无可预览的下次执行时间' : '暂无已启用的调度计划' }}</p>
    </template>

    <template v-else>
      <DashboardSummary loaded task-counts compact :summary="summary" @tasks="$emit('tasks', $event)" />
      <ScheduleDistribution v-if="hasDistribution" :summary="summary" @tasks="$emit('tasks', $event)" />
    </template>
  </section>
</template>

<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import { computed, ref } from 'vue';
import ActionIcon from './ActionIcon.vue';
import DashboardSummary from './DashboardSummary.vue';
import ScheduleDistribution from './ScheduleDistribution.vue';
import { exitClass, exitLabel } from '../executionLabels.js';
import { displayDateTime, timestamp } from '../timebase.js';

const props = defineProps({
  insights: { type: Object, required: true },
  summary: { type: Object, required: true },
  hasDistribution: Boolean, canManage: Boolean, pendingActions: Object,
});
const emit = defineEmits(['record', 'detail', 'tasks', 'logs', 'rerun']);
const previewLimit = 3;
const showAll = ref(false);
const confirmedClear = computed(() => props.summary.failed_jobs === 0 && props.insights.failures?.length === 0);
const visibleFailures = computed(() => showAll.value ? props.insights.failures : props.insights.failures?.slice(0, previewLimit));
const tabs = [
  { id: 'failures', label: '异常任务' }, { id: 'recent', label: '最近执行' },
  { id: 'upcoming', label: '即将执行' }, { id: 'counts', label: '任务概况' },
];
// Keep the selected tab stable during background refreshes.
const pinned = ref('');
const chosen = useViewPreference('dashboard.tasks', '', tabs.map(item => item.id));
const tab = computed(() => chosen.value || pinned.value || (confirmedClear.value && !props.summary.invalid &&
  props.insights.recent?.length ? 'recent' : 'failures'));
const current = computed(() => tabs.find(item => item.id === tab.value));

function when(value) {
  const time = displayDateTime(value);
  const now = props.insights.as_of;
  if (!now || time.slice(0, 4) !== now.slice(0, 4)) return time;
  return time.slice(0, 10) === now.slice(0, 10) ? '今天 ' + time.slice(11) : time.slice(5);
}
function until(value) {
  const minutes = Math.ceil((timestamp(value) - timestamp(props.insights.as_of)) / 60000);
  if (!Number.isFinite(minutes) || minutes <= 0) return '';
  if (minutes === 1) return '1 分钟内';
  if (minutes < 60) return '约 ' + minutes + ' 分钟后';
  if (minutes < 1440) return '约 ' + Number((minutes / 60).toFixed(1)) + ' 小时后';
  return '约 ' + Number((minutes / 1440).toFixed(1)) + ' 天后';
}
function hasRecord(task) {
  return task.run_id && task.end_time;
}
function inspect(task) {
  if (hasRecord(task)) emit('record', task);
  else emit('detail', task.pid);
}
</script>

<style scoped>
.dashboard-insights {
  --edge-offset: calc(-1 * var(--panel-padding));
  display: grid; grid-template-columns: minmax(0, 1fr); min-width: 0;
}
/* Extend the row hit area and dividers to the frame while keeping content aligned with the tabs. */
header, ul, .config { margin: 0 var(--edge-offset); }
ul:last-child, .config { margin-bottom: var(--edge-offset); }
ul:last-child li:last-child, .config { border-radius: 0 0 calc(var(--panel-radius) - 1px) calc(var(--panel-radius) - 1px); }
header, .config, .identity, .description, .failure-actions, .empty { display: flex; align-items: center; gap: 12px; }
header { flex-wrap: wrap; justify-content: space-between; gap: 8px 12px; padding-inline: var(--panel-padding); border-bottom: 1px solid var(--line); }
.action-row { border: 0; background: transparent; color: inherit; text-align: start; padding: 10px var(--panel-padding); min-height: 54px; }
.action-row:focus-visible { outline-offset: -3px; }
.count { margin-left: 6px; color: var(--danger); }
.invalid { width: 6px; height: 6px; background: var(--warning); display: inline-block; border-radius: 50%; vertical-align: top; margin-left: 4px; }
.more { margin: 0 0 8px auto; }
.more-failures { text-align: center; padding: 4px; }
.more-failures button { font-size: 13px; color: var(--muted-strong); }
.more, .action { min-width: var(--overview-action-width); }
ul { padding: 0; list-style: none; }
li + li, :is(ul, .empty) + .config { border-top: 1px solid var(--line); }
.entry {
  display: grid; gap: 12px; align-items: center; width: 100%; min-width: 0; text-align: left;
  grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr) minmax(130px, 1fr) auto;
}
.config { justify-content: space-between; }
.failure-row { display: grid; grid-template-columns: minmax(0, 1fr) auto; }
.failure-actions { gap: 2px; padding-inline-end: var(--panel-padding); }
.identity svg, .empty svg { width: 18px; height: 18px; fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; flex: none; }
.identity { min-width: 0; color: var(--ink-strong); font-weight: 600; }
.identity svg { color: var(--active); }
.name { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.marker {
  display: inline-grid; place-items: center; flex: none; width: 17px; height: 17px;
  background: var(--muted); color: var(--bg); border-radius: 50%; font: bold 13px/1 var(--sans);
}
.run .marker { width: 9px; height: 9px; }
.marker.success { background: var(--success); }
.marker.danger { background: var(--danger); }
.marker.warning { background: var(--warning); }
.description { flex-wrap: wrap; gap: 3px 8px; color: var(--muted-strong); overflow-wrap: anywhere; }
.description.success { color: var(--success); }
.streak { color: var(--danger); font-size: 12px; font-weight: 500; }
time { white-space: nowrap; color: var(--muted); font-size: 13px; }
li:is(:hover, :has(:focus-visible)), .config:is(:hover, :focus-visible) { background-color: var(--row-hover); }
.empty { justify-content: center; margin: 0; padding: 36px 0; color: var(--muted); }
.empty svg { color: var(--success); }
@container overview (width > 640px) {
  /* Align rows without a log with the two 34px controls and their 2px gap. */
  ul:has(.failure-actions) { --tools-width: calc(70px + var(--panel-padding)); }
  .failure-actions { width: var(--tools-width); justify-content: end; }
  .failure:only-child { padding-inline-end: calc(var(--panel-padding) + var(--tools-width, 0px)); }
}
@container overview (max-width: 800px) {
  .entry, .config { font-size: 13px; }
  .identity { gap: 8px; }
  .entry { grid-template-columns: minmax(0, 1fr) minmax(0, .8fr) auto auto; gap: 8px; }
}
@container overview (max-width: 640px) {
  .action { min-width: 0; }
  .entry { grid-template-columns: minmax(0, 1fr) auto; gap: 3px 10px; }
  .entry time { grid-row: 2; font-size: 12px; }
  .entry .action { grid-column: 2; grid-row: 1 / 4; }
  .entry .description { grid-column: 1; grid-row: 3; font-size: 12px; }
  .failure-row { display: block; position: relative; }
  .failure .action { grid-row: 1; }
  .failure-actions { position: absolute; bottom: 5px; right: 0; }
  .failure time, .failure .description { grid-column: 1 / -1; }
  .failure-row:has(.failure-actions) :is(time, .description) { margin-right: 80px; }
  .config { gap: 4px; }
  .empty { padding-block: 22px; font-size: 13px; }
}
@container overview (max-width: 460px) {
  .dashboard-insights .dashboard-tabs { width: 100%; justify-content: space-between; column-gap: 4px; }
  .more { width: 100%; }
}
@container overview (max-width: 385px) {
  .count { margin-left: 2px; }
}
@container overview (max-width: 325px) {
  .dashboard-insights .dashboard-tabs button { font-size: 13px; }
}
</style>
