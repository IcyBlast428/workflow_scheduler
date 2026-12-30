<template>
  <section class="panel recent-executions">
    <div class="panel-head">
      <div>
        <h2>最近 {{ displayedLimit }} 次执行结果</h2>
        <p>{{ horizontal ? '每行一个任务，最右侧是最新结果。' : '每列一个任务，序号 1 是最近完成的一次。' }}点击色块查看执行详情。</p>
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
          <div role="group" class="matrix-direction" aria-label="矩阵方向">
            <button v-for="item in directions" :key="item.name" type="button" :aria-pressed="horizontal === item.rows"
              @click="horizontal = item.rows">{{ item.name }}</button>
          </div>
          <select v-model="order" class="select" aria-label="执行结果排序">
            <option value="group">按分类排列</option>
            <option value="failures">失败次数 ↓</option>
            <option value="streak">连续失败 ↓</option>
            <option value="rate">成功率 ↑</option>
          </select>
          <input v-model="search" class="input" type="search" aria-label="搜索最近结果" placeholder="搜索任务名称或编号" />
          <label class="checkbox-row"><input type="checkbox" v-model="failuresOnly" />仅看有失败或超时的任务</label>
          <label class="checkbox-row" v-if="!failuresOnly"><input type="checkbox" v-model="hideSuccess" />隐藏全部成功</label>
          <button v-if="filtered" class="btn subtle clear-filter" @click="clearFilters"><ActionIcon name="close" />清空筛选</button>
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
          <div ref="scroll" class="recent-scroll" :class="{ horizontal }" :style="{ '--row-height': rowHeight + 'px', '--limit': displayedLimit }" tabindex="0" role="region" :aria-label="`每个任务最近 ${displayedLimit} 次执行结果`"
            @scroll="rememberScroll" @keydown="navigate" @pointerenter="hovering=true" @pointerleave="hovering=false;flushPending()"
            @focusin="focused=true" @focusout="focusOut">
            <div class="recent-groups">
              <div class="recent-ranks" aria-label="最近执行序号">
                <div class="rank-spacer">{{ horizontal ? '任务名称' : '序号' }}</div>
                <span v-for="slot in slots" :key="slot" :class="{ axis: axis === slot }">{{ horizontal && slot === 1 ? '最新' : slot }}</span>
              </div>
              <section v-for="group in windows" :key="group.name" class="recent-group" :style="horizontal ? {height: group.total * rowHeight + 'px'} : { width: group.width + 'px' }">
                <h3 v-if="!horizontal" :title="group.name"><span>{{ order === 'group' ? group.name : sortLabel }} <small>{{ group.total }} 项</small></span></h3>
                <div class="recent-columns" :style="horizontal ? {paddingTop: group.first * rowHeight + 'px'} : { paddingLeft: Math.min(group.width, (group.first || 0) * stride) + 'px' }">
                  <div v-for="task in group.tasks" :key="task.pid" class="recent-task" :data-task="task.pid"
                    v-memo="[task, displayedLimit, axis, order, horizontal, selected?.pid === task.pid && selected.key]">
                    <button v-for="slot in slots" :key="slot" class="recent-cell" :class="[resultTone(task.records[slot-1]), {axis: axis === slot}]"
                      :disabled="!task.records[slot-1]" :data-slot="slot"
                      :aria-pressed="Boolean(selected?.pid === task.pid && selected.key === task.records[slot-1]?.key)"
                      :aria-label="describe(task, slot-1)"
                      @pointerenter="preview($event, task, slot-1)" @pointerleave="endPreview"
                      @focus="preview($event, task, slot-1)" @blur="endPreview" @click="openRecord(task, slot-1)">
                      <span aria-hidden="true">{{ symbols[resultTone(task.records[slot-1])] }}</span>
                    </button>
                    <button class="recent-task-name" :title="task.name + ' · ' + task.pid" :aria-label="'查看任务：' + task.name"
                      @click="emit('task', task.pid)"><span>{{ task.name }}</span>
                      <small v-if="horizontal">{{ metric(task) }} · {{ task.group }}</small>
                    </button>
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
              @click="focusResult(task, index + 1, true)">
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
          <button class="btn subtle" @click="emit('history', selected)"><ActionIcon name="history" />查看任务历史</button>
          <button class="btn subtle" @click="selected=null"><ActionIcon name="close" />取消选择</button>
        </div>
        <MatrixTooltip ref="tooltip" />
      </template>
    </div>
  </section>
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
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
const search = ref(''), failuresOnly = ref(false);
const scroll = ref(null), tooltip = ref(null), refreshButton = ref(null);
const limits = [10, 25];
const preferenceKey = () => `wfs:recent-results:v1:${props.userKey || 'anonymous'}`;
function savedPreferences() {
  const value = readPreference(preferenceKey(), {});
  return {
    limit: limits.includes(value.limit) ? value.limit : 10,
    horizontal: value.horizontal === true,
    order: ['group', 'failures', 'streak', 'rate'].includes(value.order) ? value.order : 'group',
    category: typeof value.category === 'string' ? value.category : '',
  };
}
const initial = savedPreferences();
const limit = ref(initial.limit), horizontal = ref(initial.horizontal);
const order = ref(initial.order), category = ref(initial.category);
const directions = [{ name: '纵向', rows: false }, { name: '横向', rows: true }];
const axis = ref(0), hideSuccess = ref(false);
const sortLabel = computed(() => ({failures: '失败次数从多到少', streak: '连续失败从多到少', rate: '成功率从低到高'})[order.value]);
function metric(task) {
  const stats = view.value.metrics.get(task.pid);
  if (stats.rate === null) return '暂无记录';
  if (order.value === 'streak') return '连续失败 ' + stats.streak + ' 次';
  if (order.value === 'failures') return '失败 ' + stats.failures + ' 次';
  return '成功率 ' + Math.round(stats.rate * 100) + '%';
}
const displayedLimit = computed(() => data.value?.limit ?? limit.value);
// Records arrive newest first. Reverse only the visual order, including empty slots.
const slots = computed(() => Array.from({ length: displayedLimit.value }, (_, i) => displayedLimit.value - i));
const allGroups = computed(() => [...new Set(data.value?.tasks.map(task => task.group))]);
const filtered = computed(() => category.value || search.value || failuresOnly.value || hideSuccess.value);
const view = computed(() => recentView(data.value?.tasks || [], {
  category: category.value, search: search.value, failuresOnly: failuresOnly.value, hideSuccess: hideSuccess.value, order: order.value,
}));
const total = computed(() => view.value.counts.success + view.value.counts.failed + view.value.counts.other);
const compactGrid = computed(() => {
  const last = view.value.groups.at(-1);
  return !horizontal.value && last && view.value.columns.length <= 7 && last.offset + last.width <= 420;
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
  failuresOnly.value = hideSuccess.value = false;
}
function resetPosition() {
  failurePage.value = 1;
  endPreview();
  const el = scroll.value;
  if (el) {
    el.scrollTo(horizontal.value ? el.scrollWidth : 0, horizontal.value ? 0 : el.scrollHeight);
    rememberScroll();
  }
}
watch([category, search, failuresOnly, hideSuccess, horizontal, order], resetPosition, { flush: 'post' });

let scrollTop = 0, atBottom = true, atRight = false;
const viewportLeft = ref(0), viewportWidth = ref(0);
const rowHeight = 50, viewportTop = ref(0), viewportHeight = ref(0);
const windows = computed(() => {
  const { columns, groups } = view.value;
  if (!horizontal.value) return columns.length > 32 ? visibleGroups(groups, viewportLeft.value, viewportWidth.value) : groups;
  const first = Math.max(0, Math.min(columns.length - 4, Math.floor(viewportTop.value / rowHeight) - 4));
  const end = Math.ceil((viewportTop.value + viewportHeight.value) / rowHeight) + 4;
  return [{name: 'rows', total: columns.length, first, tasks: columns.slice(first, end).map(item => item.task)}];
});
function rememberScroll() {
  const el = scroll.value;
  if (!props.active || !el) return;
  scrollTop = viewportTop.value = el.scrollTop;
  viewportHeight.value = el.clientHeight;
  viewportLeft.value = el.scrollLeft;
  viewportWidth.value = el.clientWidth;
  atBottom = el.scrollHeight - el.clientHeight - scrollTop < 2;
  atRight = (horizontal.value || el.scrollLeft > 0) && el.scrollWidth - el.clientWidth - el.scrollLeft < 2;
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
    endPreview();
    hovering.value = focused.value = false;
  }
});

const symbols = { success: '✓', failed: '×', other: '·' };
function describe(task, index) {
  const record = task.records[index];
  return `${task.name} · 最近第 ${index + 1} 次 · ${record ? statusLabel(record.status) + ' · ' + record.time : '无记录'}`;
}
function endPreview() {
  axis.value = 0;
  tooltip.value?.hide();
}
function preview(event, task, index) {
  const record = task.records[index];
  if (event.pointerType === 'touch') return;
  axis.value = index + 1;
  if (!record) return;
  tooltip.value.show(event.currentTarget, {
    title: task.name + ' · ' + metric(task), tone: resultTone(record),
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
function flash(element) {
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  element?.animate?.([{boxShadow: '0 0 0 4px var(--brand)'}, {boxShadow: '0 0 0 1px transparent'}], {duration: 1050});
}
async function focusResult(task, slot, highlight = false) {
  const el = scroll.value;
  const column = view.value.columns.find(item => item.task.pid === task.pid);
  if (!el || !column) return;
  if (horizontal.value) {
    const top = view.value.columns.indexOf(column) * rowHeight;
    if (top < el.scrollTop || top + rowHeight + 40 > el.scrollTop + el.clientHeight) {
      el.scrollTop = top - el.clientHeight / 2 + rowHeight;
      rememberScroll();
      await nextTick();
    }
  } else if (column.left < el.scrollLeft + 40 || column.left + stride > el.scrollLeft + el.clientWidth) {
    el.scrollLeft = Math.max(0, column.left - el.clientWidth / 2);
    rememberScroll();
    await nextTick();
  }
  const node = [...el.querySelectorAll('.recent-task')].find(item => item.dataset.task === task.pid);
  const target = node?.querySelector(slot ? `[data-slot="${slot}"]` : '.recent-task-name');
  if (!target) return;
  target.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  target.focus({ preventScroll: true });
  if (highlight) flash(target);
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
  let key = event.key;
  if (horizontal.value) {
    if (key === 'ArrowLeft' || key === 'ArrowRight') {
      event.preventDefault();
      const destination = key === 'ArrowLeft' ? (slot >= count ? 0 : slot + 1) : (slot ? Math.max(1, slot - 1) : count);
      focusResult(task, destination);
      return;
    }
    key = ({ ArrowUp: 'ArrowLeft', ArrowDown: 'ArrowRight' })[key] || key;
  }
  if (key === 'ArrowUp' || key === 'ArrowDown') {
    event.preventDefault();
    focusResult(task, Math.max(0, Math.min(count, slot + (event.key === 'ArrowUp' ? 1 : -1))));
    return;
  }
  const tab = key === 'Tab';
  if (!tab && !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(key)) return;
  const back = key === 'ArrowLeft' || (tab && event.shiftKey);
  if (tab && ((!horizontal.value && columns.length <= 32) || slot !== (back ? count : 0))) return;
  const dest = key === 'Home' ? 0 : key === 'End' ? columns.length - 1 : index + (back ? -1 : 1);
  const next = columns[dest]?.task;
  if (!next) return;
  event.preventDefault();
  const nextCount = next.records.length;
  focusResult(next, tab ? (back ? 0 : nextCount) : Math.min(slot, nextCount));
}

function display(value) {
  endPreview();
  const changedLimit = data.value?.limit !== value.limit;
  const previous = data.value;
  data.value = value;
  if (!changedLimit && props.active) {
    const newest = new Map(previous.tasks.map(task => [task.pid, task.records[0]?.key]));
    const changed = new Set(value.tasks.filter(task => task.records.length && newest.get(task.pid) !== task.records[0].key)
      .map(task => task.pid));
    nextTick(() => {
      for (const node of scroll.value?.querySelectorAll('.recent-task') || []) {
        if (changed.has(node.dataset.task)) flash(node.querySelector('[data-slot="1"]'));
      }
    });
  }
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
watch([limit, horizontal, order, category], () => {
  writePreference(preferenceKey(), {
    limit: limit.value, horizontal: horizontal.value, order: order.value, category: category.value,
  });
});
watch(limit, () => {
  pending.value = null;
  load(false, true);
}, { flush: 'sync' });
watch(() => props.userKey, () => {
  requestId++;
  inFlight = loading.value = hovering.value = focused.value = false;
  data.value = pending.value = selected.value = null;
  error.value = '';
  clearFilters();
  const saved = savedPreferences();
  order.value = saved.order;
  category.value = saved.category;
  horizontal.value = saved.horizontal;
  if (limit.value !== saved.limit) limit.value = saved.limit;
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
.latest-row:is(:hover, :focus-visible) span { color: var(--brand-strong); }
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
.matrix-direction { display: flex; background: var(--panel-soft); border: 1px solid var(--line); padding: 3px; border-radius: var(--radius); }
.matrix-direction button { color: var(--muted-strong); padding: 5px 12px; border: 0; background: transparent; border-radius: 5px; }
.matrix-direction button[aria-pressed=true] { background: var(--accent-soft); color: var(--brand-strong); box-shadow: 0 1px 3px var(--line); }
.recent-tools select { width: auto; font-size: 13px; }
.recent-ranks .axis { color: var(--brand-strong); background: var(--brand-soft); font-weight: 700; }
.recent-cell.axis { box-shadow: 0 0 0 3px var(--brand-soft); border-color: var(--brand); }
.horizontal { --name: clamp(114px, 26cqi, 268px); scroll-padding: 42px 8px 4px var(--name); overflow-anchor: none; }
.horizontal .recent-groups { display: block; padding: 0; width: calc(var(--name) + var(--limit) * 38px); }
.horizontal .recent-ranks, .horizontal .recent-task {
  width: 100%; grid-template: 1fr / var(--name) repeat(var(--limit), minmax(38px, 1fr));
  gap: 0; align-items: center; justify-items: stretch;
}
.horizontal .recent-ranks { height: 40px; top: 0; left: auto; border: 0; font-family: var(--sans); }
.horizontal .recent-ranks > * { height: 100%; }
.horizontal .rank-spacer { left: 0; padding-left: 14px; justify-items: start; }
.horizontal .recent-columns { display: block; }
.horizontal .recent-task { height: var(--row-height); border-bottom: 1px solid var(--line); border-radius: 0; }
.horizontal .recent-cell { justify-self: center; width: min(80%, 54px); }
.horizontal .recent-task-name {
  grid-column: 1; grid-row: 1; display: grid; width: 100%; height: 100%; min-width: 0;
  grid-template-columns: minmax(0,1fr); left: 0; padding: 5px 12px; text-align: left; border-radius: 0;
}
.horizontal .recent-task-name span, .horizontal .recent-task-name small { writing-mode: horizontal-tb; letter-spacing: normal; text-overflow: ellipsis; white-space: nowrap; overflow: hidden; }
.horizontal .recent-task:is(:hover, :focus-within) .recent-task-name { background: var(--panel-soft); }
.horizontal .recent-task-name span { color: var(--ink); font-size: 13px; font-weight: 600; }
.horizontal .recent-task-name small { font-size: 11px; color: var(--muted); }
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
