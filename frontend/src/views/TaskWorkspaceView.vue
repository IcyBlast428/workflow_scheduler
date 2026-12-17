<template>
  <section class="panel">
    <TaskFilters :key="userKey" :user-key="userKey" :tasks="tasks" :narrow="narrow" :only-favorites="onlyFavorites"
      @preset="$emit('preset', $event)"
      @search="$emit('search')" @reset="$emit('reset')" @restore-list="$emit('restore-list')"
      @filter="(key, value) => $emit('filter', key, value)" @favorites-only="$emit('favorites-only', $event)" />
    <details v-if="batchFailures.length" class="batch-failures" open>
      <summary>批量操作有 {{ batchFailures.length }} 项失败，已保留选择</summary>
      <ul><li v-for="item in batchFailures" :key="item.pid">
        <button type="button" @click="$emit('detail', item.pid)">{{ item.name }} ({{ item.pid }})</button>
        {{ item.message }}
      </li></ul>
    </details>
    <div ref="resultStart" class="result-start" tabindex="-1" role="group" :aria-label="'任务结果，第 ' + tasks.params.currentPage + ' 页'"></div>
    <div class="list-control-lane" :class="{ 'is-grid': view === 'grid', 'is-selecting': selecting }">
      <div class="task-view-switch" role="group" aria-label="任务视图" :inert="narrow && selecting">
        <button ref="listViewButton" type="button" :aria-pressed="view === 'list'" @click="view = 'list'">
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 4h10M3 8h10M3 12h10" /></svg>
          列表
        </button>
        <button type="button" :aria-pressed="view === 'cards'" @click="view = 'cards'">
          <svg viewBox="0 0 16 16" aria-hidden="true"><rect x="1.5" y="2.5" width="13" height="11" rx="1.5"/><path d="M4.5 6h7m-7 3h4"/></svg>
          卡片
        </button>
        <button type="button" :aria-pressed="view === 'grid'" @click="view = 'grid'">
          <svg viewBox="0 0 16 16" aria-hidden="true"><rect x="2" y="2" width="4" height="4" rx=".6" /><rect x="10" y="2" width="4" height="4" rx=".6" /><rect x="2" y="10" width="4" height="4" rx=".6" /><rect x="10" y="10" width="4" height="4" rx=".6" /></svg>
          网格
        </button>
      </div>
      <span v-if="tasks.loaded && !selecting" class="result-count">{{ tasks.total }} 个任务</span>
      <button v-if="!selecting && pages > 1" type="button" class="page-link" :disabled="tasks.loading"
        :aria-label="`跳至任务分页，当前第 ${tasks.params.currentPage} 页，共 ${pages} 页`"
        title="跳至任务分页" @click="pager.focusPage()">
        <span>{{ tasks.params.currentPage }}/{{ pages }} 页</span>
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 4 4 4 4-4M4 9l4 4 4-4"/></svg>
      </button>
      <button v-if="view !== 'list' && selectedTasks.length" type="button" class="return-selection" @click="view = 'list'">
        已选 {{ selectedTasks.length }} 项 · 返回列表
      </button>
      <details v-if="view === 'list'" v-show="narrow || !selecting" class="list-settings" :open="!narrow" :inert="selecting">
        <summary>显示设置</summary>
        <div class="list-view-toolbar">
          <div class="filter-actions">
            <button
              class="density-switch"
              type="button"
              role="switch"
              aria-label="任务列表密度 · 紧凑模式"
              :aria-checked="density === 'compact'"
              @click="density = density === 'compact' ? 'standard' : 'compact'"
            >
              <span :class="{ 'density-selected': density === 'standard' }">标准</span>
              <span class="density-track" aria-hidden="true"></span>
              <span :class="{ 'density-selected': density === 'compact' }">紧凑</span>
            </button>
            <ColumnPicker v-model="columns" :options="optionalColumns" />
          </div>
        </div>
      </details>
      <div v-if="selecting" class="batch-toolbar" role="group" aria-label="批量操作">
        <span class="selection-count" role="status" :title="'一次最多选择 ' + MAX_BATCH + ' 个任务'">
          已选 <strong>{{ selectedTasks.length }}</strong> 项<span v-if="otherPages"> · 其他页 {{ otherPages }} 项</span>
        </span>
        <div class="filter-actions">
          <button class="btn" type="button" aria-label="批量暂停调度" :disabled="batchBusy" @click="$emit('batch', 'pause')">{{ narrow ? '暂停' : '批量暂停调度' }}</button>
          <button class="btn primary" type="button" aria-label="批量启用调度" :disabled="batchBusy" @click="$emit('batch', 'start')">{{ narrow ? '启用' : '批量启用调度' }}</button>
          <button class="btn" type="button" :disabled="batchBusy" @click="clearSelection">取消选择</button>
        </div>
      </div>
    </div>
    <LoadingStatus compact class="task-loading table-progress" :active="tasks.loading" label="正在更新任务列表…" />
    <div v-if="tasks.error" class="error-state" role="alert">
      {{ tasks.error }}
      <button type="button" class="btn" @click="$emit('retry')">重新加载任务</button>
    </div>
    <div v-if="!tasks.items.length && !tasks.error" class="empty-state">
      <strong v-if="tasks.loading || !tasks.loaded" role="status">正在读取任务</strong>
      <template v-else-if="onlyFavorites && !favorites.length">
        <strong>还没有收藏任务</strong>
        <span>点击卡片上的星标，或在任务的更多操作中收藏。</span>
        <button type="button" class="btn" @click="$emit('favorites-only', false)">退出仅看收藏</button>
      </template>
      <template v-else-if="hasFilters">
        <strong>没有匹配的任务</strong>
        <button type="button" class="btn" @click="$emit('reset')">清除筛选条件</button>
      </template>
      <template v-else-if="canManage">
        <strong>还没有已发布的任务</strong>
        <span>从示例生成任务目录，合并到 GitLab 后即可审查并发布。</span>
        <button class="btn primary" type="button" @click="$emit('starter')">接入第一个任务</button>
      </template>
      <strong v-else>暂无任务</strong>
    </div>
    <TaskTable :key="userKey"
      v-else-if="tasks.items.length"
      @record="$emit('record', $event)"
      :rows="tasks.items" :columns="columns" :density="density" :view="view"
      :busy="batchBusy"
      :pending-actions="pendingActions"
      :can-operate="canOperate"
      :can-manage="canManage"
      :favorites="favorites"
      :selected="selectedTasks"
      @favorite="$emit('favorite', $event)"
      @select="$emit('select', $event)"
      @selection="$emit('selection', $event)"
      @history="$emit('history', $event)"
      @tag="$emit('filter', 'tag', $event)"
      @detail="$emit('detail', $event.id)"
      @execution="$emit('execution', $event)"
      @action="(row, state) => $emit('action', row, state)"
      @pause="$emit('pause', $event)"
      @call="$emit('call', $event)"
      @schedule="$emit('schedule', $event)"
    />
    <Pagination
      ref="pager" label="任务分页"
      :class="{ 'task-pagination-grid': view === 'grid' }"
      :busy="tasks.loading"
      :page="tasks.params.currentPage"
      :page-size="tasks.params.pagesize"
      :total="tasks.total"
      @page="paginate('page', $event)"
      @page-size="paginate('page-size', $event)"
    />
  </section>
</template>
<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import TaskFilters from '../components/TaskFilters.vue';
import { MAX_BATCH } from '../taskBatch.js';
import TaskTable from '../components/TaskTable.vue';
import LoadingStatus from '../components/LoadingStatus.vue';
import Pagination from '../components/Pagination.vue';
import ColumnPicker from '../components/ColumnPicker.vue';
import { readPreference, writePreference } from '../workspacePreferences.js';
const props = defineProps({
  userKey: { type: String, default: '' },
  tasks: { type: Object, required: true },
  selectedTasks: Array,
  favorites: Array,
  onlyFavorites: Boolean,
  batchBusy: Boolean,
  batchFailures: { type: Array, default: () => [] },
  pendingActions: Object,
  canManage: Boolean,
  canOperate: Boolean,
});
const emit = defineEmits([
  'preset',
  'record',
  'starter',
  'search',
  'reset',
  'page',
  'page-size',
  'batch',
  'selection',
  'history',
  'restore-list',
  'retry',
  'filter',
  'favorite',
  'select',
  'detail',
  'execution',
  'action',
  'pause',
  'call',
  'schedule',
  'favorites-only',
]);
const optionalColumns = [
  { key: 'recent', label: '最近 10 次执行' },
  { key: 'group', label: '组名' },
  { key: 'pending', label: '活动实例 / 上限' },
  { key: 'failed', label: '连续 / 累计失败' },
];
const tablePreferences = ref({ density: 'standard', columns: [], view: 'list' });
const preferenceKey = computed(() => `wfs:task-table:v1:${props.userKey}`);
watch(preferenceKey, key => {
  const saved = readPreference(key, {});
  tablePreferences.value = {
    density: saved.density === 'compact' ? 'compact' : 'standard',
    view: ['grid', 'cards'].includes(saved.view) ? saved.view : 'list',
    columns: optionalColumns.filter(({ key }) => key === 'recent' && !saved.recentConfigured ||
      Array.isArray(saved.columns) && saved.columns.includes(key)).map(option => option.key),
  };
}, { immediate: true });

function updateTablePreferences(values) {
  tablePreferences.value = { ...tablePreferences.value, ...values };
  writePreference(preferenceKey.value, { ...tablePreferences.value, recentConfigured: true });
}
const density = computed({
  get: () => tablePreferences.value.density,
  set: value => updateTablePreferences({ density: value }),
});
const view = computed({
  get: () => tablePreferences.value.view,
  set: value => updateTablePreferences({ view: value }),
});
const columns = computed({
  get: () => tablePreferences.value.columns,
  set: value => updateTablePreferences({ columns: value }),
});
const otherPages = computed(() => {
  const visible = new Set(props.tasks.items.map(item => item.id));
  return props.selectedTasks.filter(pid => !visible.has(pid)).length;
});
const selecting = computed(() => view.value === 'list' && props.canOperate && props.selectedTasks.length > 0);
const listViewButton = ref(null);
const pager = ref(null), resultStart = ref(null);
const pages = computed(() => Math.ceil(props.tasks.total / props.tasks.params.pagesize));
function paginate(event, value) {
  // Only an explicit paging action moves the viewport. Live updates leave it alone.
  emit(event, value);
  const start = resultStart.value;
  start.focus({ preventScroll: true });
  if (start.getBoundingClientRect().top < parseFloat(getComputedStyle(start).scrollMarginTop)) {
    start.scrollIntoView({ block: 'start' });
  }
}
async function clearSelection() {
  emit('selection', []);
  // The cancel button disappears with the toolbar. Keep keyboard focus in this row.
  await nextTick();
  listViewButton.value?.focus({ preventScroll: true });
}
const narrowViewport = window.matchMedia('(max-width: 600px)');
const narrow = ref(narrowViewport.matches);
const updateViewport = event => { narrow.value = event.matches; };
narrowViewport.addEventListener('change', updateViewport);
onBeforeUnmount(() => narrowViewport.removeEventListener('change', updateViewport));
const hasFilters = computed(() => props.onlyFavorites ||
  Object.keys(props.tasks.draft).some(key => props.tasks.params[key]));
</script>

<style scoped>
.batch-failures { padding: 12px var(--panel-padding); color: var(--danger); background: var(--danger-soft); font-size: 13px; }
.batch-failures summary { cursor: pointer; }
.batch-failures ul { overflow: auto; max-height: 150px; padding: 0 0 0 18px; margin: 8px 0 0; }
.batch-failures li { line-height: 1.8; overflow-wrap: anywhere; }
.batch-failures button, .return-selection { border: 0; background: transparent; color: inherit; padding: 0; font: inherit; text-decoration: underline; text-underline-offset: 3px; }
.return-selection { margin-left: auto; font-size: 13px; color: var(--brand-strong); min-height: 36px; }
.result-count { color: var(--muted); font-size: 13px; font-variant-numeric: tabular-nums; }
.result-start { height: 0; scroll-margin-top: 65px; outline: none; }
.result-start:focus-visible + .list-control-lane { box-shadow: inset 0 -2px var(--brand); }
.page-link {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 34px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--panel-soft);
  color: var(--muted-strong);
  padding: 4px 9px;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.page-link:hover { border-color: var(--brand); color: var(--brand-strong); }
.page-link svg { width: 15px; height: 16px; stroke: currentColor; fill: none; stroke-width: 1.5; stroke-linecap: round; }
.list-control-lane {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0 16px;
  min-height: 58px;
  padding-inline: 20px;
  position: sticky;
  top: 65px;
  z-index: 4;
  background: var(--panel);
  border-bottom: 1px solid var(--line);
}
.list-control-lane.is-grid { min-height: 50px; }
.list-settings, .batch-toolbar { flex: 1; min-width: 0; }
.list-view-toolbar { padding-block: 4px; }
.list-view-toolbar .filter-actions { justify-content: flex-end; gap: 16px; }
.list-view-toolbar :deep(.column-options) { inset-inline: auto 0; }
.batch-toolbar { justify-content: space-between; gap: 6px 12px; padding: 4px 0; border-bottom: 0; }
.selection-count strong { color: var(--brand-strong); }
.task-pagination-grid { padding-block: 7px; }
.task-pagination-grid :deep(.pagination-controls > :is(.btn, .select)) { min-height: 32px; padding-block: 4px; }
.task-view-switch {
  display: inline-flex;
  flex: none;
  align-items: stretch;
  border: 1px solid var(--line);
  padding: 2px;
  border-radius: var(--radius);
  background: var(--panel-soft);
}
.task-view-switch > button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 28px;
  padding: 3px 9px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--muted-strong);
  font-size: 13px;
}
.task-view-switch > button:not([aria-pressed="true"]):hover { color: var(--ink); background: var(--button-bg); }
.task-view-switch > button[aria-pressed="true"] {
  color: var(--brand-strong); background: var(--panel); font-weight: 600;
  box-shadow: var(--control-shadow), inset 0 0 0 1px var(--line);
}
@media (prefers-reduced-motion: no-preference) {
  .task-view-switch > button { transition: color var(--feedback), background-color var(--feedback); }
}
.task-view-switch svg { width: 14px; height: 14px; fill: none; stroke: currentColor; stroke-width: 1.3; }
.density-switch {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-height: 34px;
  border: 0;
  border-radius: 6px;
  padding: 0;
  background: transparent;
  color: var(--muted);
  font: inherit;
  font-size: 13px;
  white-space: nowrap;
  cursor: pointer;
}
.density-switch .density-selected { color: var(--brand-strong); }
.density-track {
  position: relative;
  width: 36px;
  height: 20px;
  border: 1px solid var(--line-strong);
  border-radius: 999px;
  background: var(--input-bg);
}
.density-track::after {
  position: absolute;
  inset-block-start: 3px;
  inset-inline-start: 3px;
  width: 12px;
  height: 12px;
  border-radius: 50%;
  background: var(--muted-strong);
  content: '';
}
.density-switch[aria-checked="true"] .density-track {
  border-color: var(--brand);
  background: var(--brand-soft);
}
.density-switch[aria-checked="true"] .density-track::after {
  inset-inline-start: calc(100% - 15px);
  background: var(--brand);
}
@media (prefers-reduced-motion: no-preference) {
  .density-track::after { transition: inset-inline-start .15s ease; }
}
.list-settings > summary { display: none; }
@media (max-width: 980px) {
  .list-control-lane { top: 0; }
  .result-start { scroll-margin-top: 0px; }
}
@media (max-width: 850px) {
  .result-count { display: none; }
  .task-view-switch > button { padding-inline: 6px; }
  .batch-toolbar .btn { padding-inline: 8px; font-size: 12px; }
}
@media (max-width: 760px) {
  .batch-toolbar { flex-wrap: nowrap; overflow-x: auto; white-space: nowrap; }
  .batch-toolbar > .filter-actions { width: auto; flex: none; flex-wrap: nowrap; }
}
@media (max-width: 600px) {
  .page-link { padding-inline: 6px; }
  .list-settings > summary {
    display: list-item;
    padding: 11px 14px;
    font-size: 13px;
    cursor: pointer;
  }
  .list-control-lane, .list-control-lane.is-grid { min-height: 50px; padding-inline: 14px; }
  .list-settings > summary { padding-inline: 0; text-align: right; }
  .list-control-lane { gap: 0 8px; }
  .list-settings { min-width: 72px; }
  .list-settings[open] { flex: 1 0 100%; }
  .list-settings[open] > summary { text-align: left; }
  .list-view-toolbar .filter-actions { justify-content: space-between; }
  .task-view-switch > button { min-height: 32px; }
  .selection-count { white-space: normal; }
  .return-selection { font-size: 12px; }
  .task-pagination-grid :deep(.pagination-controls > :is(.btn, .select)) { min-height: 36px; }
  /* Keep the open or closed settings row in layout while its batch actions take over. */
  .is-selecting > :is(.task-view-switch, .list-settings) { visibility: hidden; }
  .batch-toolbar {
    position: absolute;
    inset-inline: 14px;
    gap: 8px;
    padding-block: 4px;
  }
  .batch-toolbar .selection-count { font-size: 12px; }
  .batch-toolbar .btn { min-height: 34px; padding: 6px 8px; font-size: 12px; }
  .batch-toolbar .filter-actions { gap: 6px; }
}
@media (max-width: 440px) {
  .page-link svg { display: none; }
  .page-link { font-size: 12px; padding-inline: 5px; }
  .list-control-lane:has(.page-link) .task-view-switch svg { display: none; }
  .list-control-lane:has(.page-link) .task-view-switch > button { padding-inline: 8px; }
}
@media (max-width: 380px) {
  .task-view-switch svg { display: none; }
  .task-view-switch > button { padding-inline: 8px; }
  .batch-toolbar .btn { padding-inline: 6px; }
}
@media (max-width: 360px) {
  .list-control-lane:has(.page-link) { padding-inline: 9px; gap: 4px; }
  .list-control-lane:has(.page-link) .task-view-switch > button { padding-inline: 5px; }
  .list-settings { min-width: 66px; }
}
</style>
