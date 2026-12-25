<template>
  <section class="panel execution-queue" aria-label="执行队列">
    <div class="panel-body">
      <header class="queue-heading">
        <h2>全局队列</h2>
        <div v-if="loaded" class="queue-health">
          <span v-if="state.reason" class="tag warning">{{ state.reason }}</span>
          <span>CPU {{ percent(state.cpu_percent) }} · 内存 {{ percent(state.memory_percent) }}
            · 数据盘可用 {{ diskSpace(state.disk_free_mb) }}</span>
          <span>更新于 {{ updatedAt }}</span>
        </div>
      </header>
      <section class="queue-overview" aria-label="积压趋势">
        <div class="queue-summary" aria-label="队列概况">
          <button v-for="key in quickFilters" :key="key" type="button" class="mini-stat"
            :data-status="key" :aria-label="'筛选' + statuses[key]" :aria-pressed="applied.status === key"
            :aria-description="state.counts ? (state.counts[key] || 0) + ' 条' : undefined"
            :class="{ attention: state.counts?.[key] > 0 }" :disabled="locked" @click="quickSearch(key)">
            <span>{{ statuses[key] }}<small v-if="key === 'expired' || key === 'rejected'"> · 24h</small></span>
            <strong>{{ state.counts ? state.counts[key] || 0 : '—' }}</strong>
          </button>
          <div class="mini-stat"><span>近 5 分钟净增</span><strong>{{ growth }}</strong></div>
          <div class="mini-stat"><span>当前最长等待</span><strong>{{ waiting(state.oldest_wait_seconds) }}</strong></div>
        </div>
        <div class="capacity-bars" role="group" aria-label="名额与容量">
          <div v-for="bar in capacityBars" :key="bar.name" class="capacity-item" :class="{ full: bar.ratio === 1 }">
            <span>{{ bar.name }}<small v-if="bar.shared"> · 随全局</small></span>
            <b>{{ bar.used ?? '—' }} / {{ bar.max || '—' }}</b>
            <div class="capacity-track" :role="bar.ratio == null ? undefined : 'meter'" :aria-label="bar.name"
              aria-valuemin="0" :aria-valuemax="bar.max" :aria-valuenow="bar.ratio == null ? undefined : Math.min(bar.used, bar.max)"
              :aria-valuetext="bar.ratio == null ? undefined : bar.used + ' / ' + bar.max">
              <i v-if="bar.ratio != null" :style="{ width: 100 * bar.ratio + '%' }" />
            </div>
          </div>
        </div>
        <div v-if="state.backlog" class="queue-stats">
          <span>近 15 分钟峰值 <b>{{ state.backlog.peak ?? '—' }}</b></span>
          <button v-if="state.counts?.merged" type="button" class="btn" :disabled="locked" @click="quickSearch('merged')">24 小时已合并 {{ state.counts.merged }} 次</button>
          <small v-if="!state.backlog.live">等待积压采样</small>
          <small v-else-if="state.backlog.observed_seconds < 900">已采样 {{ waiting(state.backlog.observed_seconds) }}</small>
        </div>
      </section>
      <p v-if="state.backlog?.warning" class="inline-alert warning" role="alert">积压预警 · {{ state.backlog.warning }}</p>
      <p class="hint">以上统计不受筛选影响。等待超时与未接收按近 24 小时创建的请求统计，点击数字可筛选保留期内的记录。</p>

      <form class="queue-filters" @submit.prevent="search">
        <label>任务名称或 ID<input v-model.trim="query" class="input" type="search" maxlength="200" placeholder="按名称或编号搜索"></label>
        <label>请求状态
          <select v-model="status" class="select" aria-label="请求状态">
            <option value="">全部状态</option>
            <option v-for="(label, value) in statuses" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
        <div class="filter-actions">
          <button class="btn primary" type="submit" :disabled="locked">查询</button>
          <button class="btn" type="button" :disabled="locked" @click="reset"><ActionIcon name="close" />清空筛选</button>
          <button class="btn" type="button" :disabled="locked" @click="load()">{{ loading ? '刷新中…' : '刷新队列' }}</button>
        </div>
      </form>
      <div v-if="error" class="inline-alert danger" role="alert">
        <strong>{{ error }}</strong>
        <span v-if="loaded">仍显示上次成功读取的结果。</span>
        <button class="btn" type="button" :disabled="locked" @click="load()">重试读取</button>
      </div>
      <div v-if="feedback" role="status" class="inline-alert" :class="feedbackError ? 'danger' : 'success'">{{ feedback }}</div>
      <div class="queue-context">
        <h3>请求列表 <small v-if="loaded">共 {{ state.total }} 条</small></h3>
        <span v-if="applied.pid" class="exact-filter">任务 ID 精确匹配
          <span class="mono" :title="applied.pid">{{ applied.pid }}</span>
          <button type="button" aria-label="移除任务 ID 筛选" :disabled="locked" @click="removePid"><ActionIcon name="close" /></button>
        </span>
        <span v-if="applied.query" class="query-term" :title="applied.query">包含 {{ applied.query }}</span>
        <span v-if="applied.status" class="tag" :class="tone(applied.status)">{{ statuses[applied.status] }}</span>
        <span v-if="dirty && !loading" class="draft-hint">筛选条件尚未应用</span>
        <span v-if="reviewing" class="draft-hint">核对期间暂停自动刷新</span>
      </div>
      <div v-if="items.length" ref="scrollArea" class="table-wrap queue-scroll" :aria-busy="loading">
        <table class="queue-table" role="table" aria-label="队列请求">
          <thead role="rowgroup">
            <tr role="row">
              <th scope="col" role="columnheader">任务 / 类型</th>
              <th scope="col" role="columnheader">状态 / 等待</th>
              <th scope="col" role="columnheader">创建时间 / 最晚启动</th>
              <th scope="col" role="columnheader">等待原因或结果说明</th>
              <th scope="col" role="columnheader">操作</th>
            </tr>
          </thead>
          <tbody role="rowgroup">
            <tr v-for="item in items" :key="item.id" role="row" :data-request="item.id" :data-pid="item.pid"
              :data-status="item.status" :class="{ expanded: expanded === item.id }" @keydown.esc="collapse($event)">
              <td role="cell" class="queue-task">
                <button type="button" class="task-name-link" :title="(item.task_name || item.pid) + ' · ' + item.pid"
                  @click="$emit('detail', item.pid)">{{ item.task_name || item.pid }}</button>
                <small v-if="item.task_name && item.task_name !== item.pid" class="mono task-id" :title="item.pid">{{ item.pid }}</small>
                <small class="cell-subtitle" :title="item.id">{{ kinds[item.kind] || item.kind }} · {{ expanded === item.id ? item.id : shortRequestId(item.id) }}</small>
              </td>
              <td role="cell" class="queue-state">
                <span class="tag" :class="tone(item.status)">{{ item.kind === 'missed' && item.status === 'expired' ? '已错过' : statuses[item.status] || item.status }}</span>
                <small v-if="item.status === 'pending' && (item.queue_priority || item.long_task)" class="cell-subtitle">{{ [item.queue_priority === 1 ? '高优先级' : item.queue_priority === -1 ? '低优先级' : '', item.long_task ? '长任务' : ''].filter(Boolean).join(' · ') }}</small>
                <small v-if="item.status === 'pending'" class="cell-subtitle">已等 {{ waiting(item.wait_seconds) }}</small>
              </td>
              <td role="cell" class="queue-time">
                <span><b>创建</b>{{ displayDateTime(item.created_at) }}</span>
                <small class="cell-subtitle" v-if="item.kind === 'direct'">即时提交</small>
                <small class="cell-subtitle" v-else-if="item.kind === 'missed'"><b>原计划</b>{{ displayDateTime(item.due_at) }}</small>
                <small class="cell-subtitle" v-else><b>最晚</b>{{ displayDateTime(item.expires_at, '旧请求未设期限') }}</small>
              </td>
              <td role="cell" class="queue-reason"><span :class="{ waiting: item.status === 'pending' }">{{ requestMessage(item) }}</span></td>
              <td role="cell" class="queue-actions">
                <div class="filter-actions">
                  <button v-if="item.status === 'pending'" type="button" class="btn danger cancel-request"
                    :disabled="locked || !!error" @click="updateRequest(item)">取消请求</button>
                  <button v-if="item.confirmable" type="button" class="btn warning"
                    :disabled="locked || !!error" @click="updateRequest(item)">确认补跑最近一次</button>
                  <button v-if="item.status === 'unknown'" type="button" class="btn warning"
                    :disabled="locked || !!error" @click="reviewing = item">核对执行</button>
                  <button v-if="item.run_id" type="button" class="btn subtle" @click="$emit('execution', item.run_id)"><ActionIcon name="log" />查看执行</button>
                  <button type="button" class="btn subtle queue-investigate" :aria-expanded="expanded === item.id"
                    @click="expanded = expanded === item.id ? '' : item.id">关联排查</button>
                </div>
                <div v-if="expanded === item.id" class="queue-related" role="group" aria-label="关联排查">
                  <button type="button" class="btn subtle" @click="investigate(item, 'history')">执行记录</button>
                  <button v-if="canInvestigate" type="button" class="btn subtle" @click="investigate(item, 'events')">平台事件</button>
                  <button v-if="canInvestigate" type="button" class="btn subtle" @click="investigate(item, 'alerts')">通知告警</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else-if="loaded" class="empty-state compact">{{ applied.pid || applied.query || applied.status ? '没有匹配的请求，可清空筛选重试。' : '暂无执行请求。' }}</p>
      <p v-else-if="loading" class="hint" role="status">正在读取队列…</p>
      <DispatchReview v-if="reviewing" :key="reviewing.id" :item="reviewing" :confirm="confirm" @close="reviewing=null" @resolved="reviewed" />
      <div class="queue-pagination" v-if="loaded">
        <span class="hint">终态请求保留 7 天，待核对请求持续保留。已派发表示已交给执行器。</span>
        <nav v-if="pages > 1" aria-label="队列分页">
          <button type="button" class="btn" :disabled="locked || applied.page <= 1" @click="go(-1)">上一页</button>
          <span>第 {{ applied.page }} / {{ pages }} 页</span>
          <button type="button" class="btn" :disabled="locked || applied.page >= pages" @click="go(1)">下一页</button>
        </nav>
      </div>
      <DispatchCapacity v-if="state.capacity" :report="state.capacity" />
    </div>
  </section>
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useRefreshLoop } from '../composables/useRefreshLoop.js';
import { cancelRequestPrompt, missedRequestPrompt, shortRequestId } from '../composables/useTaskActions.js';
import DispatchReview from './DispatchReview.vue';
import DispatchCapacity from './DispatchCapacity.vue';
import { api } from '../api';
import { displayDateTime } from '../timebase';

const props = defineProps({
  confirm: Function, active: { type: Boolean, default: true }, canInvestigate: Boolean,
  queueFilter: { type: Object, default: null },
});
const emit = defineEmits(['execution', 'detail', 'investigate', 'filter-change']);
const statuses = {
  pending:'等待派发', dispatching:'派发中', accepted:'已派发', expired:'等待超时',
  rejected:'未接收', unknown:'待人工核对', reviewed:'已人工结案', merged:'已合并', cancelled:'已取消',
};
const quickFilters = ['pending', 'unknown', 'expired', 'rejected'];
const kinds = { missed:'停机漏调', direct:'手动执行', scheduled:'自动计划', manual:'参数化执行', trial:'试运行', retry:'重试', backfill:'补跑', replay:'历史重跑' };
const tone = status => ({ pending:'queued', dispatching:'active', expired:'warning', rejected:'danger', unknown:'warning' })[status] || 'info';
const growth = computed(() => {
  const count = state.value.backlog?.growth_5m;
  return count == null ? '—' : count > 0 ? '+' + count : String(count);
});
function diskSpace(mb) {
  if (mb == null) return '待采样';
  return mb < 1024 ? mb + ' MiB' : (mb / 1024).toFixed(1) + ' GiB';
}
const percent = value => value == null ? '待采样' : value + '%';
function waiting(value) {
  if (value == null) return '—';
  if (value < 60) return value + ' 秒';
  if (value < 3600) return Math.floor(value / 60) + ' 分 ' + value % 60 + ' 秒';
  return Math.floor(value / 3600) + ' 时 ' + Math.floor(value / 60) % 60 + ' 分';
}
function requestMessage(item) {
  if (item.status !== 'pending') return item.message || '—';
  if (item.message) return item.message;
  const s = state.value;
  if (s.reason || s.resource_reason) return '全局 · ' + (s.reason || s.resource_reason);
  if (s.max_active && s.active >= s.max_active) return '全局执行名额已满';
  return '等待派发检查';
}

const state = ref({}), loaded = ref(false), loading = ref(false), updatedAt = ref('');
const feedback = ref(''), feedbackError = ref(false), error = ref('');
const reviewing = ref(null), busy = ref(false), expanded = ref(''), scrollArea = ref(null);
const locked = computed(() => loading.value || busy.value || Boolean(reviewing.value));
const capacityBars = computed(() => {
  const s = state.value;
  const bar = (name, used, max, shared = false) => ({
    name, used, max, shared,
    ratio: max > 0 && Number.isFinite(used) ? Math.min(1, Math.max(0, used / max)) : null,
  });
  return [
    bar('当前执行名额', s.active, s.max_active),
    bar('长任务名额', s.long_active, s.max_long_active === 0 ? s.max_active : s.max_long_active, s.max_long_active === 0),
    bar('排队容量', s.backlog?.occupied, s.backlog?.maximum),
  ];
});
const items = computed(() => state.value.items || []);
const pages = computed(() => Math.max(1, Math.ceil((state.value.total || 0) / (state.value.page_size || 25))));

// Preserve unsubmitted edits during polling. Only the server response commits pagination and URL state.
const query = ref(''), status = ref('');
const applied = ref({ pid: '', query: '', status: '', page: 1 });
const dirty = computed(() => query.value !== applied.value.query || status.value !== applied.value.status);
let requested = applied.value, mounted = false, generation = 0, inFlight = false, confirming = false;
const same = (a, b) => a.pid === b.pid && a.query === b.query && a.status === b.status && a.page === b.page;
watch(() => props.queueFilter, filter => {
  if (!filter) return;
  const next = {
    pid: filter.pid || '', query: filter.query || '',
    status: Object.hasOwn(statuses, filter.status) ? filter.status : '', page: filter.page || 1,
  };
  if (same(next, requested)) return;
  query.value = next.query;
  status.value = next.status;
  requested = next;
  feedback.value = '';
  if (mounted && props.active) load();
}, { immediate: true });

// Polling can insert earlier requests. Keep the first visible request anchored while reading a long page.
function scrollAnchor() {
  const area = scrollArea.value;
  if (!area?.scrollTop) return null;
  const top = area.getBoundingClientRect().top + area.querySelector('thead').offsetHeight;
  const row = Array.from(area.querySelectorAll('tbody tr')).find(node => node.getBoundingClientRect().bottom > top);
  return row && { row, offset: row.offsetTop };
}

async function load(silent = false) {
  if (!props.active || busy.value || confirming || reviewing.value || (silent && inFlight)) return;
  const seq = ++generation;
  const params = requested;
  inFlight = true;
  if (!silent) loading.value = true;
  try {
    const result = await api.dispatchStatus({ ...params, capacity: 1 });
    if (!mounted || seq !== generation || params !== requested) return;
    const next = { ...params, page: result.page || 1 };
    const changed = !same(applied.value, next);
    const anchor = !changed && props.active && scrollAnchor();
    state.value = result;
    applied.value = requested = next;
    if (changed || !items.value.some(item => item.id === expanded.value)) expanded.value = '';
    loaded.value = true;
    updatedAt.value = displayDateTime(new Date().toISOString()).slice(11, 19);
    error.value = '';
    if (props.active && (changed || params.page !== next.page)) emit('filter-change', { ...next });
    if (changed || anchor) {
      await nextTick();
      if (seq !== generation || !scrollArea.value) return;
      if (changed) scrollArea.value.scrollTop = 0;
      else if (anchor.row.isConnected) scrollArea.value.scrollTop += anchor.row.offsetTop - anchor.offset;
    }
  } catch (err) {
    if (mounted && seq === generation && params === requested) error.value = err.message || '读取队列失败。';
    return false;
  } finally {
    if (mounted && seq === generation) loading.value = inFlight = false;
  }
}
function search() {
  if (locked.value) return;
  requested = { ...requested, query: query.value, status: status.value, page: 1 };
  feedback.value = '';
  load();
}
function quickSearch(key) {
  status.value = applied.value.status === key ? '' : key;
  search();
}
function removePid() {
  requested = { ...applied.value, pid: '', page: 1 };
  feedback.value = '';
  load();
}
function reset() {
  query.value = status.value = '';
  requested = { ...requested, pid: '' };
  search();
}
function go(delta) {
  requested = { ...applied.value, page: applied.value.page + delta };
  feedback.value = '';
  load();
}
function collapse(event) {
  if (!expanded.value) return;
  expanded.value = '';
  event.currentTarget.querySelector('.queue-investigate')?.focus();
}
function investigate(item, target) {
  if (target !== 'history' && !props.canInvestigate) return;
  emit('investigate', {
    target, pid: item.pid, at: item.created_at || item.due_at || '',
    status: applied.value.status, page: applied.value.page,
  });
}
function reviewed(result) {
  feedbackError.value = false;
  feedback.value = result.message;
  reviewing.value = null;
}
watch(reviewing, item => {
  if (item) {
    generation++;
    inFlight = false;
  } else load();
});
async function updateRequest(item) {
  if (locked.value || confirming || (!item.confirmable && item.status !== 'pending') || error.value) return;
  confirming = true;
  generation++;
  inFlight = false;
  try {
    const prompt = item.confirmable ? missedRequestPrompt(item) : cancelRequestPrompt(item, kinds[item.kind]);
    if (!await props.confirm(prompt) || !mounted || !props.active) return;
    busy.value = true;
    if (item.confirmable) {
      const receipt = await api.submitExecutionRequest(item.pid, {action: 'confirm_missed', id: item.id});
      feedback.value = '补跑请求 ' + shortRequestId(receipt.id) + ' 已保存。';
    } else {
      await api.cancelExecutionRequest(item.id);
      feedback.value = '请求 ' + shortRequestId(item.id) + ' 已取消。';
    }
    feedbackError.value = false;
  } catch (err) {
    feedbackError.value = true;
    feedback.value = err.message;
  } finally {
    confirming = false;
    if (busy.value) {
      busy.value = false;
      if (mounted) load();
    }
  }
}
function refresh(event) { load(event?.detail?.silent === true); }
onMounted(() => {
  mounted = true;
  window.addEventListener('wfs:matrix-refresh', refresh);
});
onBeforeUnmount(() => {
  mounted = false;
  generation++;
  window.removeEventListener('wfs:matrix-refresh', refresh);
});
useRefreshLoop({ load: () => inFlight || load(loaded.value), enabled: () => props.active });
</script>

<style scoped>
.execution-queue { container: queue / inline-size; min-width: 0; font-variant-numeric: tabular-nums; }
.panel-body { display: grid; grid-template-columns: minmax(0,1fr); gap: 14px; }
.execution-queue p, h2, h3 { margin: 0; }
h2, h3 { font-size: 16px; font-weight: 600; color: var(--ink-strong); }
h3 small { font-size: 12px; font-weight: 400; color: var(--muted); }
.queue-heading, .queue-health, .queue-context, .queue-pagination, .queue-pagination nav, .queue-related, .exact-filter {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px 12px; min-width: 0;
}
.queue-stats { display: flex; flex-wrap: wrap; gap: 8px 20px; align-items: center; color: var(--muted-strong); font-size: 13px; }
.queue-stats b { color: var(--ink-strong); margin-left: 4px; }
.queue-heading, .queue-pagination { justify-content: space-between; }
.queue-health, .queue-context, .queue-pagination { font-size: 13px; color: var(--muted-strong); }
.queue-health .tag { white-space: normal; overflow-wrap: anywhere; }
.queue-overview { display: grid; min-width: 0; gap: 12px; grid-template-columns: minmax(0,1fr); }
.capacity-bars { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); gap: 16px 30px; padding: 4px 0; }
.capacity-item { display: grid; grid-template-columns: 1fr auto; gap: 8px; font-size: 13px; color: var(--muted-strong); }
.capacity-item b { color: var(--ink); }
.capacity-track { grid-column: 1 / -1; border-radius: 6px; height: 6px; background: var(--line); }
.capacity-track i { display: block; height: 100%; border-radius: inherit; background: var(--success); }
.full .capacity-track i { background: var(--warning-ink); }
.full b, .queue-reason .waiting { color: var(--warning-ink); }
@container queue (max-width: 660px) { .capacity-bars { grid-template-columns: 1fr; } }
@media (prefers-reduced-motion: no-preference) { .capacity-track i { transition: width .24s ease-out; } }
.queue-summary { display: grid; grid-template-columns: repeat(6, minmax(0,1fr)); gap: 10px; }
.mini-stat {
  position: relative; background: var(--panel-soft); text-align: left; font-weight: 400;
  padding: 12px; gap: 6px; color: var(--ink); border: 1px solid transparent;
}
.mini-stat > span { color: var(--muted-strong); }
.mini-stat strong { font-size: 21px; font-weight: 600; }
.mini-stat strong small { font-size: 15px; }
button.mini-stat::after, .queue-investigate::after {
  content: ''; width: 5px; height: 5px; border: solid currentColor;
  border-width: 0 1.5px 1.5px 0; transform: rotate(-45deg);
}
button.mini-stat::after { position: absolute; bottom: 20px; right: 14px; color: var(--muted); }
button.mini-stat strong { padding-right: 12px; }
button.mini-stat:is(:hover, [aria-pressed='true']) { border-color: var(--brand); background: var(--accent-soft); }
.mini-stat.attention strong { color: var(--warning-ink); }
.mini-stat.attention[data-status='pending'] strong { color: var(--queued); }
.mini-stat.attention[data-status='rejected'] strong { color: var(--danger); }
.queue-filters {
  display: grid; grid-template-columns: minmax(180px, 1fr) minmax(144px, .55fr) auto;
  gap: 12px; align-items: end; border-top: 1px solid var(--line); padding-top: 14px;
}
.queue-filters label { display: grid; gap: 6px; font-size: 13px; }
.queue-filters .input, .queue-filters .select { min-width: 0; width: 100%; }
.inline-alert { justify-items: start; color: var(--ink); overflow-wrap: anywhere; }
.draft-hint { color: var(--warning-ink); }
.query-term, .exact-filter .mono, .task-id {
  display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; max-width: 100%;
}
.exact-filter { gap: 6px; border-radius: var(--radius); padding-left: 8px; background: var(--brand-soft); color: var(--brand-strong); }
.exact-filter .mono { max-width: min(42vw, 260px); }
.exact-filter button { display: grid; place-items: center; width: var(--compact-height); height: var(--compact-height); border: 0; color: inherit; background: transparent; border-radius: var(--radius); }
.exact-filter button:enabled:hover { background: var(--brand-soft); }

.queue-scroll {
  position: relative; overflow-anchor: none;
  max-height: clamp(300px, 58dvh, 720px); scroll-padding-top: 44px;
  border: 1px solid var(--line); border-radius: var(--radius);
}
.queue-table { min-width: 0; table-layout: fixed; border-collapse: separate; border-spacing: 0; }
.queue-table th, .queue-table td { padding: 10px 12px; vertical-align: middle; text-align: left; overflow-wrap: anywhere; }
.queue-table th:nth-child(1) { width: 25%; }
.queue-table th:nth-child(2) { width: 13%; }
.queue-table th:nth-child(3) { width: 19%; }
.queue-table th:nth-child(5) { width: 21%; }
.queue-table tr:last-child td { border-bottom: 0; }
.queue-table .cell-subtitle, .task-id { font-size: 12px; color: var(--muted); margin-top: 2px; }
.queue-table .task-name-link { max-width: 100%; display: block; text-align: left; white-space: normal; overflow-wrap: anywhere; }
.queue-table tr:not(.expanded) .task-name-link, .queue-table tr:not(.expanded) .queue-reason > span {
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.queue-table tr:not(.expanded) .queue-reason > span { -webkit-line-clamp: 3; }
.queue-table .expanded { background: var(--row-hover); }
.expanded .task-id { white-space: normal; }
.queue-state .tag { white-space: normal; }
.queue-time, .queue-reason { font-size: 13px; color: var(--muted-strong); }
.queue-time b { display: none; }
.queue-actions .filter-actions, .queue-related { gap: 6px; }
.queue-actions .btn, .queue-pagination .btn { font-size: 13px; padding: 5px 9px; min-height: 32px; }
.queue-investigate::after { transform: translateY(-2px) rotate(45deg); }
.queue-investigate[aria-expanded='true']::after { transform: translateY(1px) rotate(225deg); }
.queue-related { margin-top: 8px; }
.queue-pagination nav { flex: none; }
.review-form { width: 100%; min-width: 0; overflow-wrap: anywhere; }
.review-form :deep(.input) { min-width: 0; width: 100%; }

@container queue (max-width: 990px) {
  .queue-summary { grid-template-columns: repeat(3,minmax(0,1fr)); }
  .mini-stat { padding: 10px 12px; gap: 3px; }
  .mini-stat strong { font-size: 18px; }
  .queue-table, .queue-table tbody { display: block; }
  .queue-table thead {
    position: absolute; height: 1px; width: 1px; clip-path: inset(50%); overflow: hidden; white-space: nowrap;
  }
  .queue-table tbody tr {
    display: grid; grid-template-columns: minmax(0,1fr) minmax(105px, .5fr) minmax(150px,.8fr);
    grid-template-areas: 'name state time' 'reason reason action'; gap: 8px 12px;
    align-items: center; padding: 12px; border-bottom: 1px solid var(--line);
  }
  .queue-scroll { scroll-padding-top: 0; }
  .queue-table td { min-width: 0; padding: 0; border: 0; }
  .queue-task { grid-area: name; }
  .queue-state { grid-area: state; }
  .queue-time { grid-area: time; }
  .queue-time b { display: inline; margin-right: 6px; font-weight: 400; color: var(--muted); }
  .queue-reason { grid-area: reason; }
  .queue-actions { grid-area: action; }
  .queue-actions .filter-actions, .queue-related { justify-content: flex-end; }
}
@container queue (max-width: 710px) {
  .panel-body { padding: 12px; gap: 12px; }
  .queue-filters { grid-template-columns: minmax(0,1fr) minmax(0,1fr); }
  .queue-filters > .filter-actions { grid-column: 1 / -1; }
  .queue-filters .btn { flex-grow: 1; font-size: 13px; padding: 6px; min-height: 36px; }
  .queue-health { font-size: 12px; }
  .queue-table tbody tr {
    grid-template-columns: minmax(0,1fr) auto; align-items: start;
    grid-template-areas: 'name state' 'time time' 'reason reason' 'action action';
  }
  .queue-table .queue-state { max-width: 104px; text-align: right; }
  .queue-time { display: flex; gap: 2px 16px; flex-wrap: wrap; font-size: 12px; }
  .queue-time .cell-subtitle { margin: 0; }
  .queue-actions .filter-actions, .queue-related { justify-content: flex-start; }
  .queue-actions .btn, .queue-pagination .btn { min-height: 36px; }
  .queue-pagination nav { width: 100%; justify-content: space-between; }
}
@container queue (max-width: 520px) {
  .queue-summary { grid-template-columns: repeat(2,minmax(0,1fr)); gap: 6px; }
  .mini-stat { padding: 8px 10px; gap: 1px; }
  .execution-queue .hint { font-size: 12px; }
}
</style>
