<template>
  <section class="ai-analysis" :class="{'failure-ai':kind === 'failure'}" :aria-label="title">
    <header v-if="kind === 'failure'" class="ai-heading">
      <strong>✧ AI 诊断</strong>
      <span v-if="job?.model">{{ job.model }}</span>
      <span v-if="job?.diagnosis?.inkling_mode === 'fast'">快速诊断</span>
      <span v-else-if="job?.diagnosis?.inkling_mode === 'deep'">深度诊断</span>
      <span v-else-if="job?.diagnosis?.direct">已请求直接回答</span>
      <span v-if="job?.status === 'done' && job.timing?.total_ms != null && !job.diagnosis?.reused">
        <template v-if="job.timing.first_text_ms != null">首段 {{ formatSeconds(job.timing.first_text_ms) }} · </template>总耗时 {{ formatSeconds(job.timing.total_ms) }}
      </span>
      <button v-if="error && !busy && !unavailable" class="btn" type="button"
        @click="interruptedId ? resume() : submit(Boolean(lastComplete))">{{ interruptedId ? '重新获取结果' : '重试诊断' }}</button>
      <button v-else-if="lastComplete" class="btn" type="button" :disabled="busy || service !== 'ready'"
        title="使用最新保存的提示词重新分析这条记录，不会执行任务" @click="submit(true)">重新分析</button>
      <button v-if="lastComplete?.diagnosis?.inkling_mode && lastComplete.diagnosis.inkling_mode !== 'deep'"
        class="btn" type="button" :disabled="busy || service !== 'ready'"
        title="仅本次使用高思考强度，可能需要几分钟。不会重新执行任务。" @click="submit(true, true)">深度分析</button>
    </header>
    <form v-if="kind === 'docs'" class="ai-question" @submit.prevent="submit">
      <label :for="inputId">项目文档问答</label>
      <div class="ai-question-row">
        <input :id="inputId" v-model="question" class="input" maxlength="500" :disabled="busy"
          placeholder="例如：任务通过 NewDB 连接业务库，需要哪些授权？" />
        <button type="submit" class="btn" :disabled="busy || unavailable || !question.trim()">{{ title }}</button>
      </div>
    </form>
    <div v-else-if="!automatic || $slots.options" class="ai-actions">
      <slot name="options" />
      <button v-if="!automatic" type="button" class="btn" :disabled="busy || unavailable" @click="submit">{{ title }}</button>
    </div>
    <p v-if="progress" class="hint" role="status">{{ progress }}</p>
    <p v-else-if="serviceNotice && !error" class="hint" role="status">{{ serviceNotice }}</p>
    <p v-if="error" class="inline-alert warning ai-error" role="alert">{{ error }}
      <button v-if="interruptedId && !automatic" type="button" class="btn" @click="resume">重新获取结果</button>
    </p>
    <p v-if="lastComplete && job === lastComplete && attempt !== lastComplete && (busy || error)" class="hint">显示上次完成的分析。</p>
    <slot v-if="$slots.result" name="result" :job="job" :answer="answer" />
    <div v-else-if="answer" class="ai-result">
      <details open>
        <summary>{{ resultTitle }}</summary>
        <p v-if="kind === 'failure' && job.diagnosis" class="hint">
          <template v-if="!job.diagnosis.with_code">仅依据执行记录和可用日志</template>
          <template v-else-if="job.diagnosis.log_lines != null">日志 {{ job.diagnosis.log_lines }} 行 · 源码 {{ job.diagnosis.code_lines }} 行</template>
          <template v-else>执行记录、日志与执行版本源码节选</template>
          <span v-if="job.diagnosis.reused"> · 已复用同版本相同错误的诊断，请核对本次日志</span>
        </p>
        <p class="ai-answer" :class="{'ai-generating': busy && job.status === 'running'}">{{ answer }}</p>
        <p v-if="kind === 'failure' && job.diagnosis?.rerun_check" class="inline-alert warning">
          <strong>重跑前请人工确认</strong>
          {{ job.diagnosis.rerun_check }}。AI 不会触发重跑。
        </p>
        <slot v-if="job.status === 'done'" name="actions" :answer="answer" />
      </details>
    </div>
  </section>
</template>
<script setup>
import { computed, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue';
import { api } from '../api';

const props = defineProps({
  kind: { type: String, required: true },
  title: { type: String, required: true },
  context: { type: Object, default: () => ({}) },
  automatic: Boolean,
  active: { type: Boolean, default: true },
  startOnMount: Boolean,
});
const inputId = useId();
const question = ref(''), attempt = ref(null), lastComplete = ref(null);
const faultStats = ref(null);
const busy = ref(false), error = ref(''), interruptedId = ref('');
const service = ref(null), visible = ref(false);
const runnable = computed(() => props.active && visible.value);
const unavailable = computed(() => service.value === 'unavailable');
const serviceNotice = computed(() => unavailable.value ? 'AI 暂不可用。' :
  !props.automatic && service.value === 'disabled' ? 'AI 已停用。' : '');
const job = computed(() => {
  if (props.kind === 'failure' && busy.value && attempt.value?.status === 'running' && attempt.value.answer)
    return attempt.value;
  return lastComplete.value || attempt.value;
});
const formatSeconds = ms => (ms / 1000).toFixed(1) + ' 秒';
defineExpose({
  faultStats,
  review: computed(() => job.value?.review),
  serviceStatus: service,
  logHighlights: computed(() => job.value?.status === 'done' ? (job.value.highlights || []) : []),
});
let timer, serviceTimer, statsTimer, disposed = false;
let serviceRequest = 0, lastQuestion = '', openedDraft = false;
let lookupStarted = false, cacheMiss = false, autoAttempts = 0, retryAllowed = false, retryAt = 0;
let polling = false, pollRetried = false;
const answer = computed(() => {
  const text = job.value?.answer || '';
  // Older servers returned numbered sources. Preserve error codes in the actual diagnosis.
  if (!job.value?.evidence?.length) return text;
  const ids = new Set(job.value.evidence.map(item => item.id));
  return text.replace(/[ \t]*(?:\[|【)\s*(E\d+(?:\s*[,，、–-]\s*E?\d+)*)\s*(?:\]|】)/g,
    (match, group) => group.match(/\d+/g).every(n => ids.has('E' + n)) ? '' : match);
});
const resultTitle = computed(() => {
  if (props.kind === 'failure' && job.value?.status === 'done') return '故障分析与建议';
  if (job.value?.status === 'running') return 'AI 正在生成回答';
  if (job.value?.status === 'failed') return '生成中断 · 以下为部分内容';
  return props.kind === 'docs' ? 'AI 回答' : props.title;
});
const progress = computed(() => {
  if (!busy.value) return '';
  if (attempt.value?.status === 'matching') return '同类故障正在分析，完成后将复用结果，无需再次排队。';
  if (attempt.value?.status === 'queued') {
    const ahead = attempt.value.position;
    return Number.isInteger(ahead) && ahead > 0 ? `分析已排队，队列位置 ${ahead}。` : '分析已排队，等待模型处理…';
  }
  const batches = attempt.value?.progress;
  if (props.kind === 'failure' && attempt.value?.status === 'running') {
    const elapsed = attempt.value.elapsed_seconds;
    const phase = attempt.value.answer ? '正在生成诊断' : '正在等待模型返回正文';
    return Number.isFinite(elapsed) ? `${phase} · 已等待 ${elapsed} 秒（含排队）` : phase + '…';
  }
  if (batches?.total > 0 && attempt.value.status === 'running') {
    return `模型正在检查代码，已完成 ${batches.completed} / ${batches.total} 批。`;
  }
  return attempt.value?.status === 'running' ? '模型正在分析…' : '正在提交分析请求…';
});

async function checkService() {
  if (!runnable.value) return;
  const verify = props.kind === 'failure';
  const id = ++serviceRequest;
  window.clearTimeout(serviceTimer);
  try {
    const result = await api.aiServiceStatus(verify);
    if (disposed || id !== serviceRequest) return;
    const recovered = unavailable.value && result.status === 'ready';
    service.value = result.status;
    if (recovered && !interruptedId.value) {
      retryAllowed = autoAttempts === 1 && Boolean(error.value);
      error.value = '';
    }
    if (unavailable.value && runnable.value) {
      const seconds = Math.min(300, Math.max(3, Number(result.retry_after) || 30));
      serviceTimer = window.setTimeout(checkService, seconds * 1000);
    } else if (verify && result.status === 'ready' && runnable.value) {
      serviceTimer = window.setTimeout(checkService, 15000);
    }
    maybeStart();
  } catch {
    if (disposed || id !== serviceRequest || !runnable.value) return;
    if (verify) service.value = 'unavailable';
    if (unavailable.value) serviceTimer = window.setTimeout(checkService, 15000);
  }
}

function schedulePoll(value, delay = value.status === 'running' ? 700 : 1500) {
  window.clearTimeout(timer);
  if (value.status === 'matching') {
    if (runnable.value) timer = window.setTimeout(() => poll(null), 4000);
    return;
  }
  if (runnable.value) timer = window.setTimeout(() => poll(value.id),
    props.kind === 'failure' ? Math.max(delay, 3000) : delay);
}

function receive(value) {
  if (disposed) return;
  if (value.fault_stats) faultStats.value = value.fault_stats;
  if (props.kind === 'failure' && !lastComplete.value && value.previous?.status === 'done')
    lastComplete.value = value.previous;
  attempt.value = value;
  if (['queued', 'running', 'matching'].includes(value.status)) {
    busy.value = true;
    schedulePoll(value);
    return;
  }
  busy.value = false;
  if (value.status === 'done') lastComplete.value = value;
  else {
    error.value = value.message || '本次分析未完成。';
    checkService();
  }
}
async function poll(id) {
  if (polling || !runnable.value) return;
  polling = true;
  try {
    const value = id ? await api.aiAnalysisStatus(id) : await api.savedAiAnalysis({...props.context, kind:props.kind});
    pollRetried = false;
    receive(value);
  }
  catch (reason) {
    if (disposed) return;
    const transient = ['NETWORK_ERROR', 'HTTP_502', 'HTTP_503', 'HTTP_504'].includes(reason.code);
    if (props.automatic && transient && !pollRetried) {
      pollRetried = true;
      schedulePoll(attempt.value, 2000);
      return;
    }
    busy.value = false;
    error.value = reason.message;
    if (transient && id) interruptedId.value = id;
    else attempt.value = null;
    if (['HTTP_401', 'HTTP_403'].includes(reason.code)) lastComplete.value = null;
  }
  finally { polling = false; }
}
function resume() {
  const id = interruptedId.value;
  if (!id || busy.value) return;
  interruptedId.value = '';
  error.value = '';
  busy.value = true;
  poll(id);
}
async function submit(reanalyze = false, deep = false) {
  if (busy.value || !runnable.value || unavailable.value) return;
  const body = { ...props.context, kind: props.kind };
  if (props.kind === 'failure' && reanalyze === true) body.reanalyze = true;
  if (body.reanalyze && deep === true) body.deep = true;
  if (props.kind === 'docs') {
    body.question = question.value.trim();
    if (!body.question) return;
    if (body.question !== lastQuestion) lastComplete.value = null;
    lastQuestion = body.question;
  }
  window.clearTimeout(timer);
  busy.value = true;
  attempt.value = null;
  error.value = '';
  interruptedId.value = '';
  pollRetried = false;
  try { receive(await api.startAiAnalysis(body)); }
  catch (reason) {
    if (disposed) return;
    busy.value = false;
    error.value = reason.message;
    if (['HTTP_401', 'HTTP_403'].includes(reason.code)) lastComplete.value = null;
    if (props.automatic && autoAttempts === 1 && reason.code === 'HTTP_429') {
      retryAllowed = true;
      retryAt = Date.now() + 6000;
      maybeStart();
    }
    if (reason.code === 'HTTP_503') checkService();
  }
}

function maybeStart() {
  if (!props.automatic || !runnable.value || service.value !== 'ready' || !cacheMiss || busy.value ||
      lastComplete.value || interruptedId.value || (autoAttempts && !retryAllowed)) return;
  const delay = retryAt - Date.now();
  if (delay > 0) {
    window.clearTimeout(timer);
    timer = window.setTimeout(maybeStart, delay);
    return;
  }
  autoAttempts++;
  retryAllowed = false;
  submit();
}
async function lookup() {
  if (disposed || !runnable.value || lookupStarted) return;
  lookupStarted = true;
  try {
    const value = await api.savedAiAnalysis({ ...props.context, kind: props.kind });
    if (disposed) return;
    if (value?.fault_stats) faultStats.value = value.fault_stats;
    if (['queued', 'running', 'matching'].includes(value?.status)) {
      autoAttempts = 1;
      cacheMiss = true;
      receive(value);
    } else if (value?.status === 'done') {
      receive(value);
    } else if (value?.status === 'missing') {
      cacheMiss = true;
      maybeStart();
    }
  } catch {
    // A failed read (including access revocation) does not authorize generation.
  }
}

async function refreshCounts() {
  if (!runnable.value || !faultStats.value || busy.value || disposed) return;
  const snapshot = attempt.value;
  try {
    const value = await api.savedAiAnalysis({...props.context, kind:props.kind});
    if (!disposed && !busy.value && snapshot === attempt.value) faultStats.value = value.fault_stats || null;
  } catch (err) {
    if (['HTTP_401','HTTP_403'].includes(err.code)) faultStats.value = null;
  }
}

watch(runnable, active => {
  window.clearInterval(statsTimer);
  if (!active) {
    window.clearTimeout(timer);
    window.clearTimeout(serviceTimer);
    return;
  }
  if (props.kind === 'failure') statsTimer = window.setInterval(refreshCounts, 60000);
  checkService();
  if (props.startOnMount && !openedDraft) {
    openedDraft = true;
    submit();
  } else if (props.automatic && !lookupStarted) {
    timer = window.setTimeout(lookup, props.kind === 'optimization' ? 160 : 0);
  } else if (busy.value && (attempt.value?.id || attempt.value?.status === 'matching')) {
    schedulePoll(attempt.value);
  }
});

function trackVisibility() { visible.value = !document.hidden; }
onMounted(() => {
  document.addEventListener('visibilitychange', trackVisibility);
  trackVisibility();
});
onBeforeUnmount(() => {
  disposed = true;
  window.clearInterval(statsTimer);
  document.removeEventListener('visibilitychange', trackVisibility);
  window.clearTimeout(timer);
  window.clearTimeout(serviceTimer);
});
</script>
<style scoped>
.ai-analysis { display: grid; gap: 10px; min-width: 0; }
.ai-analysis:empty { display: none; }
.failure-ai { --ai-accent:#c6adff; padding:12px 14px; background:color-mix(in srgb,var(--ai-accent) 5%,var(--panel)); border-radius:9px; border:1px solid color-mix(in srgb,var(--ai-accent) 30%,var(--line)); }
:root[data-theme="light"] .failure-ai { --ai-accent:#683ca4; }
.ai-heading { display:flex; align-items:center; flex-wrap:wrap; gap:6px 12px; color:var(--muted); font-size:12px; }
.ai-heading strong { color:var(--ai-accent); font-size:14px; }
.ai-heading button { min-height:30px; padding:4px 9px; }
.ai-heading button:first-of-type { margin-left:auto; }
.failure-ai .ai-result { padding:0; border:none; background:none; }
.failure-ai .ai-error { padding:0; background:none; border:0; font-size:13px; color:var(--muted-strong); }
.failure-ai .ai-answer { font-size:14px; }
.failure-ai .inline-alert:not(.ai-error) { margin-top:12px; }
.ai-actions, .ai-question-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.ai-question { display: grid; gap: 8px; }
.ai-question label { font-weight: 600; }
.ai-question-row input { flex: 1 1 220px; min-width: 0; }
.ai-analysis p { margin: 0; }
.ai-result { min-width: 0; padding: 12px 16px; border: 1px solid var(--line); background: var(--panel-soft); border-radius: 8px; }
.ai-result summary { cursor: pointer; overflow-wrap: anywhere; }
.ai-answer { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.7; margin-top: 10px !important; }
.ai-generating::after { content: ''; display: inline-block; width: .45em; height: .9em; background: var(--brand); margin-inline-start: .2em; vertical-align: text-bottom; }
.ai-error .btn { margin-top: 8px; }
</style>
