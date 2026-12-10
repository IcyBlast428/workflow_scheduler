<template>
  <ModalShell :embedded="embedded" :open="open" :label="title" panel-class="execution-modal" drawer @close="$emit('close')">
      <header class="modal-head execution-head"><h3>{{ title }}</h3>
        <button class="btn icon-only" title="关闭" @click="$emit('close')">×</button></header>
      <div class="modal-body execution-body">
        <LoadingStatus compact :active="initialLoading" label="正在读取执行详情与日志…" />
        <div v-if="error" class="inline-alert danger">{{ error }} <button class="btn" @click="refresh(true)">重试</button></div>
        <section v-if="record.status" class="workbench-summary" aria-label="执行摘要">
          <div><small>执行结果</small><strong><span class="tag" :class="statusClass(record.status)">{{ statusLabel(record.status) }}</span></strong></div>
          <div><small>执行耗时</small><strong>{{ elapsed }}</strong></div>
        </section>
        <section v-if="evidence" class="failure-evidence inline-alert warning" aria-label="故障证据">
          <div class="failure-heading">
            <h4>故障证据</h4>
            <span class="tag warning">{{ evidence.category }}</span>
            <button v-if="evidence.log_available && (evidence.log_offset != null || contentView !== 'logs' || historical)"
              type="button" class="btn" @click="openEvidenceLog">{{ evidence.log_offset == null ? '查看日志' : '定位日志' }}</button>
          </div>
          <dl class="failure-facts">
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
        <div v-if="record.status" class="filter-actions execution-content-tabs" aria-label="执行内容切换">
          <button class="btn" :class="contentView === 'logs' ? 'primary' : ''" :aria-pressed="contentView === 'logs'" @click="contentView='logs'">执行日志</button>
          <button class="btn" :class="contentView === 'outputs' ? 'primary' : ''" :aria-pressed="contentView === 'outputs'" @click="outputsVisited=true;contentView='outputs'">输出文件</button>
        </div>
        <details v-if="record.status" class="disclosure">
          <summary>执行与版本信息</summary>
          <div class="disclosure-body">
            <div class="execution-meta">
              <span v-if="runId">执行 ID：{{ runId }}</span>
              <span v-if="record.pid">任务 ID：{{ record.pid }}</span>
              <span v-if="record.group_name">组名：{{ record.group_name }}</span>
              <span v-if="record.folder_name">任务目录：{{ record.folder_name }}</span>
              <span v-if="record.execution_node">执行节点：{{ record.execution_node }}</span>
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
        <div v-show="contentView === 'logs'" class="execution-comparison" :class="{'has-diagnosis':showDiagnosis}">
          <div class="execution-log-panel">
            <p v-if="logUnavailable" class="hint">{{ record.log_cleaned_at ? '日志文件已清理，执行记录和历史摘要仍然保留。' : '日志尚未生成或已超过保留期限。' }}</p>
            <div v-if="!logUnavailable && (pageStart || historical)" class="filter-actions" aria-label="日志分段导航">
              <button class="btn" :disabled="initialLoading || inFlight || !pageStart" @click="showPage(0)">日志开头</button>
              <button class="btn" :disabled="initialLoading || inFlight || !pageStart" @click="showPage(Math.max(0,pageStart-65536))">较早一段</button>
              <button class="btn" :disabled="initialLoading || inFlight || !historical || offset>=logSize" @click="showPage(offset)">较后一段</button>
              <button class="btn" :disabled="initialLoading || inFlight" @click="showPage('tail')">最新日志</button>
            </div>
            <pre ref="logElement" class="log-pre execution-output" tabindex="0" aria-label="执行日志"><span v-for="part in displayedLog" :key="part.start"
              :class="{'log-highlight':part.highlight}">{{ part.text }}</span></pre>
          </div>
          <div v-if="diagnosable" v-show="showDiagnosis" class="execution-diagnosis">
            <AiAnalysis :key="runId" ref="analysis" kind="failure" title="AI 分析失败原因" :context="{run_id:runId}"
              :active="contentView === 'logs'" automatic />
          </div>
        </div>
        <TaskArtifacts v-if="outputsVisited" v-show="contentView === 'outputs'" :key="runId" :run-id="runId" :status="record.status" />
      </div>
  </ModalShell>
</template>
<script setup>
import ModalShell from './ModalShell.vue';
import AiAnalysis from './AiAnalysis.vue';
import TaskArtifacts from './TaskArtifacts.vue';
import { ref, computed, watch, onUnmounted, nextTick } from 'vue';
import { displayDateTime, timestamp } from '../timebase';
import { routeHash } from '../routeLocation';
import {useRefreshLoop} from '../composables/useRefreshLoop.js';
import { api } from '../api';
import LoadingStatus from './LoadingStatus.vue';
import { statusLabel, statusClass, emptyExecutionLog, executionSource } from '../executionLabels';
const props = defineProps({ embedded: Boolean, runId: { type: String, default: '' }, historyRecord: Object });
const emit = defineEmits(['close', 'run-loaded', 'history-loaded', 'history-error']);
const record = ref({}), content = ref(''), error = ref(''), logElement = ref(null);
const evidence = ref(null);
const analysis = ref(null);
const archived = ref(false);
const open = computed(() => Boolean(props.runId || props.historyRecord));
const title = computed(() => {
  if (archived.value) return `任务日志：${props.historyRecord?.id || ''}`;
  return `本次执行：${record.value.task_name || record.value.pid || props.historyRecord?.name || props.historyRecord?.id || '加载中'}`;
});
const diagnosable = computed(() => ['failed','timed_out','interrupted'].includes(record.value.status));
const showDiagnosis = computed(() => diagnosable.value && analysis.value?.serviceStatus === 'ready' &&
  analysis.value.$props.context.run_id === props.runId);
const reason = computed(() => String(record.value.reason || '').trim());
const elapsed=computed(()=>{const seconds=(timestamp(record.value.end_time)-timestamp(record.value.start_time))/1000;return Number.isFinite(seconds)&&seconds>=0?`${seconds.toFixed(1)} 秒`:'—';});
const initialLoading = ref(false), contentView=ref('logs'),outputsVisited=ref(false);
const pageStart=ref(0), logSize=ref(0), logUnavailable=ref(false), historical=ref(false), offset=ref('tail'), inFlight=ref(false);
let generation = 0;
const complete=ref(false);
const encoder = new TextEncoder();
const decoder = new TextDecoder('utf-8', { ignoreBOM: true });
const displayedLog = computed(() => {
  const status = archived.value && complete.value ? 'success' : record.value.status;
  const plain = [{ start: 0, text: content.value || emptyExecutionLog(status) }];
  const highlights = showDiagnosis.value && analysis.value.logHighlights;
  if (!Array.isArray(highlights) || !highlights.length || !content.value) return plain;
  const bytes = encoder.encode(content.value);
  // Re-encoding a replacement character can change offsets, so keep that page plain.
  if (bytes.length !== offset.value - pageStart.value || content.value.includes('\ufffd')) return plain;

  const parts = [];
  const append = (start, end, highlight = false) => {
    if (start < end) parts.push({ start, text: decoder.decode(bytes.subarray(start, end)), highlight });
  };
  let cursor = 0;
  const ranges = highlights.filter(span => Number.isSafeInteger(span?.start) && Number.isSafeInteger(span?.end));
  for (const span of ranges.sort((a, b) => a.start - b.start)) {
    const start = span.start - pageStart.value;
    const end = span.end - pageStart.value;
    if (start < cursor || end <= start || end > bytes.length) continue;
    if (start > 0 && bytes[start - 1] !== 10) continue;
    const newline = bytes.indexOf(10, start);
    const lineEnd = newline === -1 ? bytes.length : newline;
    const textEnd = newline !== -1 && bytes[lineEnd - 1] === 13 ? lineEnd - 1 : lineEnd;
    if (end !== textEnd || (newline === -1 && offset.value < logSize.value)) continue;
    append(cursor, start);
    append(start, end, true);
    cursor = end;
  }
  if (!parts.length) return plain;
  append(cursor, bytes.length);
  return parts;
});
async function applyResult(result, seq) {
  if (seq !== generation) return;
  const output = logElement.value;
  const atTail = !content.value || (output && output.scrollHeight - output.clientHeight - output.scrollTop <= 2);
  record.value = result.record;
  evidence.value = result.failure_evidence || null;
  if (!content.value) pageStart.value=result.start_offset;
  logSize.value=result.log_size; logUnavailable.value=result.log_unavailable;
  content.value += result.content;
  offset.value = result.next_offset;
  const encoded=encoder.encode(content.value);
  if (encoded.length > 256 * 1024) { let start=encoded.length-256*1024;while((encoded[start]&0xc0)===0x80)start++;content.value=decoder.decode(encoded.subarray(start));pageStart.value=offset.value-(encoded.length-start); }
  error.value = '';
  complete.value=!['queued','running'].includes(record.value.status) && !result.has_more;
  await nextTick();
  if (seq === generation && logElement.value) {
    if (historical.value) logElement.value.scrollTop = 0;
    else if (atTail) logElement.value.scrollTop = logElement.value.scrollHeight;
  }
}
async function refresh(manual=false) {
  if (!open.value || inFlight.value || historical.value && manual!==true || document.visibilityState === 'hidden') return;
  inFlight.value = true;
  const seq = generation;
  const history = props.historyRecord;
  const opening = !record.value.status;
  try {
    if (!archived.value) {
      try {
        await applyResult(await api.execution(props.runId, offset.value), seq);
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
  finally { if (seq === generation) {inFlight.value = false;initialLoading.value = false;} }
}
function showPage(position) {
  generation++;
  inFlight.value = false;
  complete.value = false;
  historical.value = position !== 'tail';
  offset.value = position;
  content.value = '';
  initialLoading.value = true;
  return refresh(true);
}
async function openEvidenceLog() {
  const id = props.runId;
  contentView.value = 'logs';
  const position = evidence.value?.log_offset;
  if (Number.isInteger(position)) await showPage(position);
  else if (historical.value) await showPage('tail');
  await nextTick();
  if (props.runId === id) logElement.value?.focus();
}
watch([() => props.runId, () => props.historyRecord], () => {
  contentView.value='logs';outputsVisited.value=false;
  generation++; inFlight.value=false;complete.value=false; offset.value = 'tail'; historical.value=false; pageStart.value=0;logSize.value=0;logUnavailable.value=false; content.value = ''; record.value = {}; error.value = '';
  evidence.value = null;
  archived.value = !props.runId;
  initialLoading.value = open.value;
  if (open.value) refresh();
}, { immediate: true });
useRefreshLoop({load:refresh,enabled:()=>open.value && !historical.value && !complete.value && (!props.historyRecord || !error.value),interval:1500,immediate:false});
onUnmounted(() => { generation++; });
</script>

<style scoped>
.failure-evidence { gap: 10px; }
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
.log-highlight { color: var(--danger); }
@media (max-width: 520px) {
  .failure-facts div { grid-template-columns: 1fr; gap: 1px; }
}
</style>
