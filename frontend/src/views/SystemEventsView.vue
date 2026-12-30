<template>
  <section class="panel events-workspace" aria-label="平台事件列表">
    <form class="event-form" aria-label="平台事件筛选" @submit.prevent="$emit('search')">
      <div class="event-filters">
        <label for="system-log-id">任务 ID
          <input id="system-log-id" v-model.trim="draft.systemids" class="input" list="system-id-options"
            type="search" maxlength="200" placeholder="输入编号或选择任务" autocomplete="off" />
        </label>
        <datalist id="system-id-options">
          <option v-for="item in systemLogs.ids" :key="item.id" :value="item.id" :label="item.name || item.id" />
        </datalist>
        <label>事件类型
          <select class="select" v-model="draft.kind">
            <option value="">全部类型</option>
            <option v-for="(label, id) in eventKinds" :key="id" :value="id">{{ label }}</option>
          </select>
        </label>
        <label for="system-log-start">开始日期
          <input id="system-log-start" v-model="draft.startDate" class="input" type="date" />
        </label>
        <label for="system-log-end">结束日期
          <input id="system-log-end" v-model="draft.endDate" class="input" type="date" />
        </label>
        <div class="filter-actions">
          <button class="btn primary" type="submit">搜索</button>
          <button class="btn" type="button" @click="$emit('reset')">清空</button>
          <button class="btn" type="button" :disabled="systemLogs.loading" @click="$emit('refresh')">刷新事件</button>
        </div>
      </div>
      <div class="event-options">
        <div role="group" aria-label="快捷日期" class="event-presets">
          <button v-for="(label, days) in periods" :key="days" type="button"
            :aria-pressed="isPeriod(Number(days))" @click="period(Number(days))">{{ label }}</button>
        </div>
        <span v-if="systemLogs.hasDraft" class="event-draft">
          筛选尚未应用 <button type="button" class="btn subtle" @click="$emit('revert')"><ActionIcon name="back" />撤销修改</button>
        </span>
      </div>
      <p v-if="systemLogs.validation" role="alert" class="inline-alert warning">{{ systemLogs.validation }}</p>
    </form>
    <div class="event-status">
      <h3>调度事件</h3>
      <span v-if="!systemLogs.loading && !systemLogs.error" role="status">本页 {{ rows.length }} 条</span>
      <span v-if="params.systemids" class="scope-id" :title="params.systemids">{{ params.systemids }}</span>
      <span v-if="params.kind">{{ eventKinds[params.kind] }}</span>
      <span v-if="params.startDate">{{ params.startDate === params.endDate ? params.startDate : params.startDate + ' 至 ' + params.endDate }}</span>
    </div>
    <LoadingStatus compact class="table-progress" :active="systemLogs.loading" label="正在更新平台事件…" />
    <p v-if="systemLogs.error" class="inline-alert danger event-error" role="alert">
      {{ systemLogs.error }} {{ rows.length ? '仍显示上次结果。' : '' }}
    </p>
    <div v-if="rows.length" class="event-list" :class="{ scrollable: rows.length > 10 }">
      <div class="event-line column-labels" aria-hidden="true">
        <span>任务 / 编号</span><span>事件类型</span><span>发生时间</span><span>事件摘要</span><span>操作</span>
      </div>
      <article v-for="item in rows" :key="item.key" class="event-row">
        <div class="event-line">
          <div class="event-name">
            <strong :title="item.name">{{ item.name }}</strong>
            <small v-if="item.name !== item.row.id" class="mono" :title="item.row.id">{{ item.row.id }}</small>
          </div>
          <span class="tag" :class="item.tone">{{ item.label }}</span>
          <time :title="item.row.datetime">{{ displayDateTime(item.row.datetime) }}</time>
          <p class="event-message" :title="item.message">{{ item.message }}</p>
          <div class="event-actions">
            <button class="btn subtle" type="button" @click="$emit('open', item.row)">详情</button>
            <button v-if="item.pid" class="btn subtle relate" type="button" :aria-expanded="expanded === item.key"
              @click="expanded = expanded === item.key ? '' : item.key">关联排查</button>
          </div>
        </div>
        <div v-if="item.pid && expanded === item.key" role="group" aria-label="关联排查" class="related">
          <span class="mono">{{ item.pid }}</span>
          <button v-if="tasks.has(item.pid)" class="btn subtle" type="button" @click="$emit('detail', item.pid)"><ActionIcon name="task" />任务详情</button>
          <button v-for="(label, target) in links" :key="target" class="btn subtle" type="button"
            @click="$emit('investigate', {target, pid:item.pid, at:item.row.datetime})">{{ label }}</button>
        </div>
      </article>
    </div>
    <div v-else-if="!systemLogs.error && !systemLogs.loading" class="empty-state">
      <strong>{{ filtered ? '没有匹配的平台事件' : '暂无平台事件' }}</strong>
      <span>这里记录错过调度、并发跳过和调度器报错。任务执行结果可在执行记录中查看。</span>
      <div class="event-actions">
        <button v-if="params.systemids" class="btn" type="button"
          @click="$emit('investigate', {target:'history', pid:params.systemids, at:params.endDate ? params.endDate+' 12:00:00' : ''})">查看执行记录</button>
        <button v-if="filtered" type="button" class="btn subtle" @click="$emit('reset')"><ActionIcon name="close" />清空筛选</button>
      </div>
    </div>
    <Pagination v-if="rows.length || params.currentPage > 1" :busy="systemLogs.loading" :page="params.currentPage"
      :page-size="params.pagesize" :total="systemLogs.total" :exact="false" :has-more="systemLogs.hasMore"
      @page="$emit('page', $event)" @page-size="$emit('page-size', $event)" />
  </section>
</template>

<script setup>
import ActionIcon from '../components/ActionIcon.vue';
import { computed, ref, watch } from 'vue';
import Pagination from '../components/Pagination.vue';
import LoadingStatus from '../components/LoadingStatus.vue';
import { eventKinds } from '../investigationRoutes.js';
import { displayDateTime, recentDates } from '../timebase.js';

const props = defineProps({ systemLogs: { type: Object, required: true } });
const emit = defineEmits(['search', 'reset', 'revert', 'refresh', 'open', 'page', 'page-size', 'investigate', 'detail']);
const { draft, params } = props.systemLogs;
const periods = { 0: '全部日期', 1: '今天', 7: '近 7 天', 30: '近 30 天' };
const links = { history: '执行记录', queue: '执行队列', alerts: '通知告警' };
const summaries = {
  missed: '已错过允许的调度时间窗口。',
  concurrency: '达到并发上限，本次调度已跳过。',
  error: '调度器执行作业时报错，请结合执行记录排查。',
};
const filtered = computed(() => params.systemids || params.kind || params.startDate || params.endDate);
const tasks = computed(() => new Map(props.systemLogs.ids.map(item => [item.id, item.name || item.id])));
const expanded = ref('');
const rows = computed(() => props.systemLogs.rows.map((row, i) => {
  // The scheduler assigns manual requests a separate job ID. Prefer a literal
  // task ID on an exact match and retain the original job ID for inspection.
  const manual = row.id?.match(/^manual_(.+)_[a-f0-9]{32}$/)?.[1];
  const pid = tasks.value.has(row.id) ? row.id : manual || row.id;
  const kind = Object.hasOwn(eventKinds, row.kind) ? row.kind : 'other';
  return {
    row, key: row.logid || [row.id, row.datetime, i].join(':'), pid,
    name: tasks.value.get(pid) || row.name || pid,
    tone: { missed: 'warning', concurrency: 'warning', error: 'danger', other: 'info' }[kind],
    label: eventKinds[kind], message: summaries[kind] || row.systeminfo || '无附加说明',
  };
}));
watch(rows, items => { if (!items.some(item => item.key === expanded.value)) expanded.value = ''; });
function isPeriod(days) {
  if (!days) return !draft.startDate && !draft.endDate;
  const { start, end } = recentDates(days);
  return draft.startDate === start && draft.endDate === end;
}
function period(days) {
  const { start, end } = days ? recentDates(days) : { start: '', end: '' };
  Object.assign(draft, { startDate: start, endDate: end });
  emit('search', days);
}
</script>

<style scoped>
.events-workspace { container: events / inline-size; min-width: 0; }
.event-form { display: grid; gap: 14px; padding: var(--panel-padding); border-bottom: 1px solid var(--line); }
.event-filters { display: grid; grid-template-columns: minmax(0, 1.6fr) .85fr 1fr 1fr auto; align-items: end; gap: 14px; }
.event-filters label { display: grid; gap: 7px; min-width: 0; font-size: 13px; color: var(--muted-strong); }
.event-filters :is(input, select) { width: 100%; min-width: 0; }
.event-presets, .event-options, .event-status, .event-actions, .related {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px;
}
.event-options { font-size: 13px; color: var(--muted); gap: 8px 16px; }
.event-presets button { font-size: 13px; min-height: var(--compact-height); }
.event-presets { gap: 4px; }
.event-presets button {
  background: transparent; color: var(--muted-strong); border: 0; padding: 6px 10px; border-radius: var(--radius);
}
.event-presets button:hover { background: var(--row-hover); }
.event-presets button[aria-pressed=true] { background: var(--brand-soft); color: var(--brand-strong); }
.event-status { padding: 15px var(--panel-padding); color: var(--muted-strong); font-size: 13px; gap: 8px 16px; }
.event-status h3 { font-size: 16px; color: var(--ink-strong); margin: 0; }
.scope-id { font-family: var(--mono); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.event-error { margin-inline: var(--panel-padding); }
.event-line {
  display: grid; align-items: center; grid-template-columns: minmax(0,1fr) 96px 148px minmax(0,1.25fr) 160px;
  gap: 8px 14px; padding: 12px var(--panel-padding);
}
.scrollable { overflow: auto; max-height: min(72dvh, 960px); }
.column-labels { background: var(--panel-soft); color: var(--muted-strong); font-size: 13px; position: sticky; top: 0; z-index: 1; }
.column-labels > :last-child { text-align: right; padding-right: 12px; }
.event-row { border-top: 1px solid var(--line); }
.event-row:hover { background: var(--row-hover); }
.event-name { min-width: 0; }
.event-name :is(strong,small) { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.event-name small { color: var(--muted); margin-top: 3px; font-size: 12px; }
.event-line time { font-variant-numeric: tabular-nums; color: var(--muted-strong); font-size: 13px; }
.event-line .tag { justify-self: start; }
.event-message {
  margin: 0; color: var(--muted-strong); overflow-wrap: anywhere; font-size: 13px; line-height: 1.65;
  display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden;
}
.event-actions { justify-content: flex-end; }
.event-actions .btn, .related .btn { padding-inline: 10px; min-height: 34px; }
.related { padding: 12px var(--panel-padding); background: var(--panel-soft); }
.related span { font-size: 13px; margin-right: auto; overflow-wrap: anywhere; }
@container events (max-width: 920px) {
  .event-filters { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .event-filters .filter-actions { grid-column: 1 / -1; }
  .event-line { grid-template-columns: minmax(0,1fr) 94px 155px; grid-template-areas: 'name kind time' 'info info actions'; }
  .event-name { grid-area: name; }
  .event-line time { grid-area: time; justify-self: end; }
  .event-line .tag { grid-area: kind; }
  .event-message { grid-area: info; }
  .event-actions { grid-area: actions; }
  .column-labels { display: none; }
}
@container events (max-width: 610px) {
  .event-line { grid-template-areas: 'name kind' 'info info' 'time actions'; grid-template-columns: minmax(0, 1fr) auto; }
  .event-line .tag { justify-self: end; }
  .event-line time { justify-self: start; }
  .event-actions .btn, .event-options button, .related .btn { min-height: 38px; font-size: 13px; }
  .event-presets button { padding: 5px 8px; }
  .related span { width: 100%; }
  :deep(.pagination) { flex-wrap: wrap; }
}
@container events (max-width: 390px) {
  .event-filters { gap: 10px; }
  .event-filters input { padding-inline: 7px; font-size: 13px; }
  .event-filters .filter-actions { flex-wrap: wrap; }
  .event-line { grid-template-areas: 'name kind' 'info info' 'time time' 'actions actions'; }
  .event-actions { justify-content: start; }
}
@container events (max-width: 335px) {
  .event-filters { grid-template-columns: minmax(0,1fr); }
}
</style>
