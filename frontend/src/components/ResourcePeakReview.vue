<template>
  <section class="surface-card dashboard-resources" aria-labelledby="dashboard-resources-heading">
    <header class="resource-head">
      <div class="resource-title">
        <h2 id="dashboard-resources-heading">资源使用</h2>
        <span v-if="samples.length" class="resource-period muted">
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <circle cx="8" cy="8" r="6.25" /><path d="M8 4.5V8l2.5 1.5" />
          </svg>
          最近 1 小时
        </span>
      </div>
      <span v-if="samples.length" class="resource-hint muted" :id="chartId + '-hint'">在曲线上选点，查看当时运行的任务</span>
    </header>
    <p v-if="metrics.warning" class="resource-note muted" role="status">{{ metrics.warning }}</p>
    <div class="resource-timeline" :class="{ 'no-history': !samples.length }">
      <div v-for="plot in plots" :key="plot.key" class="resource-chart" :class="plot.key">
        <div class="resource-chart-head">
          <dl class="resource-current" :aria-label="'当前' + plot.label + '使用率'">
            <dt>{{ plot.label.trim() }}</dt>
            <dd>{{ percent(metrics[plot.current]) }}</dd>
          </dl>
          <button v-if="samples.length" type="button" class="resource-peak" :aria-label="plot.label + '峰值'"
            :aria-pressed="activeMetric === plot.key && isPeak" :disabled="!peaks[plot.key]" @click="selectPeak(plot.key)">
            <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M1 12.5 5 6.8l2 2.6L10.5 3 15 12.5Z" /></svg>
            <span>峰值</span>
            <strong>{{ percent(peaks[plot.key]?.[plot.key]) }}</strong>
          </button>
        </div>
        <div v-if="samples.length" class="resource-chart-body">
          <div class="resource-scale muted" aria-hidden="true">
            <span v-for="value in [100, 50, 0]" :key="value" :style="{ top: plotY(value) + '%' }">{{ value }}%</span>
          </div>
          <div v-if="series[plot.key].length" class="resource-plot" role="slider" tabindex="0"
            :aria-label="plot.label + '曲线'" :aria-describedby="chartId + '-hint'" aria-valuemin="0" :aria-valuemax="series[plot.key].length - 1"
            :aria-valuenow="selectedIndex(plot.key)" :aria-valuetext="sampleLabel(series[plot.key][selectedIndex(plot.key)], plot.key)"
            @pointermove="preview($event, plot.key)" @pointerleave="hover = null"
            @click="hover = null; selectPointer($event, plot.key)" @keydown="hover = null; selectKey($event, plot.key)">
            <svg viewBox="0 0 600 100" preserveAspectRatio="none" aria-hidden="true">
              <defs>
                <linearGradient :id="chartId + '-' + plot.key" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" :y2="plotY(0)">
                  <stop offset="0" stop-color="currentColor" stop-opacity=".26" />
                  <stop offset="1" stop-color="currentColor" stop-opacity=".035" />
                </linearGradient>
              </defs>
              <path v-for="value in [100, 75, 50, 25, 0]" :key="value" class="plot-guide" :d="'M0 ' + plotY(value) + ' H600'" />
              <path class="plot-area" :fill="'url(#' + chartId + '-' + plot.key + ')'" :d="paths[plot.key].area" />
              <path class="plot-line" :d="paths[plot.key].line" />
            </svg>
            <span v-if="isSurge" class="surge-window" :style="surgeWindow" aria-hidden="true"></span>
            <span v-for="surge in surgesByMetric[plot.key]" :key="surge.time" class="surge-marker"
              :style="{ left: position(surge.at) + '%', top: plotY(surge.after) + '%' }" aria-hidden="true"></span>
            <span v-if="peaks[plot.key]" class="peak-flag" aria-hidden="true"
              :class="{ right: position(peaks[plot.key].at) > 55 }"
              :style="{ left: position(peaks[plot.key].at) + '%', top: plotY(peaks[plot.key][plot.key]) + '%' }">
              {{ percent(peaks[plot.key][plot.key]) }}
            </span>
            <span v-if="cursor" class="plot-cursor" :style="{ left: position(cursor.at) + '%' }" aria-hidden="true"></span>
            <span v-if="cursor?.[plot.key] != null" class="plot-point"
              :style="{ left: position(cursor.at) + '%', top: plotY(cursor[plot.key]) + '%' }" aria-hidden="true"></span>
            <span v-if="hover" class="plot-value" :class="{ right: position(hover.at) > 50 }" aria-hidden="true"
              :style="{ left: position(hover.at) + '%' }">
              {{ displayDateTime(hover.time).slice(11) }} · {{ percent(hover[plot.key]) }}
            </span>
          </div>
          <div v-else class="resource-plot resource-plot-empty muted">暂无采样</div>
        </div>
      </div>
      <div v-if="samples.length" class="resource-axis resource-aligned muted" aria-hidden="true">
        <span v-for="tick in ticks" :key="tick.at" :style="{ left: position(tick.at) + '%' }">{{ tick.label }}</span>
      </div>
    </div>
    <template v-if="samples.length">
      <section v-if="surges.length" class="resource-surges" aria-labelledby="resource-surges-heading">
        <div class="surge-head">
          <h3 id="resource-surges-heading">资源突增</h3>
          <button v-if="surges.length > surgeLimit" type="button" class="surge-toggle"
            :aria-controls="chartId + '-surges'" :aria-expanded="expanded" @click="expanded = !expanded">
            {{ expanded ? '收起' : '展开全部 ' + surges.length + ' 条' }}
            <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" /></svg>
          </button>
        </div>
        <div class="surge-choices" :id="chartId + '-surges'">
          <button v-for="surge in visibleSurges" :key="surge.metric + surge.time" type="button" class="surge-choice" :class="surge.metric"
            :aria-pressed="isSelectedSurge(surge)" @click="selectSurge(surge)">
            <span class="surge-metric">{{ surgeLabel(surge.metric) }}</span>
            <span class="muted">{{ clockTime(surge.time) }}</span>
            <strong>+{{ Math.round((surge.after - surge.before) * 10) / 10 }} 个百分点</strong>
          </button>
        </div>
      </section>
      <section v-if="selected" class="resource-results" aria-labelledby="resource-peak-heading">
        <div class="resource-selection">
          <h3 id="resource-peak-heading">{{ isSurge ? '突增时运行' : isPeak ? '峰值时运行' : '选中时运行' }}</h3>
          <span v-if="isSurge" class="muted">
            {{ displayDateTime(selected.from) }} – {{ clockTime(selected.time) }}
            · {{ surgeLabel(selected.metric) }} {{ percent(selected.before) }} → {{ percent(selected.after) }}
          </span>
          <span v-else class="muted">{{ displayDateTime(selected.time) }} · CPU {{ percent(selected.cpu) }} · 内存 {{ percent(selected.memory) }}</span>
        </div>
        <p v-if="loading" class="resource-note muted" role="status">正在查找当时运行的任务…</p>
        <div v-else-if="error" class="resource-selection">
          <p class="resource-note" role="alert">{{ error }}</p>
          <button class="btn" type="button" @click="retry++">重试</button>
        </div>
        <ul v-else-if="runs.length" class="resource-runs">
          <li v-for="run in runs" :key="run.run_id" class="resource-run">
            <div class="run-caption">
              <button class="resource-task" type="button" @click="$emit('execution', run.run_id, run.history || null)">{{ run.task_name }}</button>
              <span class="run-time">{{ runLabel(run) }}</span>
              <span v-if="isSurge" :class="['run-timing', { 'recent-start': recentStart(run) }]">{{ startLabel(run) }}</span>
            </div>
            <div class="run-track resource-aligned" aria-hidden="true">
              <span v-if="isSurge" class="surge-window" :style="surgeWindow" aria-hidden="true"></span>
              <span class="plot-cursor" :style="{ left: position(selected.at) + '%' }" aria-hidden="true"></span>
              <span class="run-bar" :style="runBar(run)" aria-hidden="true"></span>
            </div>
          </li>
        </ul>
        <p v-else class="resource-note muted">{{ isSurge ? '突增期间没有任务在运行。' : '该时刻没有任务在运行。' }}</p>
        <p v-if="truncated" class="resource-note muted">仅显示最近启动的任务。</p>
      </section>
    </template>
    <p v-else-if="loaded && !metrics.warning" class="resource-note muted">暂无资源采样。</p>
  </section>
</template>

<script setup>
import { computed, ref, useId, watch } from 'vue';
import { api } from '../api.js';
import { displayDateTime, timestamp } from '../timebase.js';

const props = defineProps({ metrics: { type: Object, required: true }, loaded: Boolean });
defineEmits(['execution']);

const chartId = useId();
const plots = [
  { key: 'cpu', label: 'CPU ', current: 'current' },
  { key: 'memory', label: '内存', current: 'current_memory' },
];
const surgeLimit = 3;
const expanded = ref(false);
const metric = ref('cpu');
const point = ref(null);
const hover = ref(null);
const cursor = computed(() => hover.value || selected.value);
const useLatestSurge = ref(true);
const runs = ref([]);
const truncated = ref(false);
const loading = ref(false);
const error = ref('');
const retry = ref(0);

function percent(value) {
  return value == null || !Number.isFinite(Number(value)) ? '—' : Number(value).toFixed(1) + '%';
}

const samples = computed(() => (props.metrics.samples || []).map(sample => ({ ...sample, at: timestamp(sample.time) }))
  .filter(sample => Number.isFinite(sample.at)).sort((left, right) => left.at - right.at));
const start = computed(() => samples.value[0]?.at);
const end = computed(() => samples.value.at(-1)?.at);
const surges = computed(() => (props.metrics.surges || []).map(surge => ({
  ...surge, at: timestamp(surge.time), fromAt: timestamp(surge.from),
})).filter(surge => surge.at >= start.value && surge.at <= end.value && surge.fromAt < surge.at));
const surgesByMetric = computed(() => Object.fromEntries(plots.map(({ key }) => [
  key, surges.value.filter(surge => surge.metric === key),
])));
const series = computed(() => Object.fromEntries(plots.map(({ key }) => [
  key, samples.value.filter(sample => sample[key] != null && Number.isFinite(sample[key])),
])));
const peaks = computed(() => Object.fromEntries(plots.map(({ key }) => [
  key, series.value[key].reduce((peak, sample) => !peak || sample[key] > peak[key] ? sample : peak, null),
])));
const activeMetric = computed(() => peaks.value[metric.value] ? metric.value : 'memory');
const selected = computed(() => {
  if (point.value && point.value.at >= start.value && point.value.at <= end.value) return point.value;
  if (useLatestSurge.value && surges.value.length) return surges.value[0];
  return peaks.value[activeMetric.value];
});
const isSurge = computed(() => Boolean(selected.value?.from));
const isPeak = computed(() => !isSurge.value && Boolean(selected.value) && selected.value.at === peaks.value[activeMetric.value]?.at);
function isSelectedSurge(surge) {
  return isSurge.value && selected.value.metric === surge.metric && selected.value.time === surge.time;
}
const visibleSurges = computed(() => {
  const all = surges.value;
  if (expanded.value || all.length <= surgeLimit) return all;
  // Keep a manually selected older surge visible when collapsing or receiving new samples.
  const index = all.findIndex(isSelectedSurge);
  if (index >= surgeLimit) return [...all.slice(0, surgeLimit - 1), all[index]];
  return all.slice(0, surgeLimit);
});
const surgeWindow = computed(() => {
  if (!isSurge.value) return {};
  const left = position(selected.value.fromAt);
  return { left: left + '%', width: (position(selected.value.at) - left) + '%' };
});

function position(at) {
  const window = end.value - start.value;
  return window > 0 ? Math.max(0, Math.min(100, (at - start.value) / window * 100)) : 50;
}
function plotY(value) {
  return 94 - value * 0.88;
}

const paths = computed(() => Object.fromEntries(plots.map(({ key }) => {
  let line = '', area = '', segment = '', firstX;
  function closeSegment() {
    if (!segment) return;
    // Close each fill independently. The round line cap also draws isolated samples.
    line += segment + 'h0';
    area += segment + 'V' + plotY(0) + 'H' + firstX + 'Z';
    segment = '';
  }
  for (const sample of samples.value) {
    const valid = Number.isFinite(sample[key]);
    if (sample.gap_before || !valid) closeSegment();
    if (!valid) continue;
    const x = position(sample.at) * 6;
    if (!segment) firstX = x;
    segment += (segment ? 'L' : 'M') + x + ' ' + plotY(sample[key]);
  }
  closeSegment();
  return [key, { line, area }];
})));

function nearest(list, at) {
  let closest = 0;
  for (let i = 1; i < list.length; i++) {
    if (Math.abs(list[i].at - at) < Math.abs(list[closest].at - at)) closest = i;
  }
  return closest;
}
function selectedIndex(key) {
  return nearest(series.value[key], selected.value?.at);
}
function sampleLabel(sample, key) {
  return displayDateTime(sample.time) + ' · ' + percent(sample[key]);
}
function selectPeak(key) {
  useLatestSurge.value = false;
  metric.value = key;
  point.value = null;
}
function selectSurge(surge) {
  useLatestSurge.value = false;
  metric.value = surge.metric;
  point.value = surge;
}
function selectPoint(key, index) {
  const sample = series.value[key][index];
  const surge = surgesByMetric.value[key].find(item => item.time === sample.time);
  if (surge) {
    selectSurge(surge);
    return;
  }
  useLatestSurge.value = false;
  metric.value = key;
  point.value = sample;
}
function pointerIndex(event, key) {
  const bounds = event.currentTarget.getBoundingClientRect();
  const at = start.value + (event.clientX - bounds.left) / bounds.width * (end.value - start.value);
  return nearest(series.value[key], at);
}
function preview(event, key) {
  if (event.pointerType === 'mouse') hover.value = series.value[key][pointerIndex(event, key)];
}
function selectPointer(event, key) {
  selectPoint(key, pointerIndex(event, key));
}
watch(samples, () => { hover.value = null; });
function selectKey(event, key) {
  const last = series.value[key].length - 1;
  const index = selectedIndex(key);
  const target = { ArrowLeft: index - 1, ArrowDown: index - 1, ArrowRight: index + 1, ArrowUp: index + 1, Home: 0, End: last }[event.key];
  if (target == null) return;
  event.preventDefault();
  selectPoint(key, Math.max(0, Math.min(last, target)));
}
function clockTime(time) {
  return displayDateTime(time).slice(11, 19);
}
const ticks = computed(() => {
  const span = end.value - start.value;
  if (!span) return [{ at: start.value, label: clockTime(samples.value[0].time) }];
  const intervals = span >= 300000 ? 4 : span >= 2000 ? 2 : 1;
  return Array.from({ length: intervals + 1 }, (_, i) => {
    const at = start.value + span * i / intervals;
    return { at, label: clockTime(new Date(at).toISOString()).slice(0, intervals === 4 ? 5 : 8) };
  });
});
function surgeLabel(key) {
  return plots.find(plot => plot.key === key)?.label.trim() || '';
}
function runLabel(run) {
  return clockTime(run.start_time) + ' – ' + (run.end_time ? clockTime(run.end_time) : '运行中');
}
function recentStart(run) {
  return timestamp(run.start_time) >= selected.value.fromAt - 30000;
}
function startLabel(run) {
  if (timestamp(run.start_time) >= selected.value.fromAt) return '突增期间启动';
  return recentStart(run) ? '突增前刚启动' : '此前已在运行';
}
function runBar(run) {
  const left = position(timestamp(run.start_time));
  const right = run.end_time ? position(timestamp(run.end_time)) : 100;
  return { left: left + '%', width: Math.max(0, right - left) + '%' };
}

watch([() => selected.value?.time, () => selected.value?.from, retry], async ([time, from], _, onCleanup) => {
  runs.value = [];
  truncated.value = false;
  error.value = '';
  loading.value = Boolean(time);
  if (!time) return;
  const controller = new AbortController();
  onCleanup(() => controller.abort());
  try {
    const result = await api.resourcePeak(time, from, controller.signal);
    if (controller.signal.aborted) return;
    runs.value = result.items || [];
    truncated.value = Boolean(result.truncated);
  } catch (failure) {
    if (!controller.signal.aborted) error.value = failure.message || '无法读取当时运行的任务。';
  } finally {
    if (!controller.signal.aborted) loading.value = false;
  }
}, { immediate: true });
</script>

<style scoped>
.dashboard-resources {
  --scale-width: 34px;
  --scale-gap: 10px;
  --cpu-line: var(--chart-gold);
  --cpu-text: var(--brand);
  --memory-line: var(--chart-green);
  --memory-text: var(--success);
  container: resources / inline-size;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  min-width: 0;
  padding: var(--panel-padding);
  font-variant-numeric: tabular-nums;
}
.cpu { --curve-color: var(--cpu-line); --curve-text: var(--cpu-text); }
.memory { --curve-color: var(--memory-line); --curve-text: var(--memory-text); }
.resource-head, .resource-title, .resource-chart-head, .resource-selection, .surge-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 12px;
}
.resource-head, .resource-chart-head, .surge-head { justify-content: space-between; }
.resource-head h2, .resource-selection h3, .resource-surges h3 {
  margin: 0; color: var(--ink); font-size: 14px; font-weight: 600;
}
.resource-head h2 { font-size: 16px; }
.resource-head .muted, .resource-selection .muted, .resource-note { font-size: 12px; }
.resource-period, .resource-peak, .surge-toggle {
  display: inline-flex; gap: 5px; align-items: center; white-space: nowrap;
}
.resource-period svg, .resource-peak svg, .surge-toggle svg {
  width: 15px; height: 15px; stroke: currentColor; fill: none;
  stroke-width: 1.4; stroke-linecap: round; stroke-linejoin: round;
}
.resource-timeline, .resource-chart, .resource-runs, .resource-results, .resource-surges {
  display: grid; min-width: 0; gap: 8px;
}
.resource-chart + .resource-chart { margin-top: 4px; }
.no-history { display: flex; flex-wrap: wrap; gap: 12px 28px; }
.no-history .resource-chart { margin: 0; }
.resource-current, .resource-current dt, .surge-metric {
  display: inline-flex; align-items: center; gap: 8px; margin: 0; font-weight: 600;
}
.resource-current dt::before, .surge-metric::before {
  content: ''; width: 9px; height: 9px; border-radius: 50%; background: var(--curve-color);
}
.resource-current dd { margin: 0; font-size: 18px; color: var(--ink); }
.resource-peak, .surge-choice {
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--panel);
  color: var(--ink);
  font-size: 12px;
}
.resource-peak { min-height: 32px; padding: 4px 10px; color: var(--muted); }
.resource-peak svg, .resource-peak strong, .surge-choice strong { color: var(--curve-text); }
.resource-peak strong, .surge-choice strong { font-size: 13px; font-weight: 600; }
.resource-peak[aria-pressed='true'], .surge-choice[aria-pressed='true'] {
  border-color: color-mix(in srgb, var(--curve-color) 60%, var(--line));
  background: color-mix(in srgb, var(--curve-color) 9%, var(--panel));
}
.resource-peak:enabled:hover, .surge-choice:hover { border-color: var(--curve-color); }
.resource-chart-body {
  display: grid; grid-template-columns: var(--scale-width) minmax(0, 1fr); gap: var(--scale-gap);
}
.resource-scale, .resource-axis { position: relative; font-size: 11px; }
.resource-scale span { position: absolute; inset-inline-end: 0; transform: translateY(-50%); }
.resource-aligned { margin-inline-start: calc(var(--scale-width) + var(--scale-gap)); }
.resource-plot {
  position: relative; height: clamp(150px, 18vh, 184px); min-width: 0; cursor: crosshair;
}
.resource-plot:focus-visible { outline: 2px solid var(--curve-color); outline-offset: 2px; }
.resource-plot svg { display: block; width: 100%; height: 100%; color: var(--curve-color); }
.plot-line, .plot-guide { fill: none; vector-effect: non-scaling-stroke; }
.plot-line { stroke: currentColor; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
.plot-guide { stroke: var(--line); stroke-width: 1; stroke-dasharray: 4 5; }
.surge-window, .surge-marker, .plot-cursor, .plot-point { position: absolute; pointer-events: none; }
.surge-window {
  inset-block: 6%; min-width: 3px; background: var(--muted); opacity: .12;
}
.surge-marker, .plot-point {
  width: 8px; height: 8px; border-radius: 50%; box-shadow: 0 0 0 1.5px var(--panel);
  background: var(--curve-color); transform: translate(-50%, -50%);
}
.plot-cursor { inset-block: 6%; border-left: 1px dashed var(--muted); opacity: .75; z-index: 1; }
.peak-flag, .plot-value {
  position: absolute; z-index: 2; pointer-events: none; white-space: nowrap; font-size: 11px;
  border: 1px solid var(--line); border-radius: 5px; padding: 2px 6px; background: var(--panel);
  color: var(--curve-text); transform: translate(9px, -50%);
}
.right { transform: translate(calc(-100% - 9px), -50%); }
.plot-value { top: 23%; font-size: 12px; box-shadow: var(--panel-shadow); z-index: 3; }
.resource-plot:has(.plot-value) .peak-flag { visibility: hidden; }
@media (prefers-reduced-motion: no-preference) {
  .resource-plot svg { animation: plot-in 320ms var(--ease-out); }
  @keyframes plot-in { from { opacity: .25; } }
}
.plot-point {
  width: 10px; height: 10px; z-index: 2;
  box-shadow: 0 0 0 2px var(--panel), 0 0 0 6px color-mix(in srgb, var(--curve-color) 18%, transparent);
}
.resource-plot-empty { display: grid; place-items: center; font-size: 12px; cursor: default; }
.resource-axis { height: 17px; margin-top: -4px; }
.resource-axis span { position: absolute; transform: translateX(-50%); }
.resource-axis span:first-child:not(:only-child) { transform: none; }
.resource-axis span:last-child:not(:only-child) { transform: translateX(-100%); }

.resource-surges, .resource-results { border-top: 1px solid var(--line); padding-top: 12px; }
.surge-toggle {
  padding: 3px 0; border: none; background: transparent; color: var(--muted); font-size: 12px;
}
.surge-toggle:hover { color: var(--ink); }
.surge-toggle[aria-expanded='true'] svg { transform: rotate(180deg); }
.surge-choices { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.surge-choice {
  display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; padding: 8px 12px;
  min-width: 0; min-height: 40px;
}
.surge-metric { gap: 6px; }
.surge-metric::before { width: 7px; height: 7px; }
.surge-choice strong { margin-inline-start: auto; }
.resource-note { margin: 0; overflow-wrap: anywhere; }
.resource-note[role='alert'] { color: var(--danger); }
.resource-runs { padding: 0; margin: 0; list-style: none; }
.resource-run { display: grid; gap: 4px; }
.run-caption { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 10px; font-size: 12px; }
.resource-task {
  min-width: 0; padding: 3px 0; margin: 0; border: 0; background: transparent; color: var(--brand);
  text-align: left; overflow-wrap: anywhere; font-weight: 600; font-size: 13px;
}
.resource-task:hover { text-decoration: underline; text-underline-offset: 3px; }
.run-track {
  position: relative; min-width: 0; height: 8px; overflow: hidden;
  border-radius: 3px; background: var(--panel-soft);
}
.run-bar {
  position: absolute; inset-block: 0; min-width: 2px;
  border-radius: inherit; background: var(--brand); opacity: .7;
}
.run-time, .run-timing { color: var(--muted); }
.run-timing.recent-start { color: var(--warning-ink); font-weight: 600; }

@container resources (max-width: 740px) {
  .surge-choices { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@container resources (max-width: 490px) {
  .resource-title { flex: 1 0 100%; justify-content: space-between; }
  .resource-selection { align-items: start; flex-direction: column; }
  .resource-axis span:nth-child(2):nth-last-child(4),
  .resource-axis span:nth-child(4):nth-last-child(2) { display: none; }
  .surge-choices { grid-template-columns: minmax(0, 1fr); }
  .surge-toggle { min-height: 34px; }
  .resource-peak { min-height: 34px; }
}
@media (max-width: 640px) {
  .dashboard-resources { --scale-gap: 6px; gap: 12px; }
  .resource-plot { height: 128px; }
}
</style>
