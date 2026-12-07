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
          <th scope="col" role="columnheader">状态</th>
          <th scope="col" role="columnheader">结束时间</th>
          <th scope="col" role="columnheader">耗时</th>
          <th scope="col" role="columnheader">操作</th>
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
            <td class="log-task-name" role="cell">{{ row.name || row.id }}</td>
            <td class="log-task-state" role="cell"><span class="tag" :class="statusClass(row.state)">{{ row.state || '未知' }}</span></td>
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

function formatDuration(value) {
  return value != null && value !== '' && Number.isFinite(Number(value)) ? `${value} 秒` : '—';
}
</script>

<style scoped>
.execution-log-table table { min-width: 0; }
.execution-log-table td { vertical-align: middle; }
.log-task-name { overflow-wrap: anywhere; }
.log-task-time, .log-task-duration { font-variant-numeric: tabular-nums; }
.log-task-detail { width: 1%; }

@media (max-width: 680px) {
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
    grid-template-columns: minmax(0, 1fr) auto auto;
    grid-template-areas: 'name state detail' 'time state detail' 'duration state detail';
    align-items: center;
    gap: 3px 8px;
    padding: 10px var(--panel-padding);
    border-bottom: 1px solid var(--line);
  }
  .execution-log-table td { padding: 0; border: 0; }
  .log-task-name { grid-area: name; font-weight: 700; }
  .log-task-time { grid-area: time; }
  .log-task-duration { grid-area: duration; }
  .log-task-time, .log-task-duration { color: var(--muted); font-size: 12px; }
  .log-task-state { grid-area: state; }
  .log-task-detail { grid-area: detail; width: auto; }
}
</style>
