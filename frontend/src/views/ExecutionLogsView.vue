<template>
  <section class="panel execution-records-panel" aria-label="执行记录">
    <form class="filter-grid logs record-filters" role="search" aria-label="筛选执行记录"
      @submit.prevent="!dateError && $emit('search')">
      <div class="form-row">
        <label for="task-log-name">任务名称</label>
        <input id="task-log-name" v-model.trim="taskLogs.draft.taskname" class="input" :class="{ edited: changed('taskname') }"
          placeholder="名称关键字" maxlength="200" />
      </div>
      <div class="form-row">
        <label for="task-log-state">执行状态</label>
        <select id="task-log-state" v-model="taskLogs.draft.taskstate" class="select" :class="{ edited: changed('taskstate') }">
          <option value="">全部状态</option>
          <option value="成功">成功</option>
          <option value="失败">失败</option>
          <option value="已停止">已停止</option>
          <option value="重启中断">重启中断</option>
          <option value="超时/终止">超时/终止</option>
          <option value="已跳过">已跳过</option>
          <option value="错过调度">错过调度</option>
        </select>
      </div>
      <div class="form-row">
        <label for="task-log-start">开始日期</label>
        <input id="task-log-start" v-model="taskLogs.draft.startDate" class="input" type="date" required
          :class="{ edited: changed('startDate') }" :aria-invalid="!!dateError" :aria-describedby="dateError ? 'log-date-error' : undefined" />
      </div>
      <div class="form-row">
        <label for="task-log-end">结束日期</label>
        <input id="task-log-end" v-model="taskLogs.draft.endDate" class="input" type="date" required
          :class="{ edited: changed('endDate') }" :aria-invalid="!!dateError" :aria-describedby="dateError ? 'log-date-error' : undefined" />
      </div>
      <div class="filter-actions record-filter-actions">
        <button class="btn primary" type="submit" :disabled="!!dateError">搜索</button>
        <button class="btn" type="button" title="清空筛选，恢复最近 7 天的近期记录" @click="$emit('reset')">清空</button>
      </div>
      <p v-if="dateError" id="log-date-error" class="record-filter-note date-error" role="alert">{{ dateError }}</p>
      <div class="record-options">
        <details class="record-advanced" :open="advancedOpen ?? advancedApplied" @toggle="rememberOpen">
          <summary ref="more">
            <span>更多筛选</span>
            <small v-if="advancedDraft" class="draft-note">有修改</small>
            <small v-else-if="advancedApplied" class="muted">已启用</small>
          </summary>
          <div class="record-advanced-fields">
            <div class="form-row">
              <label for="task-log-scope">查询范围</label>
              <select id="task-log-scope" v-model="taskLogs.draft.scope" class="select" :class="{ edited: changed('scope') }">
                <option v-for="(label, value) in scopes" :key="value" :value="value">{{ label }}</option>
              </select>
            </div>
            <div class="form-row">
              <label for="task-log-id">任务编号</label>
              <input id="task-log-id" v-model.trim="taskLogs.draft.taskid" class="input" :class="{ edited: changed('taskid') }"
                placeholder="精确匹配" maxlength="200" />
            </div>
          </div>
        </details>
        <div class="record-updates" aria-live="polite">
          <button type="button" class="btn log-update-state" :class="{ 'is-hidden': !taskLogs.newRecords }"
            :disabled="taskLogs.loading || !taskLogs.newRecords" @click="$emit('updates')">有新执行记录 · 点击查看</button>
        </div>
      </div>
      <div v-if="chips.length || taskLogs.hasDraft || matrixRangeText" class="record-conditions">
        <span>已应用</span>
        <span v-if="taskLogs.params.scope === 'online'">{{ scopes.online }}</span>
        <button v-for="chip in chips" :key="chip.key" type="button" class="filter-chip condition"
          :aria-label="'移除筛选 ' + chip.text" :title="chip.text" @click="remove(chip.key, $event)">
          <span class="clip">{{ chip.text }}</span><ActionIcon name="close" />
        </button>
        <span v-if="matrixRangeText" class="matrix-log-note" :title="matrixLogRange.join(' 至 ')">
          结束时间段 {{ matrixRangeText }} · 搜索将按整日查询
        </span>
        <span v-else-if="changed('startDate') || changed('endDate')">
          {{ taskLogs.params.startDate }} 至 {{ taskLogs.params.endDate }}
        </span>
        <span v-if="taskLogs.hasDraft" class="draft-note" role="status">
          筛选条件尚未应用
          <button type="button" class="btn subtle" @click="discardDraft"><ActionIcon name="back" />撤销修改</button>
        </span>
      </div>
      <p v-if="taskLogs.refreshError" class="record-filter-note hint" role="status">{{ taskLogs.refreshError }}</p>
    </form>
    <LoadingStatus compact class="table-progress" :active="taskLogs.loading && taskLogs.rows.length > 0" label="正在更新执行记录…" />
    <LogTable :rows="taskLogs.rows" :loading="taskLogs.loading" :error="taskLogs.error"
      @open="$emit('open', $event)" />
    <Pagination :page="taskLogs.params.currentPage" :page-size="taskLogs.params.pagesize" :total="taskLogs.total"
      :exact="false" :has-more="taskLogs.hasMore" :busy="taskLogs.loading"
      @page="$emit('page', $event)" @page-size="$emit('page-size', $event)" />
  </section>
</template>

<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import ActionIcon from '../components/ActionIcon.vue';
import { computed, nextTick, ref } from 'vue';
import LogTable from '../components/LogTable.vue';
import Pagination from '../components/Pagination.vue';
import LoadingStatus from '../components/LoadingStatus.vue';
import { displayDateTime } from '../timebase.js';

const props = defineProps({
  taskLogs: { type: Object, required: true },
  matrixLogRange: { type: Array, default: () => [] },
});
const emit = defineEmits(['search', 'reset', 'open', 'page', 'page-size', 'updates']);

const scopes = { online: '近期记录', archive: '归档记录', all: '近期与归档' };
const more = ref(null);
const changed = key => props.taskLogs.draft[key] !== props.taskLogs.params[key];
const advancedApplied = computed(() => Boolean(props.taskLogs.params.taskid || props.taskLogs.params.scope !== 'online'));
const advancedOpen = useViewPreference('logs.advanced', null);
function rememberOpen(event) {
  const { open } = event.currentTarget;
  // A scoped link may open these fields without changing the user's preference.
  if (open !== (advancedOpen.value ?? advancedApplied.value)) advancedOpen.value = open;
}
const advancedDraft = computed(() => changed('taskid') || changed('scope'));
const matrixRangeText = computed(() => props.matrixLogRange.map(value => displayDateTime(value)).join(' 至 '));
const chips = computed(() => {
  const { scope, taskname, taskid, taskstate } = props.taskLogs.params;
  const applied = [];
  if (scope !== 'online') applied.push({ key: 'scope', text: scopes[scope] });
  if (taskname) applied.push({ key: 'taskname', text: '名称 · ' + taskname });
  if (taskid) applied.push({ key: 'taskid', text: '编号 · ' + taskid });
  if (taskstate) applied.push({ key: 'taskstate', text: '状态 · ' + (taskstate === '失败' ? '失败（含超时）' : taskstate) });
  return applied;
});
const dateError = computed(() => {
  const { startDate, endDate } = props.taskLogs.draft;
  // 日期输入按整天查询，后端包含结束日。
  const days = (Date.parse(endDate) - Date.parse(startDate)) / 86400000;
  if (days < 0) return '结束日期不能早于开始日期。';
  return days >= 93 ? '每次最多查询 93 天，请缩短日期范围。' : '';
});
function discardDraft() {
  const { draft, params } = props.taskLogs;
  for (const key of Object.keys(draft)) draft[key] = params[key];
  more.value?.focus({ preventScroll: true });
}
async function remove(key, event) {
  const button = event.currentTarget;
  const adjacent = button.nextElementSibling?.closest('button') || button.previousElementSibling?.closest('button');
  emit('search', { remove: key });
  await nextTick();
  (adjacent?.isConnected ? adjacent : more.value)?.focus({ preventScroll: true });
}
</script>

<style scoped>
.execution-records-panel { overflow: clip; }
.filter-grid.record-filters {
  row-gap: 6px;
  padding-bottom: 6px;
  grid-template-columns: minmax(135px, 1.3fr) minmax(110px, .8fr) repeat(2, minmax(128px, .8fr)) auto;
}
.record-filters .input, .record-filters .select { min-width: 0; width: 100%; }
.record-filters .edited:not(:focus):not([aria-invalid="true"]) { border-color: var(--warning); }
.record-filters [aria-invalid="true"] { border-color: var(--danger); }
.record-options, .record-filter-note, .record-conditions { grid-column: 1 / -1; min-width: 0; }
.record-options { display: grid; align-items: start; }
.record-advanced, .record-updates { grid-area: 1 / 1; }
.record-advanced summary {
  width: fit-content;
  padding-block: 6px;
  color: var(--muted-strong);
  cursor: pointer;
  font-size: 13px;
}
.record-advanced summary small { margin-inline-start: 6px; }
.record-advanced-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  max-width: 440px;
  margin-top: 6px;
}
.record-updates { justify-self: end; max-width: 58%; }
.log-update-state { min-height: 34px; padding: 5px 8px; white-space: normal; font-size: 12px; }
.log-update-state.is-hidden { visibility: hidden; }
.record-filter-note { margin: 0; overflow-wrap: anywhere; }
.date-error { color: var(--danger); font-size: 13px; }
.record-conditions, .record-conditions .draft-note {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.record-conditions { color: var(--muted-strong); font-size: 13px; overflow-wrap: anywhere; }
.draft-note { color: var(--warning-ink); }

@media (max-width: 1120px) {
  .filter-grid.record-filters { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .record-filter-actions { grid-column: 1 / -1; }
  .record-filters input[type='date'] { padding-inline: 8px; }
}
@media (max-width: 350px) {
  .filter-grid.record-filters, .record-advanced-fields { grid-template-columns: minmax(0, 1fr); }
}
</style>
