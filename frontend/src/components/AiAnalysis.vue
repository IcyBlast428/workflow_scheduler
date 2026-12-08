<template>
  <section class="ai-analysis" :aria-label="title">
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
    <p v-if="lastComplete && attempt !== lastComplete && (busy || error)" class="hint">显示上次完成的分析。</p>
    <slot v-if="$slots.result" name="result" :job="job" :answer="answer" />
    <div v-else-if="answer" class="ai-result">
      <details open>
        <summary>{{ resultTitle }}</summary>
        <p class="ai-answer" :class="{'ai-generating': busy && job.status === 'running'}">{{ answer }}</p>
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
const busy = ref(false), error = ref(''), interruptedId = ref('');
const service = ref(null), visible = ref(false);
const runnable = computed(() => props.active && visible.value);
const unavailable = computed(() => service.value === 'unavailable');
const serviceNotice = computed(() => unavailable.value ? 'AI 暂不可用。' :
  !props.automatic && service.value === 'disabled' ? 'AI 已停用。' : '');
const job = computed(() => lastComplete.value || attempt.value);
defineExpose({
  review: computed(() => job.value?.review),
  serviceStatus: service,
  logHighlights: computed(() => job.value?.status === 'done' ? (job.value.highlights || []) : []),
});
let timer, serviceTimer, disposed = false;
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
  if (job.value?.status === 'running') return 'AI 正在生成回答';
  if (job.value?.status === 'failed') return '生成中断 · 以下为部分内容';
  return props.kind === 'docs' ? 'AI 回答' : props.title;
});
const progress = computed(() => {
  if (!busy.value) return '';
  if (attempt.value?.status === 'queued') {
    const ahead = attempt.value.position;
    return Number.isInteger(ahead) && ahead > 0 ? `分析已排队，队列位置 ${ahead}。` : '分析已排队，等待模型处理…';
  }
  const batches = attempt.value?.progress;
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
  if (runnable.value) timer = window.setTimeout(() => poll(value.id), delay);
}

function receive(value) {
  if (disposed) return;
  attempt.value = value;
  if (value.status === 'queued' || value.status === 'running') {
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
    const value = await api.aiAnalysisStatus(id);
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
    if (transient) interruptedId.value = id;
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
async function submit() {
  if (busy.value || !runnable.value || unavailable.value) return;
  const body = { ...props.context, kind: props.kind };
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
    if (value?.status === 'queued' || value?.status === 'running') {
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

watch(runnable, active => {
  if (!active) {
    window.clearTimeout(timer);
    window.clearTimeout(serviceTimer);
    return;
  }
  checkService();
  if (props.startOnMount && !openedDraft) {
    openedDraft = true;
    submit();
  } else if (props.automatic && !lookupStarted) {
    timer = window.setTimeout(lookup, props.kind === 'optimization' ? 160 : 0);
  } else if (busy.value && attempt.value?.id) {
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
  document.removeEventListener('visibilitychange', trackVisibility);
  window.clearTimeout(timer);
  window.clearTimeout(serviceTimer);
});
</script>
<style scoped>
.ai-analysis { display: grid; gap: 10px; min-width: 0; }
.ai-analysis:empty { display: none; }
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
