<template>
  <section class="dashboard-resources" :class="node ? 'node-trend' : 'surface-card'"
    :aria-label="node ? nodeLabel + ' 资源趋势' : '资源使用'">
    <header v-if="!node" class="resource-head">
      <div>
        <h2>资源使用</h2>
        <span v-if="samples.length" class="muted">最近 1 小时</span>
      </div>
      <dl class="resource-current" aria-label="当前资源使用率">
        <div><dt>CPU</dt><dd>{{ percent(metrics.current) }}</dd></div>
        <div><dt>内存</dt><dd>{{ percent(metrics.current_memory) }}</dd></div>
      </dl>
    </header>
    <p v-if="metrics.warning" class="resource-note muted" role="status">{{ metrics.warning }}</p>
    <template v-if="samples.length">
      <div class="resource-timeline">
        <div v-for="plot in charts" :key="plot.key" class="resource-chart" :class="plot.key">
          <div class="resource-chart-head">
            <h3>{{ node ? '近 1 小时' : plot.label.trim() }}</h3>
            <div class="peak-actions">
              <button v-for="line in plot.lines" :key="line.key" type="button" class="btn resource-peak" :class="line.key"
                :aria-label="line.label + '峰值'" :title="line.label + '峰值 ' + percent(peaks[line.key]?.[line.key])"
                :aria-pressed="activeMetric === line.key && isPeak" :disabled="!peaks[line.key]" @click="selectPeak(line.key)">
                <template v-if="node"><i class="line-key" aria-hidden="true"></i>{{ line.label.trim() }}峰值</template>
                <template v-else><span>峰值</span><strong>{{ percent(peaks[line.key]?.[line.key]) }}</strong></template>
              </button>
            </div>
          </div>
          <div class="resource-chart-body">
            <div class="resource-scale muted" aria-hidden="true">
              <span v-for="value in [100, 50, 0]" :key="value" :style="{ top: plotY(value) + '%' }">{{ value }}%</span>
            </div>
            <div v-if="series[plot.key].length" class="resource-plot" role="slider" tabindex="0"
              :aria-label="plot.label + '曲线'" aria-valuemin="0" :aria-valuemax="series[plot.key].length - 1"
              :aria-valuenow="selectedIndex(plot.key)" :aria-valuetext="sampleLabel(series[plot.key][selectedIndex(plot.key)], plot.key)"
              @click="selectPointer($event, plot.key)" @keydown="selectKey($event, plot.key)">
              <svg viewBox="0 0 600 100" preserveAspectRatio="none" aria-hidden="true">
                <path v-for="value in [100, 75, 50, 25, 0]" :key="value" class="plot-guide" :d="'M0 ' + plotY(value) + ' H600'" />
                <path v-for="line in plot.lines" :key="line.key" :d="paths[line.key]" class="plot-line" :class="line.key" />
              </svg>
              <span v-if="isSurge" class="surge-window" :style="surgeWindow" aria-hidden="true"></span>
              <span v-if="selected" class="plot-cursor" :style="{ left: position(selected.at) + '%' }" aria-hidden="true"></span>
              <template v-for="line in plot.lines" :key="line.key">
                <span v-for="surge in surgesByMetric[line.key]" :key="surge.time" class="surge-marker"
                  :style="{ left: position(surge.at) + '%', top: plotY(surge.after) + '%' }" aria-hidden="true"></span>
                <span v-if="selected?.[line.key] != null" class="plot-point" :class="line.key"
                  :style="{ left: position(selected.at) + '%', top: plotY(selected[line.key]) + '%' }" aria-hidden="true"></span>
              </template>
            </div>
            <div v-else class="resource-plot resource-plot-empty muted">暂无采样</div>
          </div>
        </div>
        <div class="resource-axis resource-aligned muted" :class="{ 'single-sample': start === end }" aria-hidden="true">
          <span>{{ axisTime(start) }}</span>
          <span v-if="start < end">{{ axisTime(end) }}</span>
        </div>
      </div>
      <section v-if="surges.length" class="resource-surges" aria-label="资源突增">
        <h3>资源突增</h3>
        <div class="surge-choices">
          <button v-for="surge in surges" :key="surge.metric + surge.time" type="button" class="btn surge-choice"
            :aria-pressed="isSurge && selected.metric === surge.metric && selected.time === surge.time" @click="selectSurge(surge)">
            <span>{{ surgeLabel(surge.metric) }} {{ clockTime(surge.time) }}</span>
            <strong>+{{ Math.round((surge.after - surge.before) * 10) / 10 }} 个百分点</strong>
          </button>
        </div>
      </section>
      <section v-if="selected" class="resource-results" aria-label="关联执行">
        <div class="resource-selection">
          <h3>{{ isSurge ? '突增时运行' : isPeak ? '峰值时运行' : '选中时运行' }}</h3>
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
import { computed, ref, watch } from 'vue';
import { api } from '../api.js';
import { displayDateTime, timestamp } from '../timebase.js';

const props = defineProps({
  metrics: { type: Object, required: true }, loaded: Boolean, node: String, nodeLabel: String, windowEnd: String,
});
defineEmits(['execution']);

const plots = [{ key: 'cpu', label: 'CPU ' }, { key: 'memory', label: '内存' }];
const charts = computed(() => props.node ? [{ key: 'combined', label: '资源趋势', lines: plots }]
  : plots.map(plot => ({ ...plot, lines: [plot] })));
const metric = ref('cpu');
const point = ref(null);
const useLatestSurge = ref(true);
const inspected = ref(false);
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
const windowEnd = computed(() => timestamp(props.windowEnd));
const end = computed(() => Number.isFinite(windowEnd.value) ? windowEnd.value : samples.value.at(-1)?.at);
const start = computed(() => Number.isFinite(windowEnd.value) ? windowEnd.value - 3600000 : samples.value[0]?.at);
const surges = computed(() => (props.metrics.surges || []).map(surge => ({
  ...surge, at: timestamp(surge.time), fromAt: timestamp(surge.from),
})).filter(surge => surge.at >= start.value && surge.at <= end.value && surge.fromAt < surge.at));
const surgesByMetric = computed(() => Object.fromEntries(plots.map(({ key }) => [
  key, surges.value.filter(surge => surge.metric === key),
])));
const series = computed(() => ({
  ...Object.fromEntries(plots.map(({ key }) => [key, samples.value.filter(sample => Number.isFinite(sample[key]))])),
  combined: samples.value.filter(sample => plots.some(({ key }) => Number.isFinite(sample[key]))),
}));
const peaks = computed(() => Object.fromEntries(plots.map(({ key }) => [
  key, series.value[key].reduce((peak, sample) => !peak || sample[key] > peak[key] ? sample : peak, null),
])));
const activeMetric = computed(() => peaks.value[metric.value] ? metric.value : 'memory');
const selected = computed(() => {
  if (props.node && !inspected.value) return null;
  if (point.value && point.value.at >= start.value && point.value.at <= end.value) return point.value;
  if (useLatestSurge.value && surges.value.length) return surges.value[0];
  return peaks.value[activeMetric.value];
});
const isSurge = computed(() => Boolean(selected.value?.from));
const isPeak = computed(() => !isSurge.value && Boolean(selected.value) && selected.value.at === peaks.value[activeMetric.value]?.at);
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
  let previous = false;
  const path = samples.value.map(sample => {
    if (sample[key] == null || !Number.isFinite(sample[key])) {
      previous = false;
      return '';
    }
    const segment = previous && !sample.gap_before ? 'L' : 'M';
    previous = true;
    return segment + (position(sample.at) * 6) + ' ' + plotY(sample[key]) + (segment === 'M' ? 'l0 0' : '');
  }).join(' ');
  return [key, path];
})));

function nearest(list, at) {
  let closest = 0;
  for (let i = 1; i < list.length; i++) {
    if (Math.abs(list[i].at - at) < Math.abs(list[closest].at - at)) closest = i;
  }
  return closest;
}
function selectedIndex(key) {
  return selected.value ? nearest(series.value[key], selected.value.at) : series.value[key].length - 1;
}
function sampleLabel(sample, key) {
  const value = key === 'combined' ? 'CPU ' + percent(sample.cpu) + ' · 内存 ' + percent(sample.memory) : percent(sample[key]);
  return displayDateTime(sample.time) + ' · ' + value;
}
function selectPeak(key) {
  inspected.value = true;
  useLatestSurge.value = false;
  metric.value = key;
  point.value = null;
}
function selectSurge(surge) {
  inspected.value = true;
  useLatestSurge.value = false;
  metric.value = surge.metric;
  point.value = surge;
}
function selectPoint(key, index, value) {
  inspected.value = true;
  const sample = series.value[key][index];
  if (key === 'combined') {
    const available = plots.filter(line => Number.isFinite(sample[line.key]));
    const preferred = available.find(line => line.key === metric.value) || available[0];
    key = Number.isFinite(value) ? available.reduce((nearest, line) =>
      Math.abs(sample[line.key] - value) < Math.abs(sample[nearest.key] - value) ? line : nearest, preferred).key : preferred.key;
  }
  const surge = surgesByMetric.value[key].find(item => item.time === sample.time);
  if (surge) {
    selectSurge(surge);
    return;
  }
  useLatestSurge.value = false;
  metric.value = key;
  point.value = sample;
}
function selectPointer(event, key) {
  const bounds = event.currentTarget.getBoundingClientRect();
  const at = start.value + (event.clientX - bounds.left) / bounds.width * (end.value - start.value);
  const value = (94 - (event.clientY - bounds.top) / bounds.height * 100) / .88;
  const index = nearest(series.value[key], at);
  if (props.node && Math.abs(series.value[key][index].at - at) > (props.metrics.bucket_seconds || 40) * 1000) return;
  selectPoint(key, index, value);
}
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
function axisTime(at) {
  return clockTime(new Date(at).toISOString()).slice(0, end.value - start.value >= 60000 ? 5 : 8);
}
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

watch([() => selected.value?.time, () => selected.value?.from, () => props.node, retry], async ([time, from, node], _, onCleanup) => {
  runs.value = [];
  truncated.value = false;
  error.value = '';
  loading.value = Boolean(time);
  if (!time) return;
  const controller = new AbortController();
  onCleanup(() => controller.abort());
  try {
    const result = await api.resourcePeak(time, from, controller.signal, node);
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
  --scale-gap: 8px;
  display: grid;
  gap: 14px;
  min-width: 0;
  padding: 14px var(--panel-padding);
}
.resource-head, .resource-head > div, .resource-current, .resource-selection {
  display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 14px;
}
.resource-head { justify-content: space-between; }
.resource-head h2, .resource-chart h3, .resource-selection h3, .resource-surges h3 { margin: 0; font-size: 14px; }
.resource-head .muted, .resource-current, .resource-selection .muted, .resource-note { font-size: 12px; }
.resource-current { margin: 0; color: var(--muted); font-variant-numeric: tabular-nums; }
.resource-current div { display: flex; gap: 6px; }
.resource-current dd { margin: 0; color: var(--ink); font-weight: 600; }
.resource-timeline, .resource-runs, .resource-chart { display: grid; gap: 8px; }
.resource-chart + .resource-chart { margin-top: 5px; }
.cpu { --curve-color: var(--brand-strong); }
.memory { --curve-color: var(--success); }
.combined { --curve-color: var(--brand-strong); }
.peak-actions { display: flex; flex-wrap: wrap; gap: 4px; }
.resource-chart-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.resource-chart h3 { color: var(--curve-color); }
.resource-chart-body { display: grid; grid-template-columns: var(--scale-width) minmax(0, 1fr); gap: var(--scale-gap); }
.resource-scale { position: relative; font-size: 12px; font-variant-numeric: tabular-nums; }
.resource-scale span { position: absolute; inset-inline-end: 0; transform: translateY(-50%); }
.resource-aligned { margin-inline-start: calc(var(--scale-width) + var(--scale-gap)); }
.resource-peak {
  display: inline-flex; gap: 5px; min-height: 32px; padding: 4px 9px;
  color: var(--muted); white-space: nowrap; font-size: 12px;
}
.resource-peak strong { color: var(--curve-color); font-size: 14px; font-variant-numeric: tabular-nums; }
.resource-peak[aria-pressed='true'] { border-color: var(--curve-color); background: var(--panel); }
.resource-plot {
  position: relative; display: block; height: clamp(132px, 17vw, 184px); min-width: 0; background: var(--panel);
  border: 1px solid var(--line); border-radius: 5px; cursor: crosshair;
}
.resource-plot:focus-visible { outline: 2px solid var(--curve-color); outline-offset: 2px; }
.resource-plot svg { display: block; width: 100%; height: 100%; }
.resource-plot svg path { fill: none; vector-effect: non-scaling-stroke; }
.plot-line { stroke: var(--curve-color); stroke-width: 2.2; stroke-linejoin: round; stroke-linecap: round; }
.plot-guide { stroke: var(--line); stroke-width: 1; stroke-dasharray: 3 3; }
.surge-window { position: absolute; inset-block: 0; min-width: 3px; background: var(--warning-soft); pointer-events: none; }
.surge-marker {
  position: absolute; width: 9px; height: 9px; border: 1px solid var(--panel);
  background: var(--warning); border-radius: 2px; transform: translate(-50%, -50%); pointer-events: none;
}
.plot-cursor { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--muted); opacity: .65; z-index: 1; pointer-events: none; }
.plot-point {
  position: absolute; width: 10px; height: 10px; border-radius: 50%; background: var(--curve-color);
  box-shadow: 0 0 0 2px var(--panel);
  transform: translate(-50%, -50%); z-index: 2; pointer-events: none;
}
.resource-plot-empty { display: grid; place-items: center; font-size: 12px; cursor: default; }
.resource-axis { display: flex; justify-content: space-between; font-size: 12px; font-variant-numeric: tabular-nums; }
.resource-axis.single-sample { justify-content: center; }
.resource-surges { min-width: 0; display: grid; gap: 6px; }
.surge-choices { display: flex; gap: 6px; overflow-x: auto; padding: 2px 2px 5px; }
.surge-choice { display: grid; gap: 2px; text-align: left; padding: 4px 8px; white-space: nowrap; flex: none; font-size: 12px; }
.surge-choice strong { color: var(--warning-ink); font-variant-numeric: tabular-nums; }
.surge-choice[aria-pressed='true'] { border-color: var(--warning); background: var(--warning-soft); }
.resource-results { display: grid; gap: 8px; min-width: 0; }
.resource-note { margin: 0; overflow-wrap: anywhere; }
.resource-note[role='alert'] { color: var(--danger); }
.resource-runs { padding: 0; margin: 0; list-style: none; }
.resource-run { display: grid; gap: 5px; }
.run-caption { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 8px; font-size: 12px; }
.resource-task {
  min-width: 0; padding: 0; margin: 0; border: 0; background: transparent; color: var(--ink);
  text-align: left; overflow-wrap: anywhere; text-decoration: underline; text-underline-offset: 2px;
}
.run-track { position: relative; min-width: 0; height: 10px; overflow: hidden; border-radius: 3px; background: var(--panel); }
.run-bar { position: absolute; top: 0; bottom: 0; min-width: 2px; border-radius: inherit; background: var(--brand-soft); }
.run-time, .run-timing { color: var(--muted); font-variant-numeric: tabular-nums; }
.run-timing.recent-start { color: var(--warning-ink); font-weight: 600; }
.node-trend {
  --scale-width: 29px;
  --scale-gap: 5px;
  align-content: start;
  gap: 10px;
  padding: 10px 12px 12px;
  border-top: 1px solid var(--line);
}
.node-trend .resource-chart-head { flex-wrap: wrap; gap: 4px; }
.node-trend .resource-chart-head h3 { font-size: 12px; font-weight: 500; color: var(--muted-strong); }
.node-trend .resource-peak {
  min-height: 26px;
  padding: 2px 5px;
  align-items: center;
  border-color: transparent;
  background: transparent;
  color: var(--ink);
  font-size: 11px;
}
.node-trend .resource-peak:hover, .node-trend .resource-peak[aria-pressed='true'] {
  border-color: var(--line);
  background: var(--panel-soft);
}
.line-key { width: 14px; border-top: 2px solid var(--curve-color); }
.memory .line-key { border-top-style: dashed; }
.combined .plot-line.memory { stroke-dasharray: 5 3; }
.node-trend .resource-plot { height: clamp(128px, 10vw, 175px); background: var(--panel-soft); }
.node-trend .resource-scale, .node-trend .resource-axis { font-size: 10px; }
.node-trend .resource-timeline, .node-trend .resource-chart { gap: 5px; }
.node-trend .resource-surges h3, .node-trend .resource-selection h3 { font-size: 12px; }
</style>
