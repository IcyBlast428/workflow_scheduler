<template>
  <TaskCards v-if="view === 'cards'" :rows="rows" :now="now" :action-props="rowActionProps" :action-listeners="rowActionListeners"
    :state-text="stateText" :state-class="stateClass" @detail="$emit('detail', $event)" @favorite="$emit('favorite', $event)" />
  <div v-else-if="view === 'grid'" class="task-grid-wrap">
    <ul class="task-grid" aria-label="任务网格">
      <li
        v-for="{ row, scheduleState } in gridRows"
        :key="row.id"
        class="task-grid-item"
        :data-result="exitClass(row.last_status)"
        :data-schedule-tone="scheduleState.tone"
        :title="`调度状态：${scheduleState.label}\n最近结果：${gridResult(row.last_status)}`"
      >
        <div class="task-grid-time">
          <time v-if="row.next_run_time" class="clip" :title="row.next_run_time">{{ row.next_run_time }}</time>
        </div>
        <div class="task-grid-content" :class="{ 'has-metadata': row.tags?.length }">
          <button class="task-name-link" type="button" :title="row.name" @click="$emit('detail', row)">
            <span class="task-grid-name">{{ row.name }}</span>
          </button>
          <span v-if="row.tags?.length" class="task-grid-tags clip" :title="row.tags.join('、')">{{ row.tags.join(' · ') }}</span>
        </div>
        <TaskRowActions v-bind="rowActionProps(row)" v-on="rowActionListeners" />
      </li>
    </ul>
  </div>
  <div v-else class="table-wrap task-table-wrap">
    <table class="task-table" :class="[density, ...['group','pending','failed'].filter(key=>!columns.includes(key)).map(key=>'hide-'+key)]">
      <colgroup>
        <col class="col-name" />
        <col class="col-group" />
        <col class="col-status" />
        <col class="col-pending" />
        <col class="col-result" :class="{ 'with-recent': showRecent }" />
        <col class="col-failed" />
        <col class="col-next" />
        <col class="col-actions" />
      </colgroup>
      <thead>
        <tr>
          <th>
            <div class="name-heading">
              <label v-if="canOperate" :title="pageHint">
                <input type="checkbox" aria-label="全选本页可调度任务" :aria-description="pageHint"
                  :checked="pageSelected" :indeterminate="partialPage"
                  :disabled="busy || !eligible.length || pageOverflow"
                  @change="togglePage" />
                <span>本页可选 {{ eligible.length }} 项</span>
              </label>
              <span>任务名称</span>
            </div>
          </th>
          <th>组名</th>
          <th>调度状态</th>
          <th>活动实例 / 上限</th>
          <th>最近结果 <small v-if="showRecent" class="recent-hint" title="最近 10 次执行，右侧最新，点击查看日志">近 10 次 →</small></th>
          <th>连续 / 累计失败</th>
          <th>下次执行</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="row.id" :data-selected="chosen.has(row.id)">
          <td class="task-name-cell">
            <div class="task-identity">
              <input
                v-if="canOperate"
                type="checkbox"
                :aria-label="`选择任务 ${row.id}`"
                :checked="chosen.has(row.id)"
                :disabled="busy || Boolean(blocked.get(row.id))"
                :title="blocked.get(row.id) || '选择任务 ' + row.id"
                :aria-description="blocked.get(row.id) || undefined"
                @change="$emit('select', row.id)"
              />
              <div class="task-name-copy">
                <div class="task-title-line">
                  <button class="task-name-link clip" type="button" :title="row.name" @click="$emit('detail', row)">
                    {{ row.name }}
                  </button>
                  <svg v-if="favorites.includes(row.id)" class="favorite-mark" viewBox="0 0 20 20" role="img" aria-label="已收藏">
                    <path d="m10 1.4 2.7 5.4 6 .9-4.4 4.2 1.1 6-5.4-2.8-5.4 2.8 1-6-4.3-4.2 6-.9Z"/>
                  </svg>
                  <span v-if="density === 'compact' && row.tags?.length" class="task-compact-tags clip" :title="row.tags.join('、')">
                    <span class="tag-names">{{ row.tags.join(' · ') }}</span>
                    <span class="tag-count" :aria-label="row.tags.join('、')">+{{ row.tags.length }}</span>
                  </span>
                </div>
                <div v-if="density !== 'compact'" class="task-meta">
                  <div class="task-row-id mono muted clip" :title="row.id">{{ row.id }}</div>
                  <button v-for="tag in row.tags" :key="tag" type="button" class="tag info tag-filter"
                    :title="'按标签筛选 · ' + tag" :aria-label="'按标签筛选 ' + tag" @click="$emit('tag', tag)">
                    <span class="clip">{{ tag }}</span>
                  </button>
                </div>
                <div class="mobile-task-status">
                  <span class="tag schedule-badge" :class="stateClass(row)">{{ stateText(row) }}</span>
                  <TaskOutcome :state="row.last_status" />
                  <b v-if="row.failed_times >= 2" class="streak">连败 {{ row.failed_times }} 次</b>
                  <small v-if="columns.includes('group')">组名 {{ row.group_name || '—' }}</small>
                  <small v-if="columns.includes('pending')">活动 {{ row.running_instances || 0 }} / {{ row.max_instances || 1 }}</small>
                  <small v-if="columns.includes('failed')">连续 / 累计失败 {{ row.failed_times || 0 }} / {{ row.total_failures || 0 }}</small>
                  <small :title="row.next_run_time">下次 {{ nextRunLabel(row.next_run_time, now) }}</small>
                </div>
                <div
                  v-if="row.config_error"
                  class="muted clip"
                  :title="row.config_error"
                >
                  {{ row.config_error }}
                </div>
                <small
                  v-if="row.application?.status === 'failed'"
                  class="cell-subtitle danger-text"
                  >配置生效失败：{{ row.application.message }}</small
                >
              </div>
            </div>
          </td>
          <td class="mono clip" :title="row.group_name || '-'">
            {{ row.group_name || '-' }}
          </td>
          <td>
            <span class="tag schedule-badge" :class="stateClass(row)">{{
              stateText(row)
            }}</span>
          </td>
          <td>
            <span class="tag" :class="row.pending ? 'active' : 'info'"
              >{{ row.running_instances || 0 }} /
              {{ row.max_instances || 1 }}</span
            >
          </td>
          <td class="result-cell">
            <div class="latest">
              <TaskOutcome :state="row.last_status" />
              <b v-if="row.failed_times >= 2" class="streak">连败 {{ row.failed_times }} 次</b>
            </div>
            <TaskRunStrip v-if="showRecent" :row="row" :records="recent.get(row.id)" @record="$emit('record', $event)" />
          </td>
          <td>
            <span class="tag" :class="row.failed_times ? 'danger' : 'info'"
              >{{ row.failed_times || 0 }} / {{ row.total_failures || 0 }}</span
            >
          </td>
          <td class="next-run-cell">
            <time v-if="row.next_run_time" class="next-run-value" :title="row.next_run_time"
              :aria-label="row.next_run_time">{{ nextRunLabel(row.next_run_time, now) }}</time>
            <span v-else class="unplanned">未安排</span>
          </td>
          <td class="action-cell">
            <TaskRowActions v-bind="rowActionProps(row)" v-on="rowActionListeners" />
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup>
import { computed, ref, onScopeDispose } from 'vue';
import { nextRunLabel } from '../timebase.js';
import { useTaskRecent } from '../composables/useTaskRecent.js';
import TaskRunStrip from './TaskRunStrip.vue';
import TaskCards from './TaskCards.vue';
import TaskOutcome from './TaskOutcome.vue';
import { batchBlockReason, MAX_BATCH } from '../taskBatch.js';
import TaskRowActions from './TaskRowActions.vue';
import { exitLabel, exitClass } from '../executionLabels';
const props = defineProps({
  columns: { type: Array, default: () => ['group','pending','failed'] },
  density: { type: String, default: 'standard' },
  view: { type: String, default: 'list' },
  rows: { type: Array, required: true },
  favorites: { type: Array, default: () => [] },
  selected: { type: Array, default: () => [] },
  busy: { type: Boolean, default: false },
  pendingActions: { type: Object, default: () => ({}) },
  canOperate: { type: Boolean, default: true },
  canManage: { type: Boolean, default: true },
});
const { enabled: showRecent, results: recent } = useTaskRecent(props);
const now = ref(Date.now());
const clock = setInterval(() => { now.value = Date.now(); }, 30000);
onScopeDispose(() => clearInterval(clock));
const gridRows = computed(() => props.view === 'grid'
  ? props.rows.map(row => ({
    row,
    scheduleState: gridScheduleState(row),
  }))
  : []);

const emit = defineEmits([
  'record',
  'action',
  'pause',
  'call',
  'schedule',
  'detail',
  'favorite',
  'select',
  'selection',
  'history',
  'tag',
  'execution',
]);
const rowActionListeners = Object.fromEntries(
  ['action', 'pause', 'call', 'schedule', 'favorite', 'execution', 'history']
    .map(event => [event, (...args) => emit(event, ...args)]),
);

function rowActionProps(row) {
  return {
    row,
    grid: props.view === 'grid',
    canOperate: props.canOperate,
    canManage: props.canManage,
    busy: props.busy,
    pendingAction: props.pendingActions[row.id],
    favorite: props.favorites.includes(row.id),
  };
}

const chosen = computed(() => new Set(props.selected));
const eligible = computed(() => props.rows.filter(row => !batchBlockReason(row, props.canManage)).map(row => row.id));
const unselected = computed(() => eligible.value.filter(id => !chosen.value.has(id)));
const pageSelected = computed(() => eligible.value.length > 0 && !unselected.value.length);
const partialPage = computed(() => !pageSelected.value && unselected.value.length < eligible.value.length);
const pageOverflow = computed(() => chosen.value.size + unselected.value.length > MAX_BATCH);
const limitHint = '一次最多选择 ' + MAX_BATCH + ' 个任务，请先取消部分选择';
const pageHint = computed(() => {
  if (pageOverflow.value) return limitHint;
  if (!eligible.value.length) return '本页没有可批量调度的任务';
  return pageSelected.value ? '取消选择本页可调度任务' : '全选本页 ' + eligible.value.length + ' 个可调度任务';
});
const blocked = computed(() => {
  const reasons = new Map();
  for (const row of props.rows) {
    // Always allow removing a selection that has since become ineligible.
    if (chosen.value.has(row.id)) continue;
    const reason = batchBlockReason(row, props.canManage);
    if (reason || chosen.value.size >= MAX_BATCH) reasons.set(row.id, reason || limitHint);
  }
  return reasons;
});
function togglePage() {
  const ids = new Set(chosen.value);
  const remove = pageSelected.value;
  for (const id of eligible.value) {
    if (remove) ids.delete(id);
    else ids.add(id);
  }
  emit('selection', [...ids]);
}

function stateText(row) {
  if (row.state === 'invalid') {
    return '配置错误';
  }
  if (!row.schedule_configured) {
    return '未配置';
  }
  const map = {
    true: '调度已启用',
    false: row.schedule_enabled ? '已停止' : '未启用',
    pause: '已暂停',
    kill: '已停止',
    error: '异常',
  };
  return map[row.state] || row.state || '未知';
}

function stateClass(row) {
  if (row.state === 'invalid') {
    return 'danger';
  }
  if (!row.schedule_configured) {
    return 'warning';
  }
  const map = {
    true: 'success',
    false: row.schedule_enabled || props.view !== 'grid' ? 'info' : 'warning',
    pause: props.view === 'grid' ? 'warning' : 'info',
    kill: 'info',
    error: 'danger',
  };
  return map[row.state] || 'info';
}

function gridResult(status) {
  return status == null || status === '' ? '暂无记录' : exitLabel(status);
}

function gridScheduleState(row) {
  const error = row.config_error || (row.application?.status === 'failed'
    ? `配置生效失败：${row.application.message || '未知错误'}`
    : '');
  return { tone: error ? 'danger' : stateClass(row), label: error || stateText(row) };
}

</script>
<style scoped>
:global(html:has(.task-table-wrap)) { scrollbar-gutter: stable; }
.task-table.hide-group .col-group,.task-table.hide-group tr>:nth-child(2),.task-table.hide-pending .col-pending,.task-table.hide-pending tr>:nth-child(4),.task-table.hide-failed .col-failed,.task-table.hide-failed tr>:nth-child(6){display:none}
.task-table.hide-group.hide-pending.hide-failed { min-width: 720px; }
.task-table .col-actions { width: 224px; }
.task-table .col-pending, .task-table .col-failed { width: 132px; }
.task-table .col-next { width: 172px; }
.task-table .col-result.with-recent { width: 182px; }
.recent-hint { margin-left: 6px; font-weight: 400; color: var(--muted); }
.latest { display: flex; align-items: center; flex-wrap: wrap; gap: 2px 6px; line-height: 18px; }
.streak { font-size: 11px; color: var(--danger); white-space: nowrap; }
.task-table.compact .result-cell { padding-block: 2px; }
.task-table .next-run-value { display: inline; font-size: 13px; width: auto; }
.unplanned { font-size: 13px; color: var(--muted); }
.name-heading, .name-heading label { display: flex; align-items: center; gap: 9px; }
.name-heading label { cursor: pointer; }
.name-heading label span { display: none; }
.name-heading label:has(:disabled), input:disabled { cursor: not-allowed; }
input:enabled { cursor: pointer; }
.task-table .task-identity { gap: 9px; }
@media (min-width: 561px) {
  .task-table:not(.compact) tbody td { padding-block: 7px; }
  .task-table .task-name-copy { gap: 1px; }
}
.task-table .task-name-copy { flex: 1; }
.task-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 3px 5px; min-width: 0; }
.task-table .task-meta .task-row-id { font-size: 11px; flex: 0 1 auto; max-width: 100%; }
.task-table .task-meta:has(button) .task-row-id { max-width: 46%; }
.task-table .task-meta .tag-filter { border: 1px solid transparent; max-width: 100%; min-height: 19px; font: 11px/15px var(--sans); padding: 1px 5px; }
.tag-filter:hover { color: var(--brand-strong); border-color: var(--brand); }
.schedule-badge::before { content: ''; width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.favorite-mark { width: 15px; height: 15px; flex: none; fill: var(--chart-gold); }
.task-table tbody tr[data-selected=true] .task-name-cell { box-shadow: inset 3px 0 var(--brand); }
.task-table tbody tr[data-selected=true]:is(:hover, :focus-within) { background: color-mix(in srgb, var(--brand) 16%, var(--panel)); }
.task-table :deep(.run-once) { color: var(--brand-strong); background: var(--accent-soft); border-color: transparent; gap: 4px; }
.task-table :deep(.run-once:hover:not(:disabled)) { border-color: var(--brand); }
.task-grid :deep(.run-once svg) { display: none; }
.task-title-line { display: flex; align-items: center; gap: 8px; min-width: 0; }
.task-title-line > .task-name-link { flex: 0 1 auto; max-width: 100%; }
.task-table .task-compact-tags {
  flex: 0 0 auto;
  max-width: 45%;
  padding-inline: 6px;
  border-radius: 4px;
  background: var(--tag-info-bg);
  color: var(--muted-strong);
  font-size: 11px;
  line-height: 18px;
}
.tag-count { display: none; }
@media (min-width: 561px) {
  .task-table.compact .task-title-line { container: compact-title / inline-size; }
  @container compact-title (max-width: 300px) {
    .tag-names { display: none; }
    .tag-count { display: inline; }
  }
}
.task-table.compact tbody td { padding-block: 5px; vertical-align: middle; }
.task-table.compact tbody .task-identity { align-items: center; }
.task-table.compact tbody .task-identity > input { margin: 0; }
.task-table.compact tbody .task-name-copy { flex: 1; gap: 3px; }
.task-table.compact tbody .tag { min-height: 20px; padding-block: 1px; }
.task-table.compact tbody :deep(.task-actions > .btn) {
  min-height: 26px;
  padding: 3px 9px;
  font-size: 13px;
  line-height: 18px;
}
.task-table.compact tbody :deep(.task-actions > .history-link) { padding-inline: 0; width: 30px; }
.task-table .task-name-link { overflow-wrap: anywhere; }

.task-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(0, 120px));
  align-items: start;
  gap: 6px;
  list-style: none;
  margin: 0;
  padding: 10px 12px;
}
.task-grid-item {
  --task-card-bg: var(--task-tile-bg);
  --task-card-border: var(--line-strong);
  --task-schedule-accent: transparent;
  display: grid;
  grid-template-rows: 14px minmax(0, 1fr) auto;
  grid-template-columns: minmax(0, 1fr);
  gap: 2px;
  width: 100%;
  aspect-ratio: 1;
  min-width: 0;
  min-height: 0;
  padding: 5px;
  padding-inline-start: 9px;
  border: 1px solid var(--task-card-border);
  border-radius: var(--radius);
  background: var(--task-card-bg);
  box-shadow: inset 4px 0 var(--task-schedule-accent);
}
.task-grid-item[data-schedule-tone="warning"] { --task-schedule-accent: var(--warning); }
.task-grid-item[data-schedule-tone="danger"] { --task-schedule-accent: var(--danger); }
.task-grid-item[data-schedule-tone="info"] { --task-schedule-accent: var(--line-strong); }
.task-grid-item[data-result="success"] {
  --task-card-bg: var(--task-tile-success-bg);
  --task-card-border: var(--task-tile-success-edge);
}
.task-grid-item[data-result="danger"] {
  --task-card-bg: var(--task-tile-danger-bg);
  --task-card-border: var(--task-tile-danger-edge);
}
.task-grid-item[data-result="warning"] {
  --task-card-bg: var(--warning-soft);
  --task-card-border: color-mix(in srgb, var(--warning) 42%, var(--line));
}
.task-grid-time { color: var(--muted); font-size: 11px; line-height: 14px; font-variant-numeric: tabular-nums; }
.task-grid-time > time { display: block; }
.task-grid-content { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.task-grid-content > .task-name-link { flex: none; font-size: 12px; line-height: 16px; }
.task-grid-name {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  overflow: hidden;
  overflow-wrap: anywhere;
  white-space: normal;
}
.has-metadata .task-grid-name { -webkit-line-clamp: 2; }
.task-grid-tags { min-width: 0; color: var(--muted); font-size: 11px; line-height: 14px; }
.task-grid-item :deep(.task-actions) { justify-content: flex-end; gap: 3px; }
.task-grid-item :deep(.task-actions > .btn) {
  min-width: 0;
  min-height: 26px;
  padding: 3px 4px;
  font-size: 11px;
  line-height: 18px;
  white-space: nowrap;
}
/* 在侧栏展开或平板宽度下，给固定操作列留足空间，让日期和时间分行。 */
.task-table-wrap { container: task-list / inline-size; }
@container task-list (min-width: 600px) and (max-width: 1039px) {
  .task-table { min-width: 100%; }
  .task-table th, .task-table td { padding-inline: 8px; }
  .task-table .col-result { width: 90px; }
  .task-table .col-result.with-recent { width: 124px; }
  .task-table .recent-hint { display: none; }
  .task-table .col-group { width: 62px; }
  .task-table .col-name { width: 148px; }
  .task-table .col-status { width: 106px; }
  .task-table .col-next { width: 94px; }
  .task-table .col-actions { width: 208px; }
  .task-table .next-run-value { white-space: normal; }
}
@media (max-width: 560px) {
  .task-grid { justify-content: center; }
  .task-table.hide-group.hide-pending.hide-failed { min-width: 0; }
  .task-table thead:has(input) { display: block; }
  .task-table thead th { display: none; }
  .task-table thead th:first-child { display: block; padding-block: 10px; font-size: 12px; }
  .name-heading > span { display: none; }
  .name-heading label span { display: inline; }
  .task-table tbody tr[data-selected=true] .task-name-cell { box-shadow: none; }
  .task-table tbody tr[data-selected=true] { box-shadow: inset 3px 0 var(--brand); }
  .task-table tr > .result-cell:has(.run-strip) { display: block; padding: 4px 0 0; border: 0; }
  .latest { display: none; }
  .task-table :deep(.task-actions > .btn) { min-height: 38px; }
  .task-table.compact tbody tr { padding-block: 10px; }
  .task-table.compact tbody td { padding-block: 0; }
  .task-table.compact tbody .task-identity { align-items: flex-start; }
  .task-table.compact tbody .task-identity > input { margin-block-start: 5px; }
  .task-table.compact tbody .action-cell { margin-block-start: 7px; }
  .task-table.compact tbody .mobile-task-status { gap: 4px 7px; }
  .task-table.compact tbody :deep(.task-actions > .btn),
  .task-grid :deep(.task-actions > .btn) { min-height: 36px; }
}
</style>
