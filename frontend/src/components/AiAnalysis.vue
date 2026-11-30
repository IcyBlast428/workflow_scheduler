<template>
  <section ref="panel" class="ai-analysis" :aria-label="title">
    <form v-if="kind === 'docs'" class="ai-question" @submit.prevent="submit">
      <label :for="inputId">项目文档问答</label>
      <div class="ai-question-row">
        <input :id="inputId" v-model="question" class="input" maxlength="500" :disabled="busy"
          placeholder="例如：任务通过 NewDB 连接业务库，需要哪些授权？" />
        <button type="submit" class="btn" :disabled="busy || !question.trim()">{{ title }}</button>
      </div>
    </form>
    <div v-else class="ai-actions">
      <button type="button" class="btn" :disabled="busy" @click="submit">{{ job?.status === 'done' ? '检查分析更新' : title }}</button>
    </div>
    <p v-if="progress" class="hint" role="status">{{ progress }}</p>
    <p v-else-if="retryAfter" class="hint" role="status">后台预分析已开启。结果就绪后会自动显示，也可手动开始。</p>
    <p v-if="error" class="inline-alert warning ai-error" role="alert">{{ error }}
      <button v-if="interruptedId" type="button" class="btn" @click="resume">重新获取结果</button>
    </p>
    <p v-if="job?.timing" class="hint">排队 {{ (job.timing.queue_ms / 1000).toFixed(1) }} 秒 · 总耗时 {{ (job.timing.total_ms / 1000).toFixed(1) }} 秒<span v-if="job.review?.budget"> · {{ job.review.budget.batches }} 批 · 审阅窗口 {{ job.review.budget.context_window.toLocaleString() }} tokens</span></p>
    <slot v-if="$slots.result" name="result" :job="job" :answer="answer" :saved-time="savedTime" />
    <div v-else-if="answer" class="ai-result">
      <details open>
        <summary>{{ resultTitle }}</summary>
        <p v-if="job.model || savedTime" class="hint ai-meta">
          <span v-if="job.model">{{ job.model }}</span>
          <span v-if="savedTime">保存于 {{ savedTime }}（UTC+8）</span>
        </p>
        <p class="ai-answer" :class="{'ai-generating': busy && job.status === 'running'}">{{ answer }}</p>
        <slot v-if="job.status === 'done'" name="actions" :answer="answer" />
      </details>
    </div>
  </section>
</template>
<script setup>
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue';
import { api } from '../api';
import { displayDateTime } from '../timebase';

const props = defineProps({
  kind: { type: String, required: true },
  title: { type: String, required: true },
  context: { type: Object, default: () => ({}) },
  startOnMount: Boolean,
});
const inputId = useId();
const panel = ref(null), retryAfter = ref(0);
const question = ref(''), job = ref(null), busy = ref(false), error = ref(''), interruptedId = ref('');
let timer, disposed = false;
let requestNumber = 0;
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
const savedTime = computed(() => {
  const seconds = job.value?.saved_at;
  return Number.isFinite(seconds) && seconds > 0 ? displayDateTime(new Date(seconds * 1000).toISOString()) : '';
});
const progress = computed(() => {
  if (!busy.value) return '';
  if (job.value?.status === 'queued') {
    const ahead = job.value.position;
    return Number.isInteger(ahead) && ahead > 0 ? `分析已排队，队列位置 ${ahead}。` : '分析已排队，等待模型处理…';
  }
  const batches = job.value?.progress;
  if (batches?.total > 0 && job.value.status === 'running') {
    return `模型正在检查代码，已完成 ${batches.completed} / ${batches.total} 批。`;
  }
  return job.value?.status === 'running' ? '模型正在分析…' : '正在提交分析请求…';
});
function receive(value) {
  if (disposed) return;
  job.value = value;
  if (value.status === 'queued' || value.status === 'running') {
    busy.value = true;
    timer = window.setTimeout(() => poll(value.id), value.status === 'running' ? 700 : 1500);
    return;
  }
  busy.value = false;
  if (value.status !== 'done') error.value = value.message || '本次分析未完成，可重新提交。';
}
async function poll(id) {
  try { receive(await api.aiAnalysisStatus(id)); }
  catch (reason) {
    if (disposed) return;
    busy.value = false;
    error.value = reason.message;
    if (['NETWORK_ERROR', 'HTTP_502', 'HTTP_503', 'HTTP_504'].includes(reason.code)) interruptedId.value = id;
    else job.value = null;
  }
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
  if (busy.value) return;
  const body = { ...props.context, kind: props.kind };
  if (props.kind === 'docs') {
    body.question = question.value.trim();
    if (!body.question) return;
  }
  ++requestNumber;
  window.clearTimeout(timer);
  retryAfter.value = 0;
  busy.value = true;
  job.value = null;
  error.value = '';
  interruptedId.value = '';
  try { receive(await api.startAiAnalysis(body)); }
  catch (reason) {
    if (disposed) return;
    busy.value = false;
    error.value = reason.message;
  }
}
function retryLookup(seq) {
  timer = window.setTimeout(() => lookup(seq), (retryAfter.value || 30) * 1000);
}
async function lookup(seq) {
  if (disposed || seq !== requestNumber) return;
  if (document.hidden || !panel.value?.getClientRects().length) {
    retryLookup(seq);
    return;
  }
  try {
    // Automatic checks can attach to background work, but never start inference.
    const value = await api.savedAiAnalysis({ ...props.context, kind: props.kind });
    if (disposed || seq !== requestNumber) return;
    retryAfter.value = value?.status === 'missing' && Number.isFinite(value.retry_after) && value.retry_after > 0
      ? Math.min(300, Math.max(1, value.retry_after)) : 0;
    if (retryAfter.value) retryLookup(seq);
    else if (['queued', 'running', 'done'].includes(value?.status)) receive(value);
  } catch {
    if (!disposed && seq === requestNumber) retryAfter.value = 0;
  }
}
onMounted(() => {
  if (props.startOnMount) submit();
  else if (props.kind !== 'docs') lookup(requestNumber);
});
onBeforeUnmount(() => { disposed = true; window.clearTimeout(timer); });
</script>
<style scoped>
.ai-analysis { display: grid; gap: 10px; min-width: 0; }
.ai-actions, .ai-question-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.ai-question { display: grid; gap: 8px; }
.ai-question label { font-weight: 600; }
.ai-question-row input { flex: 1 1 220px; min-width: 0; }
.ai-analysis p { margin: 0; }
.ai-result { min-width: 0; padding: 12px 16px; border: 1px solid var(--line); background: var(--panel-soft); border-radius: 8px; }
.ai-result summary { cursor: pointer; overflow-wrap: anywhere; }
.ai-answer { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.7; margin-top: 10px !important; }
.ai-meta { display: flex; flex-wrap: wrap; gap: 8px; padding-top: 6px; }
.ai-generating::after { content: ''; display: inline-block; width: .45em; height: .9em; background: var(--brand); margin-inline-start: .2em; vertical-align: text-bottom; }
.ai-error .btn { margin-top: 8px; }
</style>
