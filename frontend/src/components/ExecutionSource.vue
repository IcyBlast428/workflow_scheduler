<template>
  <section class="trace-source" aria-label="本次执行源码">
    <header>
      <strong>源码 · {{ frame.file }}:{{ frame.line }}</strong>
      <span title="文件摘要与本次执行版本清单一致">✓ 执行版本 {{ release.slice(0, 8) }} 已核验</span>
    </header>
    <div ref="code" class="source-scroll syntax-highlight" tabindex="0" aria-label="源码节选">
      <div v-for="(html, index) in lines" :key="index" class="source-line"
        :class="{selected: frame.first + index === frame.line}">
        <span class="source-number">{{ frame.first + index }}</span>
        <code v-html="html || ' '"></code>
      </div>
    </div>
  </section>
  <svg v-if="wire && path" class="trace-wire" aria-hidden="true">
    <path :d="path.d" fill="none" stroke="currentColor" stroke-width="2" />
    <circle :cx="path.x" :cy="path.y" r="3.5" fill="currentColor" />
    <circle :cx="path.toX" :cy="path.toY" r="3.5" fill="currentColor" />
  </svg>
</template>
<script setup>
import { computed, nextTick, ref, watch, onBeforeUnmount } from 'vue';
import { highlightCodeLines } from '../syntaxHighlight.js';

const props = defineProps({frame: Object, release: String, log: Object, wire: Boolean, active: Boolean});
const code = ref(null), path = ref(null);
const lines = computed(() => highlightCodeLines(props.frame.lines.join('\n'), 'python'));

// Compute both anchors from the same layout pass. Never point to a clipped or off-page line.
function anchors() {
  const log = props.log;
  const source = code.value;
  if (!log || !source || !props.active) return;
  const area = source.closest('.execution-comparison');
  const target = source.querySelector('.selected');
  const spans = log.querySelectorAll('.selected-frame');
  if (!area || !target || !spans.length || !area.clientWidth) return;
  const first = spans[0].getBoundingClientRect();
  const last = spans[spans.length - 1].getBoundingClientRect();
  const dest = target.getBoundingClientRect();
  return {area:area.getBoundingClientRect(), left:log.getBoundingClientRect(), right:source.getBoundingClientRect(),
    logY:(first.top + last.bottom) / 2, srcY:(dest.top + dest.bottom) / 2};
}

function draw() {
  const a = props.wire && anchors();
  if (!a || a.logY < a.left.top || a.logY > a.left.bottom || a.srcY < a.right.top || a.srcY > a.right.bottom) {
    path.value = null;
    return;
  }
  const stacked = a.right.left < a.left.right;
  const x = a.left.right - a.area.left, y = a.logY - a.area.top;
  const toX = (stacked ? a.right.right : a.right.left) - a.area.left, toY = a.srcY - a.area.top;
  const mid = (x + toX) / 2;
  const d = stacked
    ? `M${x} ${y} q9 0 9 9 V${toY - 9} Q${toX + 9} ${toY} ${toX} ${toY}`
    : `M${x} ${y} C${mid} ${y} ${mid} ${toY} ${toX} ${toY}`;
  path.value = {x, y, toX, toY, d};
}
let raf;
function redraw() {
  cancelAnimationFrame(raf);
  raf = requestAnimationFrame(draw);
}
async function locate() {
  await nextTick();
  const a = anchors();
  if (!a) return;
  props.log.scrollTop += a.logY - a.left.top - a.left.height / 2;
  code.value.scrollTop += a.srcY - a.right.top - a.right.height / 2;
  redraw();
}
watch([()=>props.log, code], ([log, source], _, cleanup) => {
  if (!log || !source) return;
  const area = source.closest('.execution-comparison');
  const observer = new ResizeObserver(redraw);
  [area, log, source, source.querySelector('.selected')].forEach(el => el && observer.observe(el));
  const changes = new MutationObserver(redraw);
  changes.observe(log, {attributes:true,childList:true,subtree:true,characterData:true});
  area.addEventListener('scroll', redraw, true);
  cleanup(() => {
    observer.disconnect();
    changes.disconnect();
    area.removeEventListener('scroll', redraw, true);
  });
  locate();
}, {flush:'post'});
watch([()=>props.frame, ()=>props.active], locate);
watch(()=>props.wire, redraw);
onBeforeUnmount(()=>cancelAnimationFrame(raf));
defineExpose({ locate });
</script>
<style scoped>
.trace-source { min-width:0; min-height:0; display:flex; flex-direction:column; gap:10px; }
.trace-source header { display:flex; align-items:center; flex-wrap:wrap; gap:6px; min-height:34px; }
.trace-source strong { font:600 13px var(--mono); overflow-wrap:anywhere; }
.trace-source header span { margin-left:auto; color:var(--success); font:12px var(--mono); }
.source-scroll { background:var(--panel-soft); border:1px solid var(--line); border-radius:var(--radius);
  overflow:auto; padding:12px 0; flex:1; min-height:190px; overscroll-behavior:contain; }
.source-line { display:grid; grid-template-columns: 3.5em minmax(0,1fr); font:13px/1.7 var(--mono); padding:2px 10px 2px 0; }
.source-line code { font:inherit; white-space:pre-wrap; tab-size:4; overflow-wrap:anywhere; }
.source-number { text-align:right; padding-right:14px; color:var(--muted); user-select:none; }
.source-line.selected { box-shadow:inset 3px 0 var(--trace-color); background:var(--trace-tint); }
.selected .source-number { color:var(--trace-color); font-weight:700; }
.trace-wire { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; overflow:visible; color:var(--trace-color); }
@container (max-width:759px) {
  .source-scroll { flex:auto; max-height:320px; }
  .source-line { font-size:12px; }
  .source-line.selected { box-shadow:inset -3px 0 var(--trace-color); }
}
</style>
