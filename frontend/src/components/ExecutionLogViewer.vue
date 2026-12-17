<template>
  <div class="execution-log-panel">
    <p v-if="unavailable" class="hint">{{ record.log_cleaned_at ? '日志文件已清理，执行记录和历史摘要仍然保留。' : '日志尚未生成或已超过保留期限。' }}</p>
    <div v-if="!unavailable && (pageStart || historical)" class="log-paging" role="group" aria-label="日志分段导航">
      <button class="btn" :disabled="busy || !pageStart" @click="$emit('page', 0)">日志开头</button>
      <button class="btn" :disabled="busy || !pageStart" @click="$emit('page', Math.max(0, pageStart - 65536))">较早一段</button>
      <button class="btn" :disabled="busy || !historical || offset >= logSize" @click="$emit('page', offset)">较后一段</button>
      <button class="btn" :disabled="busy" @click="$emit('page', 'tail')">最新日志</button>
      <span v-if="Number.isFinite(offset) && offset > pageStart" class="log-range">字节 {{ pageStart + 1 }}–{{ offset }} / {{ logSize }}</span>
    </div>
    <div v-if="live || (!unavailable && (content || historical || archived))" class="log-toolbar" role="group" aria-label="日志阅读工具">
      <strong v-if="selected" class="log-heading">原始日志</strong>
      <div class="log-search">
        <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="6.5" /><path d="m15 15 6 6" /></svg>
        <input v-model="query" class="input" type="search" maxlength="160" placeholder="查找当前段" aria-label="查找当前段"
          @input="clues = false" @keydown.enter.prevent="navigate($event.shiftKey ? -1 : 1)" />
        <span v-if="searching" class="log-match-count" role="status" :title="results.truncated ? '匹配较多，仅定位前 500 处' : ''">{{ matchLabel }}</span>
        <button type="button" aria-label="上一处" title="上一处（Shift + Enter）" :disabled="!count" @click="navigate(-1)">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 15 6-6 6 6" /></svg>
        </button>
        <button type="button" aria-label="下一处" title="下一处（Enter）" :disabled="!count" @click="navigate(1)">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
        </button>
      </div>
      <button class="btn log-clues" type="button" :aria-pressed="clues" @click="toggleClues"
        title="在当前段查找错误、异常、超时等常见关键词">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 2 21h20L12 3zm0 6v5m0 3v.2" /></svg>异常关键词
      </button>
      <span v-if="live" class="log-live" :class="{ paused }">{{ paused ? '已暂停' : '实时更新' }}</span>
      <span v-else-if="archived || historical" class="log-label">{{ archived ? '历史日志' : '历史片段' }}</span>
      <div class="log-actions">
        <button v-if="live" class="btn" type="button" @click="$emit('toggle-pause')">{{ paused ? '继续刷新' : '暂停刷新' }}</button>
        <button class="btn" type="button" :aria-pressed="wrap" @click="wrap = !wrap">自动换行</button>
        <button class="btn" type="button" :disabled="!content" @click="copy">{{ copyLabel }}</button>
        <button v-if="newOutput" class="btn primary" type="button" aria-label="跳到新输出" @click="jumpToEnd">新输出 ↓</button>
      </div>
    </div>
    <pre ref="output" class="log-pre execution-output" :class="{ nowrap: !wrap }" tabindex="0" aria-label="执行日志"
      @scroll="onScroll"><span v-for="part in fragments" :key="part.start"
      :data-frame="part.frame ? part.frame.start : null"
      :title="part.frame ? '定位源码 ' + part.frame.file + ':' + part.frame.line : undefined"
      @click="part.frame && $emit('select-frame', part.frame)"
      :class="{ 'log-frame': part.frame, 'selected-frame': part.frame && part.frame.start === selected?.start,
        'log-highlight': part.highlight, 'log-evidence': part.clue,
        'log-match': part.match >= 0, 'log-current': part.match === current && part.match >= 0 }">{{ part.text }}</span></pre>
  </div>
</template>

<script setup>
import { computed, nextTick, onUnmounted, ref, watch } from 'vue';
import { emptyExecutionLog } from '../executionLabels.js';
import { copyText } from '../clipboard.js';
import { findLogMatches, logFragments, verifiedLogLines } from '../logReading.js';

const props = defineProps({
  record: { type: Object, required: true },
  content: { type: String, default: '' },
  pageStart: Number, offset: [String, Number], logSize: Number,
  historical: Boolean, archived: Boolean, unavailable: Boolean,
  busy: Boolean, complete: Boolean, active: Boolean, paused: Boolean,
  highlights: Array, evidence: Object, frames: Array, selected: Object,
});
defineEmits(['page', 'toggle-pause', 'select-frame']);

const output = ref(null);
const wrap = ref(true);
const query = ref('');
const clues = ref(false);
const current = ref(0);
const newOutput = ref(false);
const live = computed(() => !props.historical && !props.archived && ['running', 'queued'].includes(props.record.status));
const searching = computed(() => !!query.value || clues.value);
const results = computed(() => findLogMatches(props.content, query.value, clues.value));
const count = computed(() => results.value.ranges.length);
const matchLabel = computed(() => {
  if (!count.value) return '无匹配';
  return `${current.value + 1} / ${count.value}${results.value.truncated ? '+' : ''}`;
});
const lines = computed(() => verifiedLogLines(props.content, props.pageStart, props.offset,
  props.logSize, props.highlights, props.evidence, props.frames));
const fragments = computed(() => {
  if (!props.content) {
    const status = props.archived && props.complete ? 'success' : props.record.status;
    return [{ start: 0, text: emptyExecutionLog(status), match: -1 }];
  }
  return logFragments(props.content, lines.value, results.value.ranges);
});

function toggleClues() {
  query.value = '';
  clues.value = !clues.value;
}
async function revealMatch() {
  await nextTick();
  if (!props.active) return;
  const box = output.value;
  const match = box?.querySelector('.log-current');
  if (!match) return;
  const area = box.getBoundingClientRect(), rect = match.getBoundingClientRect();
  box.scrollTop += rect.top - area.top - box.clientHeight / 3;
  if (!wrap.value) box.scrollLeft += rect.left - area.left - box.clientWidth / 4;
}
function navigate(delta) {
  if (!count.value) return;
  current.value = (current.value + delta + count.value) % count.value;
  revealMatch();
}
watch([query, clues], () => {
  current.value = 0;
  if (searching.value) revealMatch();
});
watch(count, value => {
  if (current.value >= value) current.value = 0;
});

let following = true;
function onScroll() {
  const box = output.value;
  if (!box || !props.active || !box.clientHeight) return;
  following = box.scrollHeight - box.scrollTop - box.clientHeight <= 2;
  if (following) newOutput.value = false;
}
function jumpToEnd() {
  if (output.value) output.value.scrollTop = output.value.scrollHeight;
  following = true;
  newOutput.value = false;
}
watch(() => props.content, async (text, previous) => {
  const box = output.value;
  if (!box) return;
  if (!text) {
    newOutput.value = false;
    current.value = 0;
    return;
  }
  if (previous) onScroll();
  const first = !previous;
  if (first) following = !props.historical;
  if (!first && !following) newOutput.value = true;
  await nextTick();
  if (!props.active || !output.value) return;
  if (first && searching.value && count.value) await revealMatch();
  else if (first && props.historical) box.scrollTop = 0;
  else if (following) jumpToEnd();
});
watch(() => props.active, async active => {
  if (active && following && !props.historical) {
    await nextTick();
    jumpToEnd();
  }
});
watch(wrap, async () => {
  if (searching.value && count.value) return revealMatch();
  await nextTick();
  if (following) jumpToEnd();
});

const copyLabel = ref('复制本段');
let copyTimer;
async function copy() {
  const text = props.content;
  if (!text) return;
  const ok = await copyText(text);
  window.clearTimeout(copyTimer);
  copyLabel.value = ok ? '已复制' : '复制失败';
  copyTimer = window.setTimeout(() => { copyLabel.value = '复制本段'; }, 1800);
}
onUnmounted(() => window.clearTimeout(copyTimer));

defineExpose({
  output,
  focusEvidence() {
    query.value = '';
    clues.value = false;
    if (props.historical && output.value) output.value.scrollTo(0, 0);
    output.value?.focus();
  },
});
</script>

<style scoped>
.execution-log-panel { container-type: inline-size; }
.log-toolbar, .log-paging, .log-actions, .log-search { display: flex; align-items: center; min-width: 0; gap: 6px; }
.log-toolbar, .log-actions, .log-paging { flex-wrap: wrap; }
.log-toolbar { gap: 8px; }
.log-heading {font-size:13px;}
@container (max-width:680px) { .log-heading {display:none;} }
.log-toolbar .btn, .log-paging .btn { min-height: 34px; font-size: 12px; line-height: 1.4; padding: 6px 10px; }
.log-actions { margin-left: auto; }
.log-toolbar svg { width: 16px; height: 16px; flex: none; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.log-search {
  flex: 1 1 215px; max-width: 400px; gap: 2px; padding: 0 3px 0 9px; border: 1px solid var(--line-strong);
  border-radius: var(--radius); background: var(--input-bg); color: var(--muted);
}
.log-search:focus-within { border-color: var(--brand); box-shadow: 0 0 0 2px var(--brand-soft); }
.log-search .input { min-width: 0; border: 0; padding: 6px; min-height: 32px; font-size: 13px; background: transparent; box-shadow: none; }
.log-search button {
  flex: none; display: grid; place-items: center; width: 27px; height: 27px; padding: 0;
  color: var(--ink); background: transparent; border: 0; border-radius: 5px;
}
.log-search button:hover:not(:disabled) { background: var(--panel-soft); }
.log-live, .log-label, .log-match-count, .log-range { font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; }
.log-match-count { white-space: nowrap; }
.log-range { margin-left: auto; overflow-wrap: anywhere; }
.log-live { display: inline-flex; align-items: center; gap: 6px; color: var(--success); }
.log-live.paused { color: var(--warning-ink); }
.log-live::before { content: ''; width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.log-toolbar [aria-pressed="true"] { background: var(--accent-soft); border-color: var(--brand); color: var(--brand-strong); }
.log-toolbar .log-clues[aria-pressed="true"] { color: var(--danger); background: var(--danger-soft); border-color: var(--danger-edge); }
.execution-output {
  font-size: 13px; line-height: 1.7; tab-size: 4; scrollbar-gutter: stable; overscroll-behavior: contain;
}
.execution-output:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.log-frame { color: var(--syntax-title, var(--brand-strong)); cursor: pointer; text-decoration: underline dotted; text-underline-offset: 3px; }
.log-frame:hover { background: var(--brand-soft); }
.log-frame.selected-frame { color: var(--trace-color); background: var(--trace-tint); text-decoration: none; }
.log-highlight:not(.log-frame) { color: var(--danger); }
.log-evidence { background: var(--danger-soft); text-decoration: underline; text-decoration-color: var(--danger); text-underline-offset: 3px; }
.log-match { background: var(--brand-soft); box-shadow: inset 0 -1px var(--brand); }
.log-current { color: var(--on-brand); background: var(--brand-fill); border-radius: 2px; }
@container (max-width: 635px) {
  .log-toolbar { gap: 6px; }
  .log-search { flex: 1 1 100%; max-width: none; }
  .log-toolbar .btn, .log-paging .btn { padding-inline: 7px; }
  .log-actions { margin-left: 0; }
  .log-range { margin-left: 0; }
  .execution-output { padding: 12px; font-size: 12px; }
}
@container (max-width: 360px) {
  .log-toolbar .btn, .log-paging .btn { padding-inline: 5px; }
  .log-clues svg { display: none; }
}
</style>
