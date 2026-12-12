<template>
  <section class="panel recent-executions">
    <div class="panel-head">
      <div>
        <h2>最近 {{ displayedLimit }} 次执行结果</h2>
        <p>每列一个任务，序号 1 是最近完成的一次。点击色块查看执行详情。</p>
      </div>
      <div class="filter-actions recent-controls">
        <label>执行次数<select v-model.number="limit" class="select">
          <option v-for="count in limits" :key="count" :value="count">{{ count }} 次</option>
        </select></label>
        <label>分类<select v-model="category" class="select" aria-label="最近执行分类">
          <option value="">全部分类</option>
          <option v-for="group in allGroups" :key="group" :value="group">{{ group }}</option>
        </select></label>
        <button ref="refreshButton" type="button" class="btn" :class="{ primary: pending }" :disabled="loading"
          :aria-label="pending ? '有新的执行结果 · 更新图表' : undefined"
          @click="pending ? applyPending() : load(false)">{{ pending ? '更新图表' : '刷新结果' }}</button>
      </div>
    </div>

    <div class="panel-body recent-body">
      <p v-if="error" class="inline-alert danger" role="alert">
        {{ error }} <span v-if="data">仍显示上次读取的最近 {{ displayedLimit }} 次结果。</span>
        <button class="btn" :disabled="loading" @click="load(false)">重试</button>
      </p>
      <p v-if="loading && !data" class="hint" role="status">正在读取每个任务最近 {{ limit }} 次执行结果…</p>
      <template v-if="data">
        <div class="recent-tools">
          <input v-model="search" class="input" type="search" aria-label="搜索最近结果" placeholder="搜索任务名称或编号" />
          <label class="checkbox-row"><input type="checkbox" v-model="failuresOnly" />仅看有失败或超时的任务</label>
          <button v-if="filtered" class="clear-filter" @click="clearFilters">清空筛选</button>
          <div class="recent-total" role="status">
            <strong>{{ view.columns.length }}</strong> 个任务 · <strong>{{ total.toLocaleString() }}</strong> 次执行
          </div>
        </div>
        <div class="recent-legend" v-if="view.columns.length">
          <span><i class="success">✓</i>成功 {{ view.counts.success.toLocaleString() }}</span>
          <span><i class="failed">×</i>失败 / 超时 {{ view.counts.failed.toLocaleString() }}</span>
          <span title="取消、中断、跳过、错过调度或未知状态"><i class="other">·</i>其他 {{ view.counts.other.toLocaleString() }}</span>
          <span><i class="empty" />无记录</span>
          <span class="key-hint">方向键移动 · Enter 查看详情</span>
        </div>
        <AiAnalysis v-show="showAnalysis" :key="JSON.stringify([userKey, category, displayedLimit])"
          kind="matrix" title="AI 汇总最近执行异常" :context="{ limit: displayedLimit, category }"
          automatic :active="active && showAnalysis" />

        <div v-if="view.columns.length" class="recent-layout"
          :class="{ 'with-failures': view.failures.length, compact: compactGrid }">
          <div ref="scroll" class="recent-scroll" tabindex="0" role="region" :aria-label="`每个任务最近 ${displayedLimit} 次执行结果`"
            @scroll="rememberScroll" @keydown="navigate" @pointerenter="hovering=true" @pointerleave="hovering=false;flushPending()"
            @focusin="focused=true" @focusout="focusOut">
            <div class="recent-groups">
              <div class="recent-ranks" aria-label="最近执行序号">
                <div class="rank-spacer">序号</div>
                <span v-for="slot in slots" :key="slot">{{ slot }}</span>
              </div>
              <section v-for="group in windows" :key="group.name" class="recent-group" :style="{ width: group.width + 'px' }">
                <h3 :title="group.name"><span>{{ group.name }} <small>{{ group.total }} 项</small></span></h3>
                <div class="recent-columns" :style="{ paddingLeft: Math.min(group.width, (group.first || 0) * stride) + 'px' }">
                  <div v-for="task in group.tasks" :key="task.pid" class="recent-task" :data-task="task.pid"
                    v-memo="[task, displayedLimit, selected?.pid === task.pid && selected.key]">
                    <button v-for="slot in slots" :key="slot" class="recent-cell" :class="resultTone(task.records[slot-1])"
                      :disabled="!task.records[slot-1]" :data-slot="slot"
                      :aria-pressed="Boolean(selected?.pid === task.pid && selected.key === task.records[slot-1]?.key)"
                      :aria-label="describe(task, slot-1)"
                      @pointerenter="preview($event, task, slot-1)" @pointerleave="tooltip.hide()"
                      @focus="preview($event, task, slot-1)" @blur="tooltip.hide()" @click="openRecord(task, slot-1)">
                      <span aria-hidden="true">{{ symbols[resultTone(task.records[slot-1])] }}</span>
                    </button>
                    <button class="recent-task-name" :title="task.name + ' · ' + task.pid" :aria-label="'查看任务：' + task.name"
                      @click="emit('task', task.pid)"><span>{{ task.name }}</span></button>
                  </div>
                </div>
              </section>
            </div>
          </div>

          <section v-if="compactGrid" class="latest-panel" aria-label="最近一次执行">
            <h3>最近一次执行 <small>按矩阵列顺序排列</small></h3>
            <button v-for="{task} in view.columns" :key="task.pid" class="latest-row"
              :title="task.name + ' · ' + task.pid" @click="task.records.length ? openRecord(task, 0) : emit('task', task.pid)">
              <span>{{ task.name }}</span>
              <small>{{ task.records[0]?.time || '暂无执行记录' }}</small>
              <b :class="resultTone(task.records[0])">{{ task.records.length ? statusLabel(task.records[0].status) : '查看任务' }}</b>
            </button>
          </section>
          <aside v-if="view.failures.length" class="failure-panel" aria-label="失败与超时分布">
            <h3>失败与超时 <small>{{ view.failures.length }} 个任务</small></h3>
            <p>按次数排序，点击定位最近一次失败或超时</p>
            <button v-for="{ task, index, count } in failureRows" :key="task.pid" class="failure-row"
              :title="task.name + ' · ' + task.pid" :aria-label="`定位 ${task.name} 最近一次失败或超时，${count} 次，共 ${task.records.length} 次执行`"
              @click="focusResult(task, index + 1)">
              <span class="failure-name">{{ task.name }}</span>
              <span class="failure-count"><b>{{ count }}</b> / {{ task.records.length }}</span>
              <span class="failure-meter"><i :style="{ width: 100 * count / task.records.length + '%' }" /></span>
              <small>{{ statusLabel(task.records[index].status) }} · {{ task.records[index].time.slice(5, 16) }}</small>
            </button>
            <div class="failure-pages" v-if="failurePages > 1">
              <button class="btn" aria-label="上一页失败任务" :disabled="failurePage === 1" @click="failurePage--">上一页</button>
              <span>{{ failurePage }} / {{ failurePages }}</span>
              <button class="btn" aria-label="下一页失败任务" :disabled="failurePage === failurePages" @click="failurePage++">下一页</button>
            </div>
          </aside>
        </div>
        <p v-else class="empty-state" role="status">{{ filtered ? '没有符合筛选条件的任务。' : '暂无可显示的任务。' }}</p>
        <div v-if="selected" class="recent-selection surface-card" aria-live="polite">
          <div><strong>{{ selected.name }}</strong>
            <p>{{ statusLabel(selected.status) }} · 结束 {{ selected.time }}<template v-if="!selectionVisible"> · 已不在当前结果中</template></p>
          </div>
          <button class="btn" @click="emit('history', selected)">查看任务历史</button>
          <button class="btn" @click="selected=null">取消选择</button>
        </div>
        <MatrixTooltip ref="tooltip" />
      </template>
    </div>
  </section>
</template>

<script setup>
import { ref, shallowRef, computed, onMounted, onBeforeUnmount, watch, nextTick } from 'vue';
import { api } from '../api';
import AiAnalysis from './AiAnalysis.vue';
import MatrixTooltip from './MatrixTooltip.vue';
import { useRefreshLoop } from '../composables/useRefreshLoop.js';
import { statusLabel } from '../executionLabels';
import { readPreference, writePreference, mergeRecentSnapshot } from '../workspacePreferences.js';
import { recentView, visibleGroups, resultTone, stride } from '../recentMatrixData.js';

const props = defineProps({ active: Boolean, userKey: { type: String, default: '' } });
const emit = defineEmits(['task', 'record', 'history']);
const data = shallowRef(null), pending = shallowRef(null), selected = shallowRef(null);
const loading = ref(false), error = ref(''), hovering = ref(false), focused = ref(false);
const category = ref(''), search = ref(''), failuresOnly = ref(false);
const scroll = ref(null), tooltip = ref(null), refreshButton = ref(null);
const limits = [10, 25];
const preferenceKey = () => `wfs:recent-results:v1:${props.userKey || 'anonymous'}`;
function savedLimit() {
  const value = readPreference(preferenceKey(), {});
  return limits.includes(value?.limit) ? value.limit : 10;
}
const limit = ref(savedLimit());
const displayedLimit = computed(() => data.value?.limit ?? limit.value);
// Records arrive newest first. Reverse only the visual order, including empty slots.
const slots = computed(() => Array.from({ length: displayedLimit.value }, (_, i) => displayedLimit.value - i));
const allGroups = computed(() => [...new Set(data.value?.tasks.map(task => task.group))]);
const filtered = computed(() => category.value || search.value || failuresOnly.value);
const view = computed(() => recentView(data.value?.tasks || [], {
  category: category.value, search: search.value, failuresOnly: failuresOnly.value,
}));
const total = computed(() => view.value.counts.success + view.value.counts.failed + view.value.counts.other);
const compactGrid = computed(() => {
  const last = view.value.groups.at(-1);
  return last && view.value.columns.length <= 7 && last.offset + last.width <= 420;
});
// AI evidence is scoped to category and depth. Local text filters do not change its request.
const showAnalysis = computed(() => !search.value.trim() && view.value.counts.failed > 0);
const selectionVisible = computed(() => view.value.columns.some(({ task }) =>
  task.pid === selected.value?.pid && task.records.some(r => r.key === selected.value.key)));
const failurePage = ref(1), pageSize = 5;
const failurePages = computed(() => Math.max(1, Math.ceil(view.value.failures.length / pageSize)));
const failureRows = computed(() => view.value.failures.slice((failurePage.value - 1) * pageSize, failurePage.value * pageSize));
watch(failurePages, pages => { failurePage.value = Math.min(failurePage.value, pages); });

function clearFilters() {
  category.value = '';
  search.value = '';
  failuresOnly.value = false;
}
function resetPosition() {
  failurePage.value = 1;
  tooltip.value?.hide();
  const el = scroll.value;
  if (el) {
    el.scrollTo(0, el.scrollHeight);
    rememberScroll();
  }
}
watch([category, search, failuresOnly], resetPosition, { flush: 'post' });

let scrollTop = 0, atBottom = true, atRight = false;
const viewportLeft = ref(0), viewportWidth = ref(0);
const windows = computed(() => view.value.columns.length > 32
  ? visibleGroups(view.value.groups, viewportLeft.value, viewportWidth.value) : view.value.groups);
function rememberScroll() {
  const el = scroll.value;
  if (!props.active || !el) return;
  scrollTop = el.scrollTop;
  viewportLeft.value = el.scrollLeft;
  viewportWidth.value = el.clientWidth;
  atBottom = el.scrollHeight - el.clientHeight - scrollTop < 2;
  atRight = el.scrollLeft > 0 && el.scrollWidth - el.clientWidth - el.scrollLeft < 2;
}
watch(scroll, (element, previous, cleanup) => {
  if (!element) {
    hovering.value = focused.value = false;
    return;
  }
  resetPosition();
  // Keep the last column and newest result visible when the failure list appears
  // or the viewport shrinks, without moving a reader browsing older results.
  const observer = new ResizeObserver(() => {
    if (!props.active) return;
    if (atRight) element.scrollLeft = element.scrollWidth;
    if (atBottom) element.scrollTop = element.scrollHeight;
    rememberScroll();
  });
  observer.observe(element);
  cleanup(() => observer.disconnect());
}, { flush: 'post' });
watch(() => props.active, async active => {
  if (active) {
    await nextTick();
    scroll.value?.scrollTo(viewportLeft.value, scrollTop);
    rememberScroll();
  } else {
    tooltip.value?.hide();
    hovering.value = focused.value = false;
  }
});

const symbols = { success: '✓', failed: '×', other: '·' };
function describe(task, index) {
  const record = task.records[index];
  return `${task.name} · 最近第 ${index + 1} 次 · ${record ? statusLabel(record.status) + ' · ' + record.time : '无记录'}`;
}
function preview(event, task, index) {
  const record = task.records[index];
  if (!record || event.pointerType === 'touch') return;
  tooltip.value.show(event.currentTarget, {
    title: task.name, tone: resultTone(record),
    detail: `${statusLabel(record.status)} · 最近第 ${index + 1} 次`,
    meta: '结束 ' + record.time,
  });
}
function openRecord(task, index) {
  tooltip.value.hide();
  selected.value = { ...task.records[index], name: task.name };
  emit('record', selected.value);
}

// Render a distant virtual column before focusing it. Slot zero denotes the task name.
async function focusResult(task, slot) {
  const el = scroll.value;
  const column = view.value.columns.find(item => item.task.pid === task.pid);
  if (!el || !column) return;
  if (column.left < el.scrollLeft + 40 || column.left + stride > el.scrollLeft + el.clientWidth) {
    el.scrollLeft = Math.max(0, column.left - el.clientWidth / 2);
    rememberScroll();
    await nextTick();
  }
  const node = [...el.querySelectorAll('.recent-task')].find(item => item.dataset.task === task.pid);
  const target = node?.querySelector(slot ? `[data-slot="${slot}"]` : '.recent-task-name');
  if (!target) return;
  target.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  target.focus({ preventScroll: true });
}
function navigate(event) {
  if (event.altKey || event.metaKey || event.ctrlKey) return;
  const node = event.target.closest('.recent-task');
  if (!node) return;
  const columns = view.value.columns;
  const index = columns.findIndex(item => item.task.pid === node.dataset.task);
  if (index < 0) return;
  const task = columns[index].task;
  const slot = Number(event.target.dataset.slot || 0);
  const count = task.records.length;
  if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
    event.preventDefault();
    focusResult(task, Math.max(0, Math.min(count, slot + (event.key === 'ArrowUp' ? 1 : -1))));
    return;
  }
  const tab = event.key === 'Tab';
  if (!tab && !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
  const back = event.key === 'ArrowLeft' || (tab && event.shiftKey);
  if (tab && (columns.length <= 32 || slot !== (back ? count : 0))) return;
  const dest = event.key === 'Home' ? 0 : event.key === 'End' ? columns.length - 1 : index + (back ? -1 : 1);
  const next = columns[dest]?.task;
  if (!next) return;
  event.preventDefault();
  const nextCount = next.records.length;
  focusResult(next, tab ? (back ? 0 : nextCount) : Math.min(slot, nextCount));
}

function display(value) {
  tooltip.value?.hide();
  const changedLimit = data.value?.limit !== value.limit;
  data.value = value;
  if (selected.value) {
    const task = value.tasks.find(item => item.pid === selected.value.pid);
    if (!task || (changedLimit && !task.records.some(record => record.key === selected.value.key))) selected.value = null;
  }
  if (category.value && !allGroups.value.includes(category.value)) category.value = '';
}
function applyPending() {
  if (!pending.value) return;
  display(pending.value);
  pending.value = null;
}
function flushPending() {
  if (!hovering.value && !focused.value) applyPending();
}
function focusOut(event) {
  if (!event.currentTarget.contains(event.relatedTarget)) {
    focused.value = false;
    // Clicking “更新图表” should consume the buffer once, without a second request.
    if (event.relatedTarget !== refreshButton.value) flushPending();
  }
}

let alive = true, inFlight = false, requestId = 0;
async function load(silent = true, replace = false) {
  if (inFlight && !replace) return;
  const id = ++requestId;
  inFlight = true;
  if (!silent || !data.value) loading.value = true;
  try {
    // Continue from the newest buffered cursor while keeping the reader's grid stable.
    const latest = pending.value || data.value;
    const baseline = latest?.limit === limit.value ? latest : null;
    const incoming = await api.recentExecutionMatrix(limit.value, baseline?.cursor);
    if (!alive || id !== requestId) return;
    const value = mergeRecentSnapshot(baseline, incoming);
    error.value = '';
    if (value === data.value) return;
    const changedLimit = value.limit !== data.value?.limit;
    if (!changedLimit && silent && (hovering.value || focused.value)) {
      pending.value = value;
      return;
    }
    pending.value = null;
    display(value);
    if (changedLimit) {
      await nextTick();
      if (alive && id === requestId) resetPosition();
    }
  } catch (e) {
    if (alive && id === requestId) error.value = e.message;
    return false;
  } finally {
    if (alive && id === requestId) inFlight = loading.value = false;
  }
}
watch(limit, () => {
  writePreference(preferenceKey(), { limit: limit.value });
  pending.value = null;
  load(false, true);
}, { flush: 'sync' });
watch(() => props.userKey, () => {
  requestId++;
  inFlight = loading.value = hovering.value = focused.value = false;
  data.value = pending.value = selected.value = null;
  error.value = '';
  clearFilters();
  if (limit.value !== savedLimit()) limit.value = savedLimit();
  else if (props.active) load(false, true);
}, { flush: 'sync' });
function refresh(event) {
  if (props.active) load(event?.detail?.silent === true);
}
useRefreshLoop({ load, enabled: () => props.active });
onMounted(() => window.addEventListener('wfs:matrix-refresh', refresh));
onBeforeUnmount(() => {
  alive = false;
  window.removeEventListener('wfs:matrix-refresh', refresh);
});
</script>

<style scoped>
:global(:root[data-theme='light'] .recent-executions) {
  --recent-cell-border: var(--line);
  --recent-success-bg: #d4ecdf;
  --recent-success-ink: #175c39;
  --recent-failed-bg: #f7dce3;
  --recent-failed-ink: #8f2839;
  --recent-other-bg: #efe6d4;
  --recent-other-ink: #57472d;
}
.success { background: var(--recent-success-bg, #237b59); color: var(--recent-success-ink, white); }
.failed { background: var(--recent-failed-bg, #a83f4e); color: var(--recent-failed-ink, white); }
.other { background: var(--recent-other-bg, #645a47); color: var(--recent-other-ink, white); }
.recent-body { display: grid; gap: 14px; grid-template-columns: minmax(0, 1fr); container-type: inline-size; }
.recent-body > p { margin: 0; }
.recent-controls label, .recent-tools, .recent-legend, .recent-legend span, .failure-pages, .recent-selection {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
}
.recent-controls label { flex-wrap: nowrap; font-size: 12px; white-space: nowrap; }
.recent-controls select { max-width: 185px; min-width: 0; }
.recent-tools { gap: 8px 16px; font-size: 13px; }
.recent-tools .input { width: min(100%, 246px); }
.recent-total { margin-left: auto; color: var(--muted); font-variant-numeric: tabular-nums; }
.recent-total strong { color: var(--ink); }
.clear-filter { background: transparent; border: none; color: var(--brand-strong); padding: 6px 0; }
.clear-filter:hover { text-decoration: underline; }
.recent-legend { gap: 8px 16px; color: var(--muted-strong); font-size: 12px; }
.recent-legend span { gap: 6px; }
.recent-legend i { display: grid; place-items: center; width: 15px; height: 15px; font: 12px/1 var(--sans); border-radius: 3px; }
.key-hint { margin-left: auto; color: var(--muted); }
.recent-layout { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; align-items: start; }
.with-failures { grid-template-columns: minmax(0, 1fr) minmax(266px, 28%); }
.recent-scroll {
  min-width: 0; overflow: auto; max-height: 65dvh; border: 1px solid var(--line); border-radius: 12px;
  scrollbar-color: var(--brand) var(--panel); overscroll-behavior: contain;
  scroll-padding: 46px 8px 116px 44px;
}
.recent-scroll:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
/* Match the offsets used to bring virtualized columns into the viewport. */
.recent-groups { display: flex; gap: 24px; width: max-content; min-width: 100%; padding-right: 12px; }
.recent-ranks {
  display: grid; grid-template-rows: 40px; grid-auto-rows: 28px; gap: 6px; flex: none;
  position: sticky; z-index: 4; left: 0; width: 36px; font: 12px var(--mono); color: var(--muted);
  background: var(--panel-soft); border-right: 1px solid var(--line);
}
.recent-ranks > * { display: grid; place-items: center; }
.rank-spacer { position: sticky; top: 0; background: var(--panel-soft); font-family: var(--sans); z-index: 1; }
.recent-group { flex: none; }
.recent-group h3, .failure-panel h3, .latest-panel h3 {
  margin: 0; color: var(--ink); font-size: 13px; display: flex; align-items: center;
}
.recent-group h3 {
  position: sticky; top: 0; z-index: 3; height: 40px; margin-bottom: 6px;
  background: var(--panel); border-bottom: 1px solid var(--line);
}
.recent-group h3 span {
  position: sticky; left: 44px; max-width: min(100%, 280px); overflow: hidden;
  white-space: nowrap; text-overflow: ellipsis;
}
.recent-layout h3 small { font-weight: 400; color: var(--muted); font-size: 12px; margin-left: 4px; }
.recent-columns { display: flex; gap: 6px; }
.recent-task { display: grid; flex: none; width: 36px; gap: 6px; justify-items: center; border-radius: 6px; }
.recent-task:hover, .recent-task:focus-within { background: var(--brand-soft); }
.recent-cell {
  width: 28px; height: 28px; display: grid; place-items: center; padding: 0;
  border: 1px solid var(--recent-cell-border, rgba(255,255,255,.1)); border-radius: 5px; font-size: 13px;
}
.empty { background: transparent; border: 1px dashed var(--line-strong); cursor: default; }
.recent-cell:hover:enabled, .recent-cell[aria-pressed=true], .recent-cell:focus {
  outline: 2px solid var(--brand); outline-offset: 1px;
}
.recent-cell:focus-visible { outline-color: var(--ink); }
.recent-task-name {
  display: flex; justify-content: center; align-items: flex-start; position: sticky; bottom: 0;
  width: 36px; height: 110px; z-index: 2; padding: 8px 4px; border: 1px solid transparent; border-radius: 6px;
  background: var(--panel); color: var(--muted-strong); font: 12px/20px "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "WenQuanYi Zen Hei Mono", sans-serif;
}
.recent-task-name span {
  display: block; writing-mode: vertical-rl; text-orientation: mixed; max-height: 94px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; letter-spacing: 1px;
}
.recent-task-name:hover, .recent-task:focus-within .recent-task-name {
  color: var(--brand-strong); background: var(--panel-soft); border-color: var(--line);
}
.failure-panel, .latest-panel { min-width: 0; padding: 16px; border-radius: 12px; border: 1px solid var(--line); }
.failure-panel h3, .latest-panel h3 { justify-content: space-between; font-size: 14px; }
.latest-panel { display: none; }
@container (min-width: 1000px) {
  .compact { grid-template-columns: max-content minmax(0, 1fr); }
  .compact.with-failures { grid-template-columns: max-content minmax(0, 1fr) minmax(276px, 30%); }
  .compact .recent-scroll { min-width: 232px; }
  .latest-panel { display: block; }
}
.latest-panel h3 { margin-bottom: 10px; }
.latest-row {
  display: grid; grid-template-columns: minmax(0,1fr) auto; gap: 4px 12px; width: 100%;
  padding: 12px 0; background: transparent; border: 0; border-top: 1px solid var(--line);
  color: var(--ink); font-size: 13px; text-align: left;
}
.latest-row span { font-weight: 600; overflow-wrap: anywhere; }
.latest-row:hover span { color: var(--brand-strong); text-decoration: underline; }
.latest-row small { grid-column: 1; color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.latest-row b {
  grid-row: 1 / 3; grid-column: 2; align-self: center; padding: 3px 8px;
  border-radius: 5px; font-size: 12px; font-weight: 500; cursor: pointer;
}
.failure-panel p { margin: 4px 0 8px; font-size: 12px; color: var(--muted); }
.failure-row {
  display: grid; grid-template-columns: minmax(0,1fr) auto; gap: 5px 10px; font-size: 13px;
  padding: 10px 8px; width: calc(100% + 16px); margin-inline: -8px; text-align: left;
  color: var(--ink); border: 0; border-radius: 6px; background: transparent;
}
.failure-row:hover { background: var(--row-hover); }
.failure-row small, .failure-count { color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.failure-count b { color: var(--danger); }
.failure-name { text-overflow: ellipsis; overflow: hidden; white-space: nowrap; font-weight: 600; }
.failure-meter { height: 4px; border-radius: 2px; background: var(--line); }
.failure-meter, .failure-row small { grid-column: 1 / -1; }
.failure-meter i { display: block; height: 100%; border-radius: inherit; background: var(--danger); }
.failure-pages { justify-content: space-between; margin-top: 8px; color: var(--muted); font: 12px var(--mono); }
.failure-pages .btn { min-height: 32px; padding: 4px 10px; }
.recent-selection { min-height: 64px; gap: 12px; }
.recent-selection > div { margin-right: auto; overflow-wrap: anywhere; min-width: 0; }
.recent-selection p { font-size: 12px; color: var(--muted); margin: 6px 0 0; }
@container (max-width: 735px) {
  .with-failures { grid-template-columns: minmax(0, 1fr); }
  .recent-legend .key-hint { display: none; }
}
@container (max-width: 510px) {
  .recent-tools { gap: 4px 12px; }
  .recent-tools .input { width: 100%; }
  .recent-total { width: 100%; margin: 0; }
  .recent-legend { gap: 6px 12px; }
  .recent-selection > div { width: 100%; }
}
@media (max-width: 600px) {
  .recent-controls { display: grid; width: 100%; grid-template-columns: minmax(0, .85fr) minmax(0, 1fr) auto; }
  .recent-controls label { display: grid; gap: 4px; min-width: 0; }
  .recent-controls .btn { align-self: end; padding-inline: 9px; }
  .recent-controls select { max-width: none; padding-inline: 8px 24px; background-position: right 6px center; }
}
</style>
