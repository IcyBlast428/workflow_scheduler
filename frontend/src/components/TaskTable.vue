<template>
  <div v-if="view === 'grid'" class="task-grid-wrap">
    <ul class="task-grid" :class="{'with-placement': showPlacement}" aria-label="任务网格">
      <li
        v-for="{ row, scheduleState } in gridRows"
        :key="row.id"
        class="task-grid-item"
        :class="{'has-node-choices': showPlacement && row.placement}"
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
        <TaskNodeChoices v-if="showPlacement && row.placement" v-bind="choiceProps(row)" @change="nodes => $emit('placement', row, nodes)" />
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
        <col class="col-result" />
        <col class="col-failed" />
        <col class="col-next" />
        <col class="col-actions" />
        <col v-if="showPlacement" class="col-placement" />
      </colgroup>
      <thead>
        <tr>
          <th>任务名称</th>
          <th>组名</th>
          <th>状态</th>
          <th>活动实例 / 上限</th>
          <th>最近结果</th>
          <th>连续 / 累计失败</th>
          <th>下次执行</th>
          <th>操作</th>
          <th v-if="showPlacement" scope="col">节点</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="row.id" :class="{'has-node-choices': showPlacement && row.placement}">
          <td class="task-name-cell">
            <div class="task-identity">
              <input
                v-if="canOperate"
                type="checkbox"
                :aria-label="`选择任务 ${row.id}`"
                :checked="selected.includes(row.id)"
                :disabled="busy || !permitted(row,'schedule')"
                @change="$emit('select', row.id)"
              />
              <div class="task-name-copy">
                <div class="task-title-line">
                  <button class="task-name-link clip" type="button" :title="row.name" @click="$emit('detail', row)">
                    {{ row.name }}
                  </button>
                  <span v-if="density === 'compact' && row.tags?.length" class="task-compact-tags clip" :title="row.tags.join('、')">
                    {{ row.tags.join(' · ') }}
                  </span>
                </div>
                <div v-if="density !== 'compact'" class="task-row-id mono muted clip" :title="row.id">{{ row.id }}</div>
                <div v-if="density !== 'compact' && row.tags?.length" class="filter-actions"><span v-for="tag in row.tags" :key="tag" class="tag info">{{ tag }}</span></div>
                <div class="mobile-task-status">
                  <span class="tag" :class="stateClass(row)">{{ stateText(row) }}</span>
                  <span class="tag" :class="exitClass(row.last_status)">{{ exitLabel(row.last_status) }}</span>
                  <small v-if="columns.includes('group')">组名 {{ row.group_name || '—' }}</small>
                  <small v-if="columns.includes('pending')">活动 {{ row.running_instances || 0 }} / {{ row.max_instances || 1 }}</small>
                  <small v-if="columns.includes('failed')">连续 / 累计失败 {{ row.failed_times || 0 }} / {{ row.total_failures || 0 }}</small>
                  <small>下次 {{ row.next_run_time || '未安排' }}</small>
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
            <span class="tag" :class="stateClass(row)">{{
              stateText(row)
            }}</span>
          </td>
          <td>
            <span class="tag" :class="row.pending ? 'brand' : 'info'"
              >{{ row.running_instances || 0 }} /
              {{ row.max_instances || 1 }}</span
            >
          </td>
          <td>
            <span class="tag" :class="exitClass(row.last_status)">{{ exitLabel(row.last_status) }}</span>
          </td>
          <td>
            <span class="tag" :class="row.failed_times ? 'danger' : 'info'"
              >{{ row.failed_times || 0 }} / {{ row.total_failures || 0 }}</span
            >
          </td>
          <td class="next-run-cell">
            <span class="next-run-value" :title="row.next_run_time || '-'">{{
              row.next_run_time || '-'
            }}</span>
          </td>
          <td class="action-cell">
            <TaskRowActions v-bind="rowActionProps(row)" v-on="rowActionListeners" />
          </td>
          <td v-if="showPlacement" class="placement-cell">
            <TaskNodeChoices v-if="row.placement" v-bind="choiceProps(row)" @change="nodes => $emit('placement', row, nodes)" />
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup>
import { computed } from 'vue';
import TaskRowActions from './TaskRowActions.vue';
import TaskNodeChoices from './TaskNodeChoices.vue';
import { clusterNodeAliases } from '../clusterNodes.js';
import { exitLabel, exitClass } from '../executionLabels';
const props = defineProps({
  columns: { type: Array, default: () => ['group','pending','failed'] },
  density: { type: String, default: 'standard' },
  view: { type: String, default: 'list' },
  rows: { type: Array, required: true },
  placementNodes: { type: Array, default: null },
  placementEdits: { type: Object, default: () => ({}) },
  favorites: { type: Array, default: () => [] },
  selected: { type: Array, default: () => [] },
  busy: { type: Boolean, default: false },
  pendingActions: { type: Object, default: () => ({}) },
  canOperate: { type: Boolean, default: true },
  canManage: { type: Boolean, default: true },
});
const gridRows = computed(() => props.view === 'grid'
  ? props.rows.map(row => ({
    row,
    scheduleState: gridScheduleState(row),
  }))
  : []);
const showPlacement = computed(() => props.density !== 'compact' && props.placementNodes && props.rows.some(row => row.placement));

const emit = defineEmits([
  'action',
  'pause',
  'call',
  'schedule',
  'detail',
  'favorite',
  'select',
  'execution',
  'placement',
]);
const nodeChoices = computed(() => {
  const nodes = props.placementNodes || [];
  const aliases = clusterNodeAliases(nodes);
  return nodes.map(node => ({...node, label: aliases.get(node.name)?.replace(/^节点 /, '') || node.name}));
});
function choiceProps(row) {
  return {row, options: nodeChoices.value, edit: props.placementEdits[row.id],
    editable: !props.busy && permitted(row, 'schedule')};
}
const rowActionListeners = Object.fromEntries(
  ['action', 'pause', 'call', 'schedule', 'favorite', 'execution']
    .map(event => [event, (...args) => emit(event, ...args)]),
);

function rowActionProps(row) {
  return {
    row,
    canOperate: props.canOperate,
    canManage: props.canManage,
    busy: props.busy,
    pendingAction: props.pendingActions[row.id],
    favorite: props.favorites.includes(row.id),
  };
}

function permitted(row,capability) { return props.canManage || row.permissions?.includes(capability); }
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
    false: row.schedule_enabled ? 'info' : 'warning',
    pause: 'warning',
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
.task-table .col-placement { width: 112px; }
.task-title-line { display: flex; align-items: center; gap: 8px; min-width: 0; }
.task-title-line > .task-name-link { flex: 0 1 auto; max-width: 100%; }
.task-compact-tags {
  flex: 0 1 auto;
  max-width: 45%;
  padding-inline: 6px;
  border-radius: 4px;
  background: var(--tag-info-bg);
  color: var(--muted-strong);
  font-size: 11px;
  line-height: 18px;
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
.task-grid.with-placement { grid-template-columns: repeat(auto-fill, minmax(min(100%, 222px), 1fr)); }
.with-placement .task-grid-item { aspect-ratio: auto; min-height: 100px; }
.task-grid-item.has-node-choices { grid-template-columns: minmax(0, 1fr) minmax(64px, 33%); column-gap: 8px; }
.task-grid-item.has-node-choices :is(.task-grid-time, .task-grid-content, .task-actions) { grid-column: 1; }
.task-grid-item.has-node-choices > .node-choices { grid-area: 1 / 2 / 4; border-inline-start: 1px solid var(--line); padding-inline-start: 8px; }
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
@media (max-width: 560px) {
  .task-table.hide-group.hide-pending.hide-failed { min-width: 0; }
  .task-table tbody tr.has-node-choices { display: grid; grid-template-columns: minmax(0, 1fr) minmax(66px, 25%); column-gap: 10px; }
  .task-table .has-node-choices > .task-name-cell, .task-table .has-node-choices > .action-cell { grid-column: 1; }
  .task-table .has-node-choices > .placement-cell {
    display: block; grid-area: 1 / 2 / 3; position: static; padding: 0 0 0 8px;
    border: 0; border-inline-start: 1px solid var(--line); box-shadow: none;
  }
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
