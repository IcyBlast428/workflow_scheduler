<template>
  <ModalShell :embedded="embedded" :open="open" :label="title" panel-class="execution-modal" drawer @close="$emit('close')">
      <header class="modal-head execution-head"><h3>{{ title }}</h3>
        <button class="btn icon-only" title="关闭" aria-label="关闭" @click="$emit('close')">×</button></header>
      <div class="modal-body execution-body">
        <LoadingStatus compact :active="initialLoading" label="正在读取执行详情与日志…" />
        <div v-if="error" class="inline-alert danger">{{ error }} <button class="btn" @click="refresh(true)">重试</button></div>
        <section v-if="record.status" class="workbench-summary" aria-label="执行摘要">
          <div><small>执行结果</small><strong><span class="tag" :class="statusClass(record.status)">{{ statusLabel(record.status) }}</span></strong></div>
          <div><small>{{ record.status === 'running' && record.heartbeat ? '执行耗时 · 截至心跳' : '执行耗时' }}</small><strong>{{ elapsed }}</strong></div>
          <div><small>开始时间 · 北京时间</small><strong>{{ displayDateTime(record.start_time, record.status === 'queued' ? '尚未开始' : '未记录') }}</strong></div>
          <div><small>触发来源</small><strong>{{ record.source || record.replay_of ? executionSource(record) : '未记录' }}</strong></div>
        </section>
        <div v-if="selected" class="trace-summary">
          <strong>{{ evidence?.log_clue || reason || statusLabel(record.status) }}</strong>
          <button class="btn origin" title="返回最后一处任务堆栈" @click="selectFrame(origin)">
            {{ origin.file }}:{{ origin.line }} ◎
          </button>
        </div>
        <section v-if="evidence" :class="selected ? 'compact-facts' : 'inline-alert warning'" class="failure-evidence" aria-label="故障证据">
          <div class="failure-heading">
            <button v-if="selected" class="facts-switch" :aria-expanded="factsOpen" @click="factsOpen = !factsOpen">
              {{ factsOpen ? '▾' : '▸' }} 故障证据
            </button>
            <h4 v-else>故障证据</h4>
            <span class="tag warning">{{ evidence.category }}</span>
            <button v-if="evidence.log_available && (evidence.log_offset != null || contentView !== 'logs' || historical)"
              type="button" class="btn" @click="openEvidenceLog">{{ evidence.log_offset == null ? '查看日志' : '定位日志' }}</button>
          </div>
          <dl v-if="!selected || factsOpen" class="failure-facts">
            <div v-if="evidence.reason"><dt>执行说明</dt><dd>{{ evidence.reason }}</dd></div>
            <div v-if="evidence.log_clue"><dt>日志线索</dt><dd>{{ evidence.log_clue }}</dd></div>
            <div><dt>先查什么</dt><dd>{{ evidence.next_check }}</dd></div>
            <div v-if="evidence.previous_success"><dt>同版本成功参考</dt><dd><a class="failure-reference" :href="routeHash('taskLogs', {run:evidence.previous_success.run_id})">{{ displayDateTime(evidence.previous_success.end_time) }}</a></dd></div>
            <div v-if="evidence.changes"><dt>执行间变化</dt><dd>较 <a class="failure-reference" :href="routeHash('taskLogs', {run:evidence.changes.run_id})">{{ displayDateTime(evidence.changes.end_time) }} 的成功执行</a>
              <span v-for="change in evidence.changes.items" :key="change.label"> · {{ change.label }} {{ change.before }} → {{ change.after }}</span>
              <small v-if="!evidence.changes.config_known" class="cell-subtitle">缺少历史调度配置版本记录。</small></dd></div>
          </dl>
        </section>
        <div v-else-if="reason" class="inline-alert warning execution-reason"><strong>执行说明</strong><p>{{ reason.length > 320 ? reason.slice(0,320) + '…' : reason }}</p></div>
        <section v-if="faultStats && contentView === 'logs'" class="fault-stats" aria-label="同类故障统计">
          <strong>{{ faultStats.occurrences > 1 ? '重复故障' : '故障指纹' }}</strong>
          <code :title="'故障指纹 ' + faultStats.fingerprint">{{ faultStats.fingerprint }}</code>
          <span>累计发生 <b>{{ faultStats.occurrences }}</b> 次</span>
          <span title="含手动重新分析，缓存复用不增加次数">AI 实际分析 <b>{{ faultStats.analyses }}</b> 次</span>
          <span>首次 {{ displayDateTime(faultStats.first_at) }}</span>
          <span v-if="faultStats.occurrences > 1">最近 {{ displayDateTime(faultStats.last_at) }}</span>
          <small>近 {{ faultStats.days }} 天已识别记录</small>
        </section>
        <div v-if="record.status" class="filter-actions execution-content-tabs" aria-label="执行内容切换">
          <button class="btn" :class="contentView === 'logs' ? 'primary' : ''" :aria-pressed="contentView === 'logs'" @click="contentView='logs'">执行日志</button>
          <button class="btn" :class="contentView === 'outputs' ? 'primary' : ''" :aria-pressed="contentView === 'outputs'" @click="outputsVisited=true;contentView='outputs'">输出文件</button>
          <button v-if="canCompare" class="btn" :class="{ primary: contentView === 'compare' }" :aria-pressed="contentView === 'compare'"
            @click="comparisonVisited = true; contentView = 'compare'">历史对比</button>
        </div>
        <details v-if="record.status" class="disclosure">
          <summary>执行与版本信息</summary>
          <div class="disclosure-body">
            <div class="execution-meta">
              <span v-if="runId">执行 ID：{{ runId }}</span>
              <span v-if="record.pid">任务 ID：{{ record.pid }}</span>
              <span v-if="record.group_name">组名：{{ record.group_name }}</span>
              <span v-if="record.folder_name">任务目录：{{ record.folder_name }}</span>
              <span>来源：{{ executionSource(record) }}<template v-if="record.actor"> · {{ record.actor }}</template></span>
              <span v-if="record.replay_of">原执行：{{ record.replay_of }}</span>
              <span>开始：{{ displayDateTime(record.start_time, '尚未开始') }}</span>
              <span>结束：{{ displayDateTime(record.end_time, '尚未结束') }}</span>
              <span v-if="record.heartbeat && ['queued', 'running'].includes(record.status)">最近心跳：{{ displayDateTime(record.heartbeat) }}</span>
              <span v-if="record.scheduled_time">计划：{{ displayDateTime(record.scheduled_time) }}</span>
              <span v-else-if="record.created_at">请求时间：{{ displayDateTime(record.created_at) }}</span>
              <span v-if="record.start_delay_seconds != null">启动延迟：{{ record.start_delay_seconds.toFixed(2) }} 秒</span>
              <span v-if="record.business_date">业务日期：{{ record.business_date }} · 重试次数：{{ record.retry_attempt || 0 }}</span>
            </div>
            <p v-if="reason.length > 320" class="execution-reason">{{ reason }}</p>
            <div v-if="record.code_version" class="execution-version">
              <h4>执行时的代码与环境</h4>
              <p v-if="record.code_version.release || record.code_version.python">{{ [record.code_version.release, record.code_version.python].filter(Boolean).join(' · ') }}</p>
              <p v-if="record.code_version.task_release" class="mono">任务版本 {{ record.code_version.task_release }}<template v-if="record.code_version.package_sha256"> · 包 SHA256 {{ record.code_version.package_sha256 }}</template></p>
              <p v-if="record.code_version.entry" class="mono">入口 {{ record.code_version.entry }}<template v-if="record.code_version.entry_sha256"> · SHA256 {{ record.code_version.entry_sha256 }}</template></p>
              <p v-if="record.code_version.dependency_sha256" class="mono">依赖摘要 {{ record.code_version.dependency_sha256 }}</p>
              <p v-if="record.code_version.shared_sdk_sha256" class="mono">公共 SDK {{ record.code_version.shared_sdk_package || '冻结快照' }} · {{ record.code_version.shared_sdk_sha256 }}</p>
            </div>
          </div>
        </details>
        <p v-if="record.log_truncated" class="hint">保留日志已达到容量上限，后续输出已丢弃。</p>
        <nav v-if="selected && contentView === 'logs'" class="trace-path" aria-label="调用路径">
          <span>调用路径</span>
          <template v-for="(frame, i) in frames" :key="frame.start">
            <span v-if="i" aria-hidden="true">›</span>
            <button type="button" :aria-pressed="frame.start === selected.start" @click="selectFrame(frame)">
              {{ frame.file }}:{{ frame.line }}
            </button>
          </template>
          <button class="btn wire-toggle" :aria-pressed="wire" @click="wire = !wire">{{ wire ? '隐藏连线' : '显示连线' }}</button>
        </nav>
        <div v-show="contentView === 'logs'" class="execution-comparison"
          :class="{'has-diagnosis':showDiagnosis, 'has-trace':selected, 'at-origin':selected && selected === origin}">
          <ExecutionLogViewer
            :key="runId || historyRecord?.logid" ref="viewer" :active="contentView === 'logs'"
            :record="record" :content="content" :page-start="pageStart" :offset="offset" :log-size="logSize"
            :unavailable="logUnavailable" :historical="historical" :archived="archived"
            :busy="initialLoading || inFlight" :complete="complete" :paused="paused"
            :highlights="showDiagnosis ? analysis?.logHighlights : undefined" :evidence="evidence"
            :frames="frames" :selected="selected" @select-frame="selectFrame"
            @page="showPage" @toggle-pause="paused = !paused"
          />
          <ExecutionSource v-if="selected" ref="source" :frame="selected" :wire="wire" :active="contentView === 'logs'"
            :release="record.code_version.task_release" :log="viewer?.output" />
          <div v-if="diagnosable" v-show="showDiagnosis" class="execution-diagnosis">
            <AiAnalysis :key="runId" ref="analysis" kind="failure" title="AI 分析失败原因" :context="{run_id:runId}"
              :active="contentView === 'logs'" automatic />
          </div>
        </div>
        <p v-if="selected && contentView === 'logs' && !showDiagnosis && analysis?.serviceStatus" class="hint trace-notice">
          {{ analysis.serviceStatus === 'disabled' ? 'AI 未启用' : 'AI 暂不可用' }} · 日志与源码由执行堆栈定位
        </p>
        <RunComparison v-if="comparisonVisited && canCompare" v-show="contentView === 'compare'"
          :key="runId" :run-id="runId" :record="record" :runs="runs" :preferred-id="evidence?.previous_success?.run_id" />
        <TaskArtifacts v-if="outputsVisited" v-show="contentView === 'outputs'" :key="runId" :run-id="runId" :status="record.status" />
      </div>
  </ModalShell>
</template>
<script setup>
import ExecutionSource from './ExecutionSource.vue';
import ExecutionLogViewer from './ExecutionLogViewer.vue';
import RunComparison from './RunComparison.vue';
import ModalShell from './ModalShell.vue';
import AiAnalysis from './AiAnalysis.vue';
import TaskArtifacts from './TaskArtifacts.vue';
import { ref, computed, watch, onUnmounted, nextTick } from 'vue';
import { displayDateTime, timestamp } from '../timebase';
import { routeHash } from '../routeLocation';
import {useRefreshLoop} from '../composables/useRefreshLoop.js';
import { api } from '../api';
import LoadingStatus from './LoadingStatus.vue';
import { canCompareExecution, statusLabel, statusClass, executionSource } from '../executionLabels';
const props = defineProps({ embedded: Boolean, runId: { type: String, default: '' }, historyRecord: Object, runs: Array });
const emit = defineEmits(['close', 'run-loaded', 'history-loaded', 'history-error']);
const record = ref({}), content = ref(''), error = ref(''), viewer = ref(null);
const comparisonVisited = ref(false), paused = ref(false);
const evidence = ref(null);
const analysis = ref(null);
const faultStats = computed(() => analysis.value?.$props.context.run_id === props.runId ? analysis.value?.faultStats : null);
const archived = ref(false);
const frames = ref([]), selected = ref(null), source = ref(null);
const factsOpen = ref(false), wire = ref(true);
const origin = computed(() => frames.value.at(-1));
function selectFrame(frame) {
  contentView.value = 'logs';
  if (selected.value === frame) source.value?.locate();
  else selected.value = frame;
}
const canCompare = computed(() => !archived.value && canCompareExecution(record.value, props.runId));
const open = computed(() => Boolean(props.runId || props.historyRecord));
const title = computed(() => {
  if (archived.value) return `任务日志：${props.historyRecord?.id || ''}`;
  return `本次执行：${record.value.task_name || record.value.pid || props.historyRecord?.name || props.historyRecord?.id || '加载中'}`;
});
const diagnosable = computed(() => ['failed','timed_out','interrupted'].includes(record.value.status));
const showDiagnosis = computed(() => diagnosable.value && analysis.value?.serviceStatus === 'ready' &&
  analysis.value.$props.context.run_id === props.runId);
const reason = computed(() => String(record.value.reason || '').trim());
const elapsed = computed(() => {
  const { status, start_time, end_time, heartbeat } = record.value;
  if (status === 'queued') return '排队中';
  if (['missed', 'skipped'].includes(status)) return '未启动';
  const seconds = (timestamp(status === 'running' ? heartbeat : end_time) - timestamp(start_time)) / 1000;
  if (Number.isFinite(seconds) && seconds >= 0) return `${seconds.toFixed(1)} 秒`;
  return status === 'running' ? '进行中' : '—';
});
const initialLoading = ref(false), contentView = ref('logs'), outputsVisited = ref(false);
const pageStart = ref(0), logSize = ref(0), logUnavailable = ref(false);
const historical = ref(false), offset = ref('tail'), inFlight = ref(false);
let generation = 0;
const complete = ref(false);
const encoder = new TextEncoder();
const decoder = new TextDecoder('utf-8', { ignoreBOM: true });
// Resolve only completed log pages. Fetch independently so source lookup never gates log display.
watch([() => props.runId, () => record.value.status, pageStart, offset], async ([id, , start, end], _, cleanup) => {
  selected.value = null;
  frames.value = [];
  factsOpen.value = false;
  if (!id || !diagnosable.value || !record.value.code_version?.task_release || !content.value.includes('File "')) return;
  let stale = false;
  cleanup(() => { stale = true; });
  try {
    const result = await api.executionFrames(id, historical.value ? start : 'tail');
    if (stale || !Array.isArray(result) || !result.length) return;
    const bytes = encoder.encode(content.value);
    if (bytes.length !== end - start || content.value.includes('\ufffd')) return;
    frames.value = result.filter(f => f.start >= start && f.end <= end && f.start < f.end &&
      decoder.decode(bytes.subarray(f.start - start, f.end - start)).includes('", line ' + f.line));
    selected.value = origin.value || null;
  } catch {
    // A removed release, revoked permission or unavailable endpoint leaves the raw log intact.
  }
});
function applyResult(result, seq) {
  if (seq !== generation) return;
  record.value = result.record;
  evidence.value = result.failure_evidence || null;
  if (!content.value) pageStart.value = result.start_offset;
  logSize.value = result.log_size;
  logUnavailable.value = result.log_unavailable;
  offset.value = result.next_offset;
  if (result.content) {
    content.value += result.content;
    const encoded = encoder.encode(content.value);
    const capacity = 256 * 1024;
    if (encoded.length > capacity) {
      let start = encoded.length - capacity;
      while ((encoded[start] & 0xc0) === 0x80) start++;
      content.value = decoder.decode(encoded.subarray(start));
      pageStart.value = offset.value - (encoded.length - start);
    }
  }
  error.value = '';
  complete.value = !['queued', 'running'].includes(record.value.status) && !result.has_more;
}
async function refresh(manual=false) {
  if (!open.value || inFlight.value || ((historical.value || paused.value) && manual !== true) || document.visibilityState === 'hidden') return;
  inFlight.value = true;
  const seq = generation;
  const history = props.historyRecord;
  const opening = !record.value.status;
  try {
    if (!archived.value) {
      try {
        const result = await api.execution(props.runId, offset.value);
        if (paused.value && !manual) return;
        applyResult(result, seq);
        if (seq === generation && history && opening) emit('run-loaded', props.runId);
        return;
      } catch (err) {
        if (seq !== generation) return;
        if (!history || !opening || !['HTTP_400', 'HTTP_404'].includes(err.code)) throw err;
        archived.value = true;
      }
    }
    const value = await api.taskLogDetail({ id: history.logid, end_time: history.datetime, pid: history.id });
    if (seq !== generation) return;
    content.value = typeof value === 'string' ? value : (JSON.stringify(value, null, 2) || '');
    error.value = '';
    complete.value = true;
    emit('history-loaded');
  } catch (err) {
    if (seq === generation) {
      error.value = err.message;
      if (history && opening) emit('history-error', err);
    }
    return false;
  }
  finally {
    if (seq === generation) {
      inFlight.value = false;
      initialLoading.value = false;
    }
  }
}
function showPage(position) {
  generation++;
  inFlight.value = false;
  complete.value = false;
  paused.value = false;
  historical.value = position !== 'tail';
  offset.value = position;
  content.value = '';
  initialLoading.value = true;
  return refresh(true);
}
async function openEvidenceLog() {
  const id = props.runId;
  contentView.value = 'logs';
  if (selected.value && !historical.value) {
    selectFrame(origin.value);
    viewer.value?.focusEvidence();
    return;
  }
  const position = evidence.value?.log_offset;
  if (Number.isInteger(position)) await showPage(position);
  else if (historical.value) await showPage('tail');
  await nextTick();
  if (props.runId === id) viewer.value?.focusEvidence();
}
watch([() => props.runId, () => props.historyRecord], () => {
  contentView.value = 'logs';
  outputsVisited.value = false;
  comparisonVisited.value = false;
  paused.value = false;
  generation++;
  inFlight.value = false;
  complete.value = false;
  offset.value = 'tail';
  historical.value = false;
  pageStart.value = 0;
  logSize.value = 0;
  logUnavailable.value = false;
  content.value = '';
  record.value = {};
  error.value = '';
  evidence.value = null;
  archived.value = !props.runId;
  initialLoading.value = open.value;
  if (open.value) refresh();
}, { immediate: true });
useRefreshLoop({
  load: refresh,
  enabled: () => open.value && !paused.value && !historical.value && !complete.value && (!props.historyRecord || !error.value),
  interval: 1500,
  immediate: false,
});
onUnmounted(() => { generation++; });
</script>

<style scoped>
.failure-evidence { gap: 10px; }
.fault-stats {display:flex;align-items:center;flex-wrap:wrap;gap:6px 16px;margin:6px 0 10px;padding:10px 14px;
  color:var(--muted-strong);background:var(--panel-soft);border-radius:var(--radius);font-size:12px;font-variant-numeric:tabular-nums}
.fault-stats strong {color:var(--brand-strong);font-size:13px}
.fault-stats b {color:var(--text);font-size:15px}
.fault-stats code {font:12px var(--mono);margin-left:-8px}
.fault-stats small {color:var(--muted);margin-left:auto;font-size:12px}
.trace-summary, .trace-path { display:flex; align-items:center; gap:8px; flex-wrap:wrap; min-width:0; }
.trace-summary { margin:4px 0 6px; }
.trace-summary strong { font-size:16px; color:var(--danger); overflow-wrap:anywhere; }
.trace-summary .origin { color:var(--brand-strong); font-family:var(--mono); margin-left:auto; overflow-wrap:anywhere; white-space:normal; }
.compact-facts { font-size:13px; }
.compact-facts .failure-facts { padding:10px; background:var(--panel-soft); border-radius:var(--radius); }
.facts-switch, .trace-path button:not(.btn) { border:none; padding:4px 6px; border-radius:5px; background:transparent; color:var(--muted-strong); }
.trace-path { margin:0 0 12px; font-size:13px; color:var(--muted); }
.trace-path button:not(.btn) { font-family:var(--mono); overflow-wrap:anywhere; }
.trace-path button:not(.btn):hover, .trace-path button[aria-pressed="true"]:not(.btn) { background:var(--brand-soft); color:var(--brand-strong); }
.trace-path .wire-toggle { margin-left:auto; font-size:12px; min-height:30px; padding:4px 10px; }
.trace-notice { margin:10px 0 0; }
.execution-body .execution-comparison.has-trace { position:relative; --trace-color:var(--brand-strong); --trace-tint:var(--brand-soft);
  grid-template-columns:minmax(0,1.05fr) minmax(0,1fr); column-gap:6%;
  grid-template-rows:clamp(370px, 43vh, 600px) auto; min-height:fit-content; flex:0 0 auto; }
.execution-comparison.has-trace.at-origin { --trace-color:var(--danger); --trace-tint:var(--danger-soft); }
.execution-body .execution-comparison.has-trace .execution-diagnosis { grid-column:1/-1; overflow:visible; }
.execution-body .execution-comparison.has-trace :deep(.execution-output) { flex:1; max-height:none; min-height:170px; }
@container (max-width:759px) {
  .execution-body .execution-comparison.has-trace { grid-template-columns:minmax(0,1fr); grid-template-rows:auto auto auto; padding-right:12px; --trace-log-height:380px; }
  .execution-body .execution-comparison.has-trace :deep(.execution-output) { max-height:var(--trace-log-height, none); flex:auto; }
  .trace-summary strong { font-size:14px; }
}
.failure-heading { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.failure-heading h4 { margin: 0; }
.failure-heading .btn { margin-left: auto; }
.failure-facts { display: grid; gap: 6px; margin: 0; }
.failure-facts div { display: grid; grid-template-columns: 8em minmax(0, 1fr); gap: 8px; }
.failure-facts dt { color: var(--muted); }
.failure-facts dd { margin: 0; overflow-wrap: anywhere; white-space: pre-wrap; }
.failure-reference { color: var(--brand-strong); }
.execution-version { display: grid; gap: 6px; overflow-wrap: anywhere; }
.execution-version h4, .execution-version p { margin: 0; }
.execution-head { flex-direction: row; align-items: center; }
.execution-head h3 { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.execution-head .icon-only { flex: none; }
.execution-body > .workbench-summary {
  grid-template-columns: 1fr 1fr 1.4fr 1fr; gap: 0; padding: 14px 4px; border: 0;
  margin-bottom: 12px; font-variant-numeric: tabular-nums;
}
.workbench-summary > div { padding: 0 16px; gap: 6px; align-content: start; }
.workbench-summary > div + div { border-left: 1px solid var(--line); }
.execution-body > .execution-content-tabs {
  gap: 16px; margin: 0 0 8px; border-bottom: 1px solid var(--line); padding-top: 4px;
}
.execution-content-tabs .btn {
  border: 0; border-bottom: 2px solid transparent; border-radius: 0; padding: 6px 2px 9px;
  background: transparent; color: var(--muted-strong); font-weight: 600; min-height: 36px; transition: none;
}
.execution-content-tabs .btn.primary { border-bottom-color: var(--brand); color: var(--brand-strong); }
.execution-content-tabs .btn:hover:not(:disabled) { color: var(--brand-strong); background: transparent; box-shadow: none; }
.execution-content-tabs .btn.primary:hover:not(:disabled) { background: transparent; }
.execution-body > .disclosure { margin-bottom: 10px; border-color: transparent; background: transparent; }
.execution-body > .disclosure[open] { border-color: var(--line); }
.execution-body > .disclosure summary { padding: 6px 0; color: var(--muted-strong); }
.execution-body > .disclosure[open] summary { padding-inline: 12px; }
.execution-body > .disclosure summary:focus-visible { outline-offset: -2px; }
.execution-body > .failure-evidence, .execution-body > .execution-reason { margin-bottom: 8px; }
@container (max-width: 660px) {
  .execution-body > .workbench-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); row-gap: 12px; }
  .workbench-summary > div { padding: 0 10px; }
  .workbench-summary > div:nth-child(3) { border: 0; }
  .workbench-summary strong { font-size: 13px; }
  .execution-body > .execution-content-tabs { gap: 8px; }
  .execution-content-tabs .btn { font-size: 13px; }
}
@media (max-width: 600px) {
  .execution-body { padding: 12px; }
}
@media (max-width: 520px) {
  .failure-facts div { grid-template-columns: 1fr; gap: 1px; }
}
</style>
