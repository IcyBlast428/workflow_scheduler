<template>
  <section class="surface-card heatmap-panel" aria-label="任务执行二维热力图">
    <header class="heatmap-head">
      <div>
        <h3>按小时查看执行分布</h3>
        <p>{{ onlyAbnormal ? '格内为异常次数' : '格内为记录数' }}，点击查看代表记录，优先显示失败和超时。</p>
      </div>
      <div class="heatmap-legend">
        <span v-for="(label, status) in labels" :key="status"><i :data-status="status"></i>{{ label }}</span>
      </div>
    </header>

    <div v-if="emptyMessage" class="empty-state compact" role="status">
      <strong>{{ emptyMessage }}</strong>
      <span>{{ filtered ? '可调整筛选条件或切换日期。' : '可切换日期查看其他时段。' }}</span>
    </div>
    <template v-else>
      <div ref="viewport" class="table-wrap heatmap-table" tabindex="0" aria-label="按任务和小时浏览">
        <table aria-label="每小时执行分布">
          <thead>
            <tr>
              <th scope="col"><span class="hour-title">异常次数</span>任务 / 小时</th>
              <th v-for="(count, hour) in data.summary.hours" :key="hour" scope="col"
                class="heatmap-hour" :data-hour="hour" :class="{ current: hour === selectedHour }">
                <span class="hour-meter" :data-count="count" :title="hour + ' 点，' + count + ' 次异常'">
                  <b v-if="count">{{ compact(count) }}</b>
                  <i v-if="count" :style="{ height: Math.max(2, count / peak * 16) + 'px' }"></i>
                </span>
                {{ String(hour).padStart(2, '0') }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.task.pid" :data-pid="row.task.pid" :class="{ selected: row.task.pid === selectedPid }">
              <th scope="row">
                <button type="button" class="task-name-link" :title="row.task.name + ' · ' + row.task.pid"
                  @click="$emit('task', row.task.pid)">{{ row.task.name || row.task.pid }}</button>
                <small>{{ row.task.group }}</small>
              </th>
              <td v-for="(cell, hour) in row.cells" :key="hour">
                <button type="button" class="heatmap-cell" :data-hour="hour" :data-status="cell?.status || 'empty'"
                  :disabled="!cell" :aria-pressed="cell ? row.task.pid === selectedPid && hour === selectedHour : undefined"
                  :aria-label="row.task.name + '，' + hour + ' 点，' + (cell ? describe(cell) : '无记录')"
                  @pointerenter="show($event, row.task, cell)" @focus="show($event, row.task, cell)"
                  @pointerleave="tooltip.hide()" @blur="tooltip.hide()" @click="choose(cell)">
                  {{ cell ? compact(onlyAbnormal ? cell.abnormal : cell.count) : '' }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <footer class="heatmap-foot">
        <span>第 {{ offset + 1 }}–{{ offset + rows.length }} 个，共 {{ data.tasks.length }} 个任务</span>
        <nav v-if="pages > 1" aria-label="热力图分页">
          <button type="button" class="btn" :disabled="page === 0" @click="changePage(page - 1)">上一页</button>
          <span>{{ page + 1 }} / {{ pages }}</span>
          <button type="button" class="btn" :disabled="page + 1 === pages" @click="changePage(page + 1)">下一页</button>
        </nav>
      </footer>
    </template>
    <MatrixTooltip ref="tooltip" />
  </section>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue';
import { statusLabel } from '../executionLabels.js';
import { heatmapRows } from '../heatmapData.js';
import MatrixTooltip from './MatrixTooltip.vue';

const props = defineProps({
  data: { type: Object, required: true }, selectedPid: String, selectedRecord: Object,
  onlyAbnormal: Boolean, filtered: Boolean,
});
const emit = defineEmits(['select', 'task']);
const pageSize = 50;
const viewport = ref(null), tooltip = ref(null), page = ref(0);
const pages = computed(() => Math.max(1, Math.ceil(props.data.tasks.length / pageSize)));
const offset = computed(() => page.value * pageSize);
const rows = computed(() => heatmapRows(props.data, pageSize, offset.value));
const labels = { success: '成功', running: '执行中 / 等待', failed: '异常', cancelled: '取消' };
const peak = computed(() => Math.max(1, ...props.data.summary.hours));
const selectedHour = computed(() => props.selectedRecord && props.selectedRecord.status !== 'pending'
  ? Number(props.selectedRecord.time.slice(11, 13)) : -1);
const emptyMessage = computed(() => {
  if (!props.data.tasks.length) return props.onlyAbnormal ? '当前范围没有异常执行' : '没有匹配的任务';
  if (!props.data.records.length && !props.data.active.length) return '当前范围暂无执行记录';
  return '';
});
watch(pages, count => { if (page.value >= count) changePage(count - 1); });
watch(() => props.data, () => tooltip.value?.hide());

function compact(count) { return count > 999 ? '999+' : count; }
function describe(cell) {
  return cell.count + ' 条记录，' + cell.abnormal + ' 次异常，代表记录为' + statusLabel(cell.record.status);
}
function show(event, task, cell) {
  if (!cell) return;
  tooltip.value.show(event.currentTarget, {
    title: task.name || task.pid,
    detail: describe(cell),
    meta: cell.record.time + ' · ' + task.pid,
    tone: ['failed', 'success'].includes(cell.status) ? cell.status : 'other',
  });
}
function choose(cell) {
  tooltip.value.hide();
  emit('select', cell.record);
}
function changePage(index) {
  page.value = index;
  if (viewport.value) viewport.value.scrollTop = 0;
}
async function reveal(pid, hour) {
  const index = props.data.tasks.findIndex(task => task.pid === pid);
  if (index < 0) return;
  const target = Math.floor(index / pageSize);
  if (target !== page.value) changePage(target);
  await nextTick();
  const row = viewport.value?.querySelectorAll('tbody tr')[index % pageSize];
  const cell = row?.querySelectorAll('.heatmap-cell')[hour];
  (cell || row?.querySelector('th'))?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}
defineExpose({ reveal });
</script>

<style scoped>
.heatmap-panel {
  --task-width: 184px;
  grid-template-columns: minmax(0, 1fr);
  min-width: 0;
  gap: 12px;
}
.heatmap-head, .heatmap-legend, .heatmap-foot, .heatmap-foot nav, .heatmap-legend span {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px 14px;
}
.heatmap-head, .heatmap-foot { justify-content: space-between; }
.heatmap-head h3 { margin: 0; font-size: 16px; font-weight: 600; color: var(--ink-strong); }
.heatmap-head p { margin: 4px 0 0; }
.heatmap-head p, .heatmap-foot, .heatmap-legend { font-size: 12px; color: var(--muted-strong); }
.heatmap-legend span { gap: 6px; }
.heatmap-legend i { width: 10px; height: 10px; border-radius: 3px; background: currentColor; }
[data-status='success'] { color: var(--success); --tone: var(--success-soft); }
[data-status='failed'] { color: var(--danger); --tone: var(--danger-soft); }
[data-status='running'] { color: var(--warning-ink); --tone: var(--warning-soft); }
[data-status='cancelled'] { color: var(--muted-strong); --tone: var(--tag-info-bg); }

.heatmap-table {
  max-height: clamp(240px, 50dvh, 540px); isolation: isolate;
  scroll-padding: 64px 0 0 var(--task-width);
  border: 1px solid var(--line); border-radius: var(--radius);
}
.heatmap-table table { min-width: calc(var(--task-width) + 768px); border-spacing: 0; }
.heatmap-table th, .heatmap-table td { padding: 2px; vertical-align: middle; text-align: center; }
.heatmap-table th:first-child {
  width: var(--task-width); padding: 5px 12px; text-align: left;
  box-shadow: 1px 0 var(--line); background: var(--panel);
}
.heatmap-table thead th {
  position: sticky; top: 0; z-index: 3; background: var(--table-head); border-bottom: 1px solid var(--line);
}
.heatmap-table thead th:first-child { z-index: 4; background: var(--table-head); }
.heatmap-table tbody th { top: auto; }
.heatmap-table tbody th, .heatmap-table td { border-bottom: 1px solid var(--line); }
.heatmap-table tbody tr:last-child > * { border-bottom: 0; }
.heatmap-table tbody tr:is(:hover, :focus-within, .selected) > * { background: var(--row-hover); }
.heatmap-table .selected th:first-child { box-shadow: inset 3px 0 var(--brand), 1px 0 var(--line); }
.heatmap-table .task-name-link, .heatmap-table small {
  display: block; max-width: 100%; overflow: hidden; white-space: nowrap; text-overflow: ellipsis;
}
.heatmap-table .task-name-link { font-size: 13px; font-weight: 600; }
.heatmap-table small { color: var(--muted); font-size: 11px; font-weight: 400; }
.hour-title, .hour-meter {
  display: flex; flex-direction: column; align-items: center; justify-content: flex-end;
  height: 34px; margin-bottom: 3px; color: var(--danger);
}
.hour-title { align-items: flex-start; justify-content: center; font-size: 12px; }
.hour-meter i { width: 55%; border-radius: 3px 3px 0 0; background: currentColor; opacity: .7; }
.hour-meter b { font-weight: 600; }
.heatmap-table .heatmap-hour.current { color: var(--brand-strong); background: var(--brand-soft); }
.heatmap-cell {
  min-height: 32px; padding: 0; font-weight: 600; font-variant-numeric: tabular-nums;
  border-color: transparent; background: var(--tone, var(--panel-soft));
}
.heatmap-cell:disabled { opacity: 1; }
.heatmap-cell[data-status='failed'] { border-color: var(--danger-edge); }
.heatmap-cell:not(:disabled):hover { border-color: currentColor; }
.heatmap-cell[aria-pressed='true'] { box-shadow: inset 0 0 0 2px currentColor; }
.heatmap-cell:focus-visible { outline-offset: 0; }
.heatmap-foot nav { gap: 10px; }
.heatmap-foot .btn { padding: 4px 10px; min-height: 32px; }
@media (max-width: 760px) {
  .heatmap-panel { --task-width: 120px; padding: 12px; }
  .heatmap-table th:first-child { padding-inline: 8px; }
  .heatmap-table table { min-width: calc(var(--task-width) + 864px); }
  .heatmap-cell, .heatmap-foot .btn { min-height: 36px; }
}
@media (max-width: 400px) { .heatmap-panel { --task-width: 96px; } }
</style>
