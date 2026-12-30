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
        <button v-if="longLines && wrap" class="btn" type="button" :aria-pressed="fold" @click="fold = !fold">折叠长行</button>
        <button class="btn" type="button" :disabled="!content" @click="copy(content)">{{ copyLabel }}</button>
        <button v-if="newOutput" class="btn primary" type="button" aria-label="跳到新输出" @click="jumpToEnd"><ActionIcon name="down" />新输出</button>
      </div>
    </div>
    <div v-if="content" class="line-tools">
      <span v-if="!structure">本段行数过多，已使用原文模式</span>
      <template v-else>
        <span>{{ pageStart ? '段内' : '' }}共 {{ structure.rows.length }} 行</span>
        <button v-if="activeRow" class="btn subtle" type="button" @click="copy(activeRow.raw)"><ActionIcon name="copy" />复制第 {{ activeRow.number }} 行</button>
        <span v-else>点击行可复制或预览 JSON</span>
        <button v-if="activeTrace" class="btn subtle" type="button" @click="copy(content.slice(activeTrace.start, activeTrace.end))"><ActionIcon name="copy" />复制异常堆栈</button>
      </template>
      <button v-if="selection" class="btn subtle" type="button" @mousedown.prevent @click="copy(selection)"><ActionIcon name="copy" />复制选中内容</button>
    </div>
    <pre v-if="pretty" class="json-preview" aria-label="JSON 格式化预览">{{ pretty }}</pre>
    <pre ref="output" class="log-pre execution-output" :class="{ nowrap: !wrap, marked: markers.length }" tabindex="0" aria-label="执行日志"
      @scroll="onScroll" @click="selectRow" @keydown.alt.up.prevent="moveRow(-1)" @keydown.alt.down.prevent="moveRow(1)"><template v-if="rows.length"><span
        v-for="row in rows" :key="row.start" class="log-row" :data-row="row.number"
        :class="[row.tone, { selected: selected === row.number, folded: fold && wrap && !searching && row.raw.length > 320 && selected !== row.number }]"
        ><span v-for="part in row.parts" :key="part.start" :class="partClasses(part)">{{ part.text }}</span></span></template><template
      v-else><span v-for="part in fragments" :key="part.start" :class="partClasses(part)">{{ part.text }}</span></template></pre>
    <div v-if="markers.length" class="log-rail" role="group" aria-label="本段异常位置" :style="{height: railHeight + 'px', top: railTop + 'px'}">
      <button v-for="marker in markers" :key="marker.number" type="button" :style="{top: marker.top + '%'}"
        :aria-label="'定位本段第 ' + marker.number + ' 行'" :title="'第 ' + marker.number + ' 行 · ' + marker.raw.slice(0,90)"
        @click="locate(marker.number)" />
    </div>
  </div>
</template>

<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import ActionIcon from './ActionIcon.vue';
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { decorateLog, prettyLine } from '../logStructure.js';
import { emptyExecutionLog } from '../executionLabels.js';
import { copyText } from '../clipboard.js';
import { findLogMatches, logFragments, verifiedLogLines } from '../logReading.js';

const props = defineProps({
  record: { type: Object, required: true },
  content: { type: String, default: '' },
  pageStart: Number, offset: [String, Number], logSize: Number,
  historical: Boolean, archived: Boolean, unavailable: Boolean,
  busy: Boolean, complete: Boolean, active: Boolean, paused: Boolean,
  highlights: Array, evidence: Object, structure: Object,
});
defineEmits(['page', 'toggle-pause']);

const output = ref(null);
const wrap = useViewPreference('logs.wrap', true);
const fold = useViewPreference('logs.foldLongLines', false);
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
  props.logSize, props.highlights, props.evidence));
const fragments = computed(() => {
  if (!props.content) {
    const status = props.archived && props.complete ? 'success' : props.record.status;
    return [{ start: 0, text: emptyExecutionLog(status), match: -1 }];
  }
  return logFragments(props.content, lines.value, results.value.ranges);
});

const selected = ref(null), selection = ref(''), railHeight = ref(0);
const rows = computed(() => props.structure ? decorateLog(props.structure.rows, fragments.value) : []);
const longLines = computed(() => rows.value.some(row => row.raw.length > 320));
const activeRow = computed(() => rows.value[selected.value - 1]);
const pretty = computed(() => prettyLine(activeRow.value?.raw));
const activeTrace = computed(() => selected.value == null ? props.structure?.traces.at(-1)
  : props.structure?.traces.find(trace => trace.first < selected.value && trace.last >= selected.value - 1));
const markers = computed(() => {
  // Coalesce nearby errors to keep keyboard navigation and rendering bounded.
  const groups = new Map();
  const limit = Math.max(1, Math.floor(railHeight.value / 14));
  for (const row of rows.value) {
    if (row.tone !== 'error' && !row.parts.some(part => part.clue)) continue;
    const position = (row.number - .5) / rows.value.length;
    const slot = Math.floor(position * limit);
    groups.set(slot, { number: row.number, raw: row.raw, top: 100 * (slot + 0.5) / limit });
  }
  return [...groups.values()];
});
function partClasses(part) {
  return { 'log-time': part.time, 'log-highlight': part.highlight, 'log-evidence': part.clue,
    'log-match': part.match >= 0, 'log-current': part.match === current.value && part.match >= 0 };
}
function readSelection() {
  const range = document.getSelection();
  selection.value = range && !range.isCollapsed && output.value?.contains(range.anchorNode) && output.value.contains(range.focusNode)
    ? range.getRangeAt(0).toString() : '';
}
function moveRow(delta) {
  if (!rows.value.length) return;
  const from = selected.value ?? (delta > 0 ? 0 : rows.value.length + 1);
  locate(Math.max(1, Math.min(from + delta, rows.value.length)));
}
function selectRow(event) {
  if (!document.getSelection()?.isCollapsed) return;
  const number = Number(event.target.closest('[data-row]')?.dataset.row);
  selected.value = number && number !== selected.value ? number : null;
}
async function locate(number) {
  selected.value = number;
  await nextTick();
  const box = output.value;
  const line = box?.querySelector('[data-row="' + number + '"]');
  if (!line) return;
  box.scrollTop += line.getBoundingClientRect().top - box.getBoundingClientRect().top - box.clientHeight / 3;
  box.scrollLeft = 0;
  box.focus({ preventScroll: true });
}
const railTop = ref(0);
function measureRail() {
  if (!output.value) return;
  railTop.value = output.value.offsetTop + 8;
  railHeight.value = Math.max(0, output.value.clientHeight - 16);
}
watch([pretty, activeRow, selection, () => props.historical, wrap, rows], measureRail, {flush: 'post'});
let observer;
onMounted(() => {
  observer = new ResizeObserver(measureRail);
  observer.observe(output.value.parentElement);
  observer.observe(output.value);
  document.addEventListener('selectionchange', readSelection);
});
onUnmounted(() => {
  observer?.disconnect();
  document.removeEventListener('selectionchange', readSelection);
});
watch(() => props.pageStart, () => { selected.value = null; });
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
    selected.value = null;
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
async function copy(text) {
  if (!text) return;
  const ok = await copyText(text);
  window.clearTimeout(copyTimer);
  copyLabel.value = ok ? '已复制' : '复制失败';
  copyTimer = window.setTimeout(() => { copyLabel.value = '复制本段'; }, 1800);
}
onUnmounted(() => window.clearTimeout(copyTimer));

defineExpose({
  locate,
  focusEvidence() {
    query.value = '';
    clues.value = false;
    if (props.historical && output.value) output.value.scrollTo(0, 0);
    output.value?.focus();
  },
});
</script>

<style scoped>
.execution-log-panel { container-type: inline-size; position: relative; }
.line-tools { display: flex; gap: 4px 8px; align-items: center; flex-wrap: wrap; font-size: 12px; color: var(--muted); min-height: var(--compact-height); }
.json-preview { margin: 0; padding: 10px; white-space: pre-wrap; overflow-wrap: anywhere; overflow: auto; max-height: 130px; border-left: 2px solid var(--brand); background: var(--panel-soft); font: 12px/1.6 var(--mono); }
.log-row { display: block; position: relative; min-height: 1.7em; padding-left: 5.5ch; }
.log-row::before {
  position: absolute; left: 0; top: 0; content: attr(data-row); width: 4ch;
  text-align: right; color: var(--muted); font-weight: 400; user-select: none;
}
.log-row:hover { background: var(--row-hover); cursor: text; }
.log-row.selected { background: var(--accent-soft); box-shadow: inset 2px 0 var(--brand); }
.log-row.folded { max-height: 5.1em; overflow: hidden; cursor: pointer; mask-image: linear-gradient(black 62%, transparent); }
.log-row.error { color: var(--danger); }
.log-row.warning, .log-row.trace { color: var(--warning-ink); }
.log-row.frame { color: var(--brand-strong); }
.log-row.info { color: var(--success); }
.log-time { color: var(--muted); }
.execution-output.marked { padding-right: 20px; }
.log-rail { position: absolute; right: 16px; width: 8px; background: color-mix(in srgb, var(--line) 56%, transparent); border-radius: 8px; }
.log-rail button { position: absolute; left: -3px; width: 14px; height: 14px; transform: translateY(-50%); padding: 0; border: 0; background: transparent; }
.log-rail button::before { content: ''; display: block; height: 4px; background: var(--danger); border-radius: 3px; }
.log-rail button:hover::before { height: 8px; }
.log-toolbar, .log-paging, .log-actions, .log-search { display: flex; align-items: center; min-width: 0; gap: 6px; }
.log-toolbar, .log-actions, .log-paging { flex-wrap: wrap; }
.log-toolbar { gap: 8px; }
.log-toolbar .btn, .log-paging .btn { min-height: 34px; font-size: 12px; line-height: 1.4; padding: 6px 10px; }
.log-actions { margin-left: auto; }
.log-toolbar svg { width: 16px; height: 16px; flex: none; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.log-search {
  flex: 1 1 260px; max-width: 400px; gap: 2px; padding: 0 3px 0 9px; border: 1px solid var(--line-strong);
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
.log-highlight { color: var(--danger); }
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
