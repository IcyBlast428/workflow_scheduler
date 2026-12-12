<template>
  <section class="panel execution-records-panel" aria-label="执行记录">
    <form class="filter-grid logs record-filters" @submit.prevent="$emit('search')">
      <div class="form-row">
        <label for="task-log-name">任务名称</label>
        <input id="task-log-name" v-model.trim="taskLogs.draft.taskname" class="input"
          placeholder="名称关键字" maxlength="200" />
      </div>
      <div class="form-row">
        <label for="task-log-state">执行状态</label>
        <select id="task-log-state" v-model="taskLogs.draft.taskstate" class="select">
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
        <input id="task-log-start" v-model="taskLogs.draft.startDate" class="input" type="date" required />
      </div>
      <div class="form-row">
        <label for="task-log-end">结束日期</label>
        <input id="task-log-end" v-model="taskLogs.draft.endDate" class="input" type="date" required />
      </div>
      <div class="filter-actions record-filter-actions">
        <button class="btn primary" type="submit">搜索</button>
        <button class="btn" type="button" @click="$emit('reset')">清空</button>
      </div>
      <div class="record-options">
        <details class="record-advanced" :open="advancedApplied">
          <summary><span>更多筛选</span><small v-if="advancedApplied" class="muted">已启用</small></summary>
          <div class="record-advanced-fields">
            <div class="form-row">
              <label for="task-log-scope">查询范围</label>
              <select id="task-log-scope" v-model="taskLogs.draft.scope" class="select">
                <option value="online">近期记录</option>
                <option value="archive">归档记录</option>
                <option value="all">近期与归档</option>
              </select>
            </div>
            <div class="form-row">
              <label for="task-log-id">任务编号</label>
              <input id="task-log-id" v-model.trim="taskLogs.draft.taskid" class="input"
                placeholder="精确匹配" maxlength="200" />
            </div>
          </div>
        </details>
        <div class="record-updates" aria-live="polite">
          <button type="button" class="btn log-update-state" :class="{ 'is-hidden': !taskLogs.newRecords }"
            :disabled="taskLogs.loading || !taskLogs.newRecords" @click="$emit('updates')">有新执行记录 · 点击查看</button>
        </div>
      </div>
      <p v-if="taskLogs.hasDraft" class="record-filter-note hint" role="status">筛选条件尚未应用</p>
      <p v-if="matrixRangeText" class="record-filter-note matrix-log-note hint">结束时间段 {{ matrixRangeText }}</p>
      <p v-if="taskLogs.refreshError" class="record-filter-note hint" role="status">{{ taskLogs.refreshError }}</p>
    </form>
    <LoadingStatus compact class="table-progress" :active="taskLogs.loading && taskLogs.rows.length > 0" label="正在更新执行记录…" />
    <LogTable kind="task" :rows="taskLogs.rows" :loading="taskLogs.loading" :error="taskLogs.error"
      @open="$emit('open', $event)" />
    <Pagination :page="taskLogs.params.currentPage" :page-size="taskLogs.params.pagesize" :total="taskLogs.total"
      :exact="false" :has-more="taskLogs.hasMore" :busy="taskLogs.loading"
      @page="$emit('page', $event)" @page-size="$emit('page-size', $event)" />
  </section>
</template>

<script setup>
import { computed } from 'vue';
import LogTable from '../components/LogTable.vue';
import Pagination from '../components/Pagination.vue';
import LoadingStatus from '../components/LoadingStatus.vue';
import { displayDateTime } from '../timebase.js';

const props = defineProps({
  taskLogs: { type: Object, required: true },
  matrixLogRange: { type: Array, default: () => [] },
});
defineEmits(['search', 'reset', 'open', 'page', 'page-size', 'updates']);

const advancedApplied = computed(() => Boolean(props.taskLogs.params.taskid || props.taskLogs.params.scope !== 'online'));
const matrixRangeText = computed(() => props.matrixLogRange.map(value => displayDateTime(value)).join(' 至 '));
</script>

<style scoped>
.execution-records-panel { overflow: clip; }
.filter-grid.record-filters {
  grid-template-columns: minmax(135px, 1.3fr) minmax(110px, .8fr) repeat(2, minmax(128px, .8fr)) auto;
}
.record-filters .input, .record-filters .select { min-width: 0; width: 100%; }
.record-options, .record-filter-note { grid-column: 1 / -1; }
.record-options { display: grid; align-items: start; }
.record-advanced, .record-updates { grid-area: 1 / 1; }
.record-advanced summary {
  width: fit-content;
  padding-block: 8px;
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

@media (max-width: 1120px) {
  .filter-grid.record-filters { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .record-filter-actions { grid-column: 1 / -1; }
  .record-filters input[type='date'] { padding-inline: 8px; }
}
@media (max-width: 350px) {
  .filter-grid.record-filters, .record-advanced-fields { grid-template-columns: minmax(0, 1fr); }
}
</style>
