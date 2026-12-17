<template>
  <div class="dashboard-insights">
    <div class="insight-column">
      <ExecutionTrend v-if="insights.trend?.length" :hours="insights.trend" @logs="$emit('logs', $event)" />
      <section v-else class="surface-card" aria-labelledby="trend-unavailable">
        <h2 id="trend-unavailable">执行趋势</h2>
        <p class="empty">暂时无法读取执行趋势</p>
      </section>

      <section class="surface-card recent-runs" aria-labelledby="recent-runs">
        <header>
          <h2 id="recent-runs">最近执行</h2>
          <button type="button" class="more" @click="$emit('logs')">近 7 天记录</button>
        </header>
        <ul v-if="insights.recent?.length">
          <li v-for="run in insights.recent" :key="run.run_id + run.end_time">
            <button type="button" class="entry run" @click="$emit('record', run)">
              <span class="name" :title="run.name">{{ run.name }}</span>
              <span class="result" :class="exitClass(run.last_status)">{{ exitLabel(run.last_status) }}</span>
              <time :title="displayDateTime(run.end_time)">{{ when(run.end_time) }}</time>
              <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m6 4 4 4-4 4" /></svg>
            </button>
          </li>
        </ul>
        <p v-else class="empty">{{ insights.recent ? '暂无已结束的执行记录' : '暂时无法读取最近执行' }}</p>
      </section>
    </div>

    <div class="insight-column">
      <section class="surface-card alerts" :class="{ urgent: summary.failed_jobs || summary.invalid }" aria-labelledby="dashboard-failures">
        <header>
          <h2 id="dashboard-failures">异常任务</h2>
          <button v-if="summary.failed_jobs" type="button" class="more" @click="$emit('tasks', 'failed')">
            {{ summary.failed_jobs > insights.failures?.length ? '查看全部 ' + summary.failed_jobs + ' 项' : '异常列表' }}
          </button>
        </header>
        <ul v-if="insights.failures?.length">
          <li v-for="task in insights.failures" :key="task.pid" class="failure-row">
            <button type="button" class="entry failure" @click="inspect(task)">
              <span class="identity">
                <span class="name" :title="task.name">{{ task.name }}</span>
                <span class="description">
                  <span :class="exitClass(task.last_status)">{{ exitLabel(task.last_status) }}</span>
                  <b v-if="task.failed_times >= 2" class="streak">连败 {{ task.failed_times }} 次</b>
                  <time v-if="task.end_time" :title="displayDateTime(task.end_time)">{{ when(task.end_time) }}</time>
                </span>
              </span>
              <span class="action">{{ hasRecord(task) ? '查看日志' : '查看任务' }}</span>
            </button>
            <div v-if="hasRecord(task)" class="failure-actions">
              <button type="button" @click="$emit('detail', task.pid)">查看任务</button>
              <button v-if="canManage" type="button" :disabled="pendingActions?.[task.pid]" @click="$emit('rerun', task)">重新执行</button>
            </div>
          </li>
        </ul>
        <p v-else class="empty quiet">{{ insights.failures ? '暂无执行异常的任务' : '暂时无法读取异常任务' }}</p>
        <button v-if="summary.invalid" type="button" class="config" @click="$emit('tasks', 'invalid')">
          <span>{{ summary.invalid }} 个任务配置异常</span>查看列表 →
        </button>
      </section>

      <section class="surface-card upcoming" aria-labelledby="upcoming">
        <header>
          <h2 id="upcoming">即将执行</h2>
          <button type="button" class="more" @click="$emit('tasks', summary.running ? 'enabled' : '')">
            {{ summary.running ? '已启用的任务' : '管理任务' }}
          </button>
        </header>
        <ul v-if="insights.upcoming?.length">
          <li v-for="task in insights.upcoming" :key="task.pid">
            <button type="button" class="entry schedule" @click="$emit('detail', task.pid)">
              <span class="schedule-time">
                <time :title="displayDateTime(task.next_run_time)">{{ when(task.next_run_time) }}</time>
                <span>{{ until(task.next_run_time) }}</span>
              </span>
              <span class="name" :title="task.name">{{ task.name }}</span>
              <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m6 4 4 4-4 4" /></svg>
            </button>
          </li>
        </ul>
        <div v-else class="empty no-plans">
          <svg viewBox="0 0 28 28" aria-hidden="true">
            <path d="M12 23H6a3 3 0 0 1-3-3V8a3 3 0 0 1 3-3h14a3 3 0 0 1 3 3v4M8 3v5m10-5v5M3 11h14" />
            <circle cx="20" cy="20" r="6" /><path d="M20 17v3l2 1" />
          </svg>
          {{ !insights.upcoming ? '暂时无法读取计划' : summary.running ? '暂无可预览的下次执行时间' : '暂无已启用的调度计划' }}
        </div>
      </section>
    </div>
  </div>
</template>

<script setup>
import ExecutionTrend from './ExecutionTrend.vue';
import { exitClass, exitLabel } from '../executionLabels.js';
import { displayDateTime, timestamp } from '../timebase.js';

const props = defineProps({
  insights: { type: Object, required: true },
  summary: { type: Object, required: true },
  canManage: Boolean, pendingActions: Object,
});
const emit = defineEmits(['record', 'detail', 'tasks', 'logs', 'rerun']);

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
.dashboard-insights, .insight-column {
  display: grid;
  gap: var(--page-gap);
  grid-template-columns: minmax(0, 1fr);
}
.dashboard-insights { grid-template-columns: minmax(0, 3fr) minmax(340px, 2fr); }
.insight-column { align-content: start; }
.alerts.urgent {
  border-color: color-mix(in srgb, var(--danger) 33%, var(--line));
  background-image: linear-gradient(135deg, color-mix(in srgb, var(--danger) 6%, transparent), transparent 75%);
}
.urgent h2::before { content: ''; display: inline-block; width: 7px; height: 7px; background: var(--danger); border-radius: 50%; margin: 0 8px 2px 0; }
.alerts .quiet { padding-block: 10px 0; justify-content: start; }
.streak { padding: 1px 6px; background: var(--danger-soft); color: var(--danger); border-radius: 5px; }
.failure-row { display: flex; align-items: center; column-gap: 14px; }
.failure-row .entry { flex: 1; min-width: 0; }
.failure-actions { display: flex; gap: 12px; flex: none; }
.failure-actions button { color: var(--muted-strong); font-size: 12px; min-height: 34px; }
.failure-actions button:enabled:hover { text-decoration: underline; color: var(--brand-strong); }
section:not(.execution-trend) {
  container-type: inline-size;
  display: flex;
  flex-direction: column;
  min-width: 0;
  font-size: 13px;
}
header, .entry, .config, .description { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
header { min-height: 28px; }
h2 { margin: 0; font-size: 16px; font-weight: 600; }
ul { margin: 8px 0 -6px; padding: 0; list-style: none; }
li + li { border-top: 1px solid var(--line); }
button { border: 0; border-radius: var(--radius); background: transparent; padding: 0; color: inherit; font: inherit; }
.more, .action { font-size: 13px; font-weight: 500; color: var(--brand-strong); white-space: nowrap; }
.more { min-height: 32px; }
.more::after { content: ' →'; }
.entry { width: calc(100% + 16px); margin-inline: -8px; padding: 10px 8px; min-height: 46px; text-align: left; }
.entry:is(:hover, :focus-visible) { background: var(--row-hover); }
.more:hover, .entry:hover .action, .config:hover { text-decoration: underline; text-underline-offset: 3px; }
.name { color: var(--ink-strong); overflow: hidden; white-space: nowrap; text-overflow: ellipsis; font-weight: 500; }
svg { width: 16px; height: 16px; color: var(--muted); fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; flex: none; }
time { white-space: nowrap; color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.run .name, .schedule .name { flex: 1; }
.run time { min-width: 116px; text-align: right; }
.result { padding: 3px 9px; border-radius: 6px; background: var(--panel-soft); color: var(--muted-strong); font-size: 12px; }
.result.success { color: var(--success); background: var(--success-soft); }
.result.danger { background: var(--danger-soft); }
.result.warning { background: var(--warning-soft); }
.warning { color: var(--warning); }
.danger { color: var(--danger); }
.identity { min-width: 0; display: grid; gap: 6px; }
.description { flex-wrap: wrap; justify-content: start; font-size: 12px; gap: 2px 10px; }
.config { margin-top: 14px; padding: 10px; background: var(--warning-soft); color: var(--warning-ink); font-size: 12px; }
.schedule-time { display: grid; min-width: 116px; gap: 4px; font-size: 12px; color: var(--muted); }
.schedule time { color: var(--active); font-weight: 600; }
.empty { flex: 1; display: flex; align-items: center; justify-content: center; margin: 0; padding: 22px 0; font-size: 13px; color: var(--muted); }
.no-plans { flex-direction: column; gap: 12px; }
.no-plans svg { width: 30px; height: 30px; stroke-width: 1.4; }
@container (max-width: 460px) {
  .failure-row { display: block; }
  .failure-actions { justify-content: end; margin-top: -6px; }
  .run { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; gap: 5px 8px; }
  .run time { grid-column: 1; grid-row: 2; text-align: left; }
  .run .result, .run svg { grid-row: span 2; }
  .schedule { gap: 8px; }
  .schedule-time { min-width: 0; }
}
@media (max-width: 1040px) {
  .dashboard-insights { grid-template-columns: minmax(0, 1fr); }
  .insight-column { display: contents; }
  .alerts.urgent { order: -1; }
}
</style>
