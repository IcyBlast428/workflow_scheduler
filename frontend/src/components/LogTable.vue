<template>
  <div v-if="error" class="error-state" role="alert">{{ error }}</div>
  <div v-if="!rows.length && !error" class="empty-state">
    <strong>{{ loading ? '正在读取记录' : '当前时间范围内没有记录' }}</strong>
    <span v-if="!loading">{{ isTask ? '可调整日期或筛选条件。' : '这段时间没有平台事件。' }}</span>
  </div>
  <div v-else-if="rows.length" class="table-wrap" :class="{ 'execution-log-table': isTask }">
    <table role="table" :aria-label="isTask ? '执行记录' : undefined">
      <thead role="rowgroup">
        <tr v-if="isTask" role="row">
          <th scope="col" role="columnheader">任务名称</th>
          <th scope="col" role="columnheader" class="state-heading">状态</th>
          <th scope="col" role="columnheader" class="time-heading">结束时间</th>
          <th scope="col" role="columnheader" class="duration-heading">耗时</th>
          <th scope="col" role="columnheader" class="detail-heading">操作</th>
        </tr>
        <tr v-else>
          <th scope="col">任务 ID</th>
          <th scope="col">任务名称</th>
          <th scope="col">报错时间</th>
          <th scope="col">操作</th>
        </tr>
      </thead>
      <tbody role="rowgroup">
        <tr v-for="row in rows" :key="`${row.logid || row.id}-${row.datetime}`" role="row">
          <template v-if="isTask">
            <td class="log-task-name" role="cell">
              <span>{{ row.name || row.id }}</span>
              <small v-if="row.name && row.id && row.id !== row.name" class="mono" :title="row.id">{{ row.id }}</small>
            </td>
            <td class="log-task-state" role="cell">
              <span class="tag" :class="stateTone(row.state)">{{ row.state || '未知' }}</span>
            </td>
            <td class="log-task-time" role="cell">{{ displayDateTime(row.datetime) }}</td>
            <td class="log-task-duration" role="cell">{{ formatDuration(row.times) }}</td>
          </template>
          <template v-else>
            <td class="mono cell-strong">{{ row.id }}</td>
            <td>{{ row.name }}</td>
            <td class="nowrap">{{ row.datetime || '-' }}</td>
          </template>
          <td class="log-task-detail" role="cell">
            <button class="btn" type="button" @click="$emit('open', row)">详情</button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup>
import { computed } from 'vue';
import { statusClass } from '../executionLabels.js';
import { displayDateTime } from '../timebase.js';

const props = defineProps({
  kind: { type: String, required: true },
  rows: { type: Array, required: true },
  loading: Boolean,
  error: { type: String, default: '' },
});
defineEmits(['open']);

const isTask = computed(() => props.kind === 'task');

function stateTone(state) {
  return ['重启中断', '并发跳过', '已跳过', '错过调度'].includes(state) ? 'warning' : statusClass(state);
}

function formatDuration(value) {
  return value != null && value !== '' && Number.isFinite(Number(value)) ? `${value} 秒` : '—';
}
</script>

<style scoped>
.log-task-detail { width: 1%; }
.execution-log-table { container: execution-logs / inline-size; }
.execution-log-table table { min-width: 0; table-layout: fixed; }
.execution-log-table th { padding-block: 10px; }
.state-heading { width: max(116px, 16%); }
.time-heading { width: max(174px, 22%); }
.duration-heading { width: max(96px, 12%); }
.detail-heading { width: max(96px, 12%); }
.execution-log-table td { padding-block: 7px; vertical-align: middle; }
.execution-log-table th:first-child, .log-task-name { padding-inline-start: var(--panel-padding); }
.log-task-name { overflow-wrap: anywhere; color: var(--ink-strong); font-weight: 600; }
.log-task-name .mono {
  display: block;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  color: var(--muted);
  font-weight: 400;
  line-height: 16px;
}
.log-task-state .tag { max-width: 100%; white-space: normal; overflow-wrap: anywhere; }
.log-task-state .tag::before {
  content: '';
  flex: none;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}
.log-task-time, .log-task-duration { font-size: 13px; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.log-task-time { color: var(--muted-strong); }
.duration-heading, .log-task-duration { text-align: right; }
.detail-heading, .execution-log-table .log-task-detail { text-align: center; }
.execution-log-table .log-task-detail > .btn {
  border-color: transparent;
  background: transparent;
  color: var(--brand-strong);
  padding-inline: 8px;
  font-weight: 600;
}
.execution-log-table .log-task-detail > .btn::after {
  content: '';
  width: 5px;
  height: 5px;
  border: solid currentColor;
  border-width: 1.5px 1.5px 0 0;
  transform: rotate(45deg);
}
.execution-log-table .log-task-detail > .btn:is(:hover, :focus-visible) {
  background: var(--brand-soft);
  box-shadow: none;
}

@container execution-logs (max-width: 650px) {
  .execution-log-table table, .execution-log-table tbody { display: block; }
  .execution-log-table thead {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }
  .execution-log-table tbody tr {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(56px, .4fr) 84px;
    grid-template-areas: 'name name state' 'time duration detail';
    align-items: center;
    gap: 3px 8px;
    padding: 10px 14px 6px;
    border-bottom: 1px solid var(--line);
  }
  .execution-log-table td { min-width: 0; padding: 0; border: 0; }
  .log-task-name { grid-area: name; }
  .log-task-time { grid-area: time; }
  .log-task-duration { grid-area: duration; }
  .log-task-time, .log-task-duration { font-size: 12px; }
  .log-task-state { grid-area: state; justify-self: end; }
  .log-task-detail { grid-area: detail; width: auto; justify-self: end; }
  .execution-log-table .log-task-detail > .btn { min-height: 36px; }
}
@container execution-logs (max-width: 320px) {
  .execution-log-table tbody tr {
    grid-template-columns: minmax(0, 1fr) 84px;
    grid-template-areas: 'name state' 'time detail' 'duration detail';
    padding: 10px 12px;
  }
  .log-task-duration { text-align: left; }
}
</style>
