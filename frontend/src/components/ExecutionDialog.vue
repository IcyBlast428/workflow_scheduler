<template>
  <ModalShell :embedded="embedded" :open="Boolean(runId)" :label="`本次执行：${record.task_name || record.pid || '加载中'}`" panel-class="execution-modal" backdrop-class="" @close="$emit('close')">
      <header class="modal-head"><div><h3>本次执行：{{ record.task_name || record.pid || '加载中' }}</h3><p class="hint mono">{{ runId }}</p></div>
        <button class="btn icon-only" title="关闭" @click="$emit('close')">×</button></header>
      <div class="modal-body execution-body">
        <LoadingStatus compact :active="initialLoading" label="正在读取执行详情与日志…" />
        <div v-if="error" class="inline-alert danger">{{ error }} <button class="btn" @click="refresh(true)">重试</button></div>
        <section v-if="record.status" class="workbench-summary" aria-label="执行摘要">
          <div><small>执行结果</small><strong><span class="tag" :class="statusClass(record.status)">{{ statusLabel(record.status) }}</span></strong></div>
          <div><small>执行耗时</small><strong>{{ elapsed }}</strong></div>
          <div><small>任务代码版本</small><strong class="mono" :title="record.code_version?.task_release">{{ record.code_version?.task_release?.slice(0,12) || '未记录' }}</strong></div>
        </section>
        <div v-if="reason || failureHint" class="inline-alert warning execution-reason"><strong>{{ reason ? '执行说明' : '日志中的错误线索' }}</strong><p>{{ reason.length > 320 ? reason.slice(0,320) + '…' : reason || failureHint }}</p></div>
        <AiAnalysis v-if="['failed','timed_out','interrupted'].includes(record.status)" :key="runId"
          kind="failure" title="AI 分析失败原因" :context="{run_id:runId}" />
        <div class="filter-actions execution-content-tabs" aria-label="执行内容切换">
          <button class="btn" :class="contentView === 'logs' ? 'primary' : ''" :aria-pressed="contentView === 'logs'" @click="contentView='logs'">执行日志</button>
          <button class="btn" :class="contentView === 'outputs' ? 'primary' : ''" :aria-pressed="contentView === 'outputs'" @click="outputsVisited=true;contentView='outputs'">输出文件</button>
          <button v-if="canOperate && record.status && !['queued','running'].includes(record.status)" class="btn" :disabled="retrying" @click="$emit('retry',record)">再执行一次</button>
          <button v-if="canReplay && record.end_time && record.start_time" class="btn" :disabled="replayPending" @click="$emit('replay', runId)">{{ replayPending ? '处理中…' : '按历史参数重跑' }}</button>
        </div>
        <details v-if="record.status" class="disclosure"><summary>执行时间、来源与版本信息</summary><div class="disclosure-body"><div class="execution-meta">
          <span v-if="record.pid">任务 ID：{{ record.pid }}</span>
          <span v-if="record.group_name">组名：{{ record.group_name }}</span>
          <span v-if="record.folder_name">任务目录：{{ record.folder_name }}</span>
          <span>来源：{{ executionSource(record) }} · {{ record.actor }}</span>
          <span v-if="record.replay_of">原执行：{{ record.replay_of }}</span>
          <span>开始：{{ record.start_time || '尚未开始' }}</span><span>结束：{{ record.end_time || '尚未结束' }}</span>
          <span>最近心跳：{{ record.heartbeat || '-' }}</span>
          <span>计划：{{ record.scheduled_time || record.created_at || '-' }} · 启动延迟：{{ record.start_delay_seconds?.toFixed(2) ?? '-' }} 秒</span>
        </div><p v-if="reason.length > 320" class="execution-reason">{{ reason }}</p>
        <details v-if="record.code_version" class="disclosure"><summary>本次执行的代码与环境</summary><div class="disclosure-body"><p>平台版本：{{ record.code_version.release }} · {{ record.code_version.python }}</p><p v-if="record.code_version.task_release" class="mono">任务版本 {{ record.code_version.task_release }} · 包 SHA256 {{ record.code_version.package_sha256 }}</p><p class="mono">入口 {{ record.code_version.entry }} · SHA256 {{ record.code_version.entry_sha256 }}</p><p class="mono">依赖摘要 {{ record.code_version.dependency_sha256 }}</p><p class="hint">代码查看页显示当前文件；历史执行以此处版本和摘要为准。</p></div></details>
        <p v-if="record.business_date" class="hint">业务日期：{{ record.business_date }} · 重试次数：{{ record.retry_attempt || 0 }}</p>
        <p v-if="record.code_version?.shared_sdk_sha256" class="hint mono">公共 SDK：{{ record.code_version.shared_sdk_package || '冻结快照' }} · {{ record.code_version.shared_sdk_sha256 }}</p>
        </div></details>
        <p v-if="record.log_truncated" class="hint">保留日志已达到容量上限，后续输出已丢弃。</p>
        <div v-show="contentView === 'logs'" class="execution-log-panel">
        <p v-if="logUnavailable" class="hint">{{ record.log_cleaned_at ? '日志文件已清理，执行记录和历史摘要仍然保留。' : '日志尚未生成或已超过保留期限。' }}</p>
        <p v-else class="hint">{{ historical ? '正在分段查看历史日志' : '默认展示日志末尾，页面最多保留最近 256 KiB' }} · 文件大小 {{ (logSize/1024).toFixed(1) }} KiB。整份搜索区分大小写。</p>
        <div class="filter-actions" aria-label="日志分段导航"><button class="btn" :disabled="initialLoading || inFlight || !pageStart" @click="showPage(0)">日志开头</button><button class="btn" :disabled="initialLoading || inFlight || !pageStart" @click="showPage(Math.max(0,pageStart-65536))">较早一段</button><button class="btn" :disabled="initialLoading || inFlight || !historical || offset>=logSize" @click="showPage(offset)">较后一段</button><button class="btn" :disabled="initialLoading || inFlight || logUnavailable" @click="showPage('tail')">最新日志</button></div>
        <ExecutionLogSearch :key="runId" :run-id="runId" :unavailable="logUnavailable" :active="contentView === 'logs'" @filter="setFilter" @locate="hit => showPage(hit.context_offset, hit)">
          <label class="execution-log-follow"><input v-model="follow" type="checkbox">自动滚动</label>
          <button type="button" class="btn" :disabled="!filtered || logUnavailable" @click="copyLog">复制当前片段</button>
          <a v-if="!logUnavailable" class="btn" :href="`/api/taskinfo/run-download?run_id=${runId}`" download>下载保留日志</a></ExecutionLogSearch>
        <p v-if="copyMessage" class="hint" role="status">{{ copyMessage }}</p>
        <pre ref="logElement" class="log-pre execution-output" tabindex="0"><template v-if="marked">{{ marked.before }}<mark>{{ marked.text }}</mark>{{ content.slice(marked.before.length + marked.text.length) }}</template><template v-else>{{ filtered || emptyExecutionLog(record.status, search) }}</template></pre>
        </div>
        <TaskArtifacts v-if="outputsVisited" v-show="contentView === 'outputs'" :key="runId" :run-id="runId" :status="record.status" />
      </div>
  </ModalShell>
</template>
<script setup>
import ModalShell from './ModalShell.vue';
import AiAnalysis from './AiAnalysis.vue';
import TaskArtifacts from './TaskArtifacts.vue';
import ExecutionLogSearch from './ExecutionLogSearch.vue';
import { copyText } from '../clipboard';
import { ref, computed, watch, onUnmounted, nextTick } from 'vue';
import { timestamp } from '../timebase';
import {useRefreshLoop} from '../composables/useRefreshLoop.js';
import { api } from '../api';
import LoadingStatus from './LoadingStatus.vue';
import { statusLabel, statusClass, emptyExecutionLog, executionSource } from '../executionLabels';
const props = defineProps({ embedded: Boolean, runId: { type: String, default: '' }, initialExecution: { type: Object, default: null }, canOperate:Boolean, retrying:Boolean, canReplay:Boolean, replayPending:Boolean });
defineEmits(['close','retry','replay']);
const record = ref({}), content = ref(''), error = ref(''), search = ref(''), follow = ref(true), logElement = ref(null);
const reason = computed(() => String(record.value.reason || '').trim());
const elapsed=computed(()=>{const seconds=(timestamp(record.value.end_time)-timestamp(record.value.start_time))/1000;return Number.isFinite(seconds)&&seconds>=0?`${seconds.toFixed(1)} 秒`:'—';});
const failureHint=computed(()=>['failed','timed_out','interrupted'].includes(record.value.status)&&!record.value.reason ? content.value.split('\n').reverse().find(line=>/\b(?:error|exception|traceback)\b|失败|异常/i.test(line))?.trim().slice(0,320) || '' : '');
const initialLoading = ref(false), contentView=ref('logs'),outputsVisited=ref(false);
const pageStart=ref(0), logSize=ref(0), logUnavailable=ref(false), historical=ref(false), offset=ref('tail'), inFlight=ref(false);
let generation = 0;
const complete=ref(false);
const selectedHit = ref(null);
const marked = computed(() => {
  const hit = selectedHit.value;
  if (hit && pageStart.value === hit.context_offset && content.value.startsWith(hit.before + hit.text)) return hit;
  return null;
});
function setFilter(value) {
  search.value = value;
  selectedHit.value = null;
}
const filtered = computed(() => search.value ? content.value.split('\n').filter(line => line.toLowerCase().includes(search.value.toLowerCase())).join('\n') : content.value);
const copyMessage = ref('');
watch([() => props.runId, filtered], () => { copyMessage.value = ''; });
async function copyLog() {
  const text = filtered.value;
  const seq = generation;
  if (!text) return;
  const ok = await copyText(text);
  if (seq === generation && filtered.value === text) {
    copyMessage.value = ok ? '已复制当前显示的日志。' : '请选中日志文字，再用系统的复制命令。';
  }
}
async function applyResult(result, seq) {
  if (seq !== generation) return;
  record.value = result.record;
  if (!content.value) pageStart.value=result.start_offset;
  logSize.value=result.log_size; logUnavailable.value=result.log_unavailable;
  content.value += result.content;
  offset.value = result.next_offset;
  const encoded=new TextEncoder().encode(content.value);
  if (encoded.length > 256 * 1024) { let start=encoded.length-256*1024;while((encoded[start]&0xc0)===0x80)start++;content.value=new TextDecoder().decode(encoded.slice(start));pageStart.value=offset.value-(encoded.length-start); }
  error.value = '';
  complete.value=!['queued','running'].includes(record.value.status) && !result.has_more;
  await nextTick();
  if (seq === generation && logElement.value) {
    if (historical.value) logElement.value.scrollTop = 0;
    else if (follow.value) logElement.value.scrollTop = logElement.value.scrollHeight;
  }
}
async function refresh(manual=false) {
  if (!props.runId || inFlight.value || historical.value && manual!==true || document.visibilityState === 'hidden') return;
  inFlight.value = true;
  const seq = generation;
  try {
    const result = await api.execution(props.runId, offset.value);
    await applyResult(result, seq);
  } catch (err) { if (seq === generation) error.value = err.message; return false; }
  finally { if (seq === generation) {inFlight.value = false;initialLoading.value = false;} }
}
function showPage(position, hit = null) {
  generation++;
  selectedHit.value = hit;
  inFlight.value = false;
  complete.value = false;
  historical.value = position !== 'tail';
  offset.value = position;
  content.value = '';
  initialLoading.value = true;
  refresh(true);
}
watch(() => props.runId, async () => {
  contentView.value='logs';outputsVisited.value=false;setFilter('');
  generation++; inFlight.value=false;complete.value=false; offset.value = 'tail'; historical.value=false; pageStart.value=0;logSize.value=0;logUnavailable.value=false; content.value = ''; record.value = {}; error.value = '';
  initialLoading.value = Boolean(props.runId);
  if (!props.runId) return;
  const initial=props.initialExecution;
  if (initial?.runId === props.runId && initial.data) {
    // Consume only this opening's response; live polling continues at the next interval.
    const seq=generation;
    inFlight.value=true;
    try { await applyResult(initial.data,seq); }
    finally { if(seq===generation){inFlight.value=false;initialLoading.value=false;} }
  } else refresh();
}, { immediate: true });
useRefreshLoop({load:refresh,enabled:()=>Boolean(props.runId && !historical.value && !complete.value),interval:1500,immediate:false});
onUnmounted(() => { generation++; });
</script>
