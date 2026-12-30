<template>
  <div class="resource-review">
    <p v-if="metrics.warning" class="resource-note" role="status">{{ metrics.warning }}</p>
    <div class="resource-timeline" :class="{ 'no-history': !timeline.points.length }">
      <div class="readings">
        <div v-for="plot in plots" :key="plot.key" class="reading" :class="plot.key">
          <dl class="resource-current" :aria-label="'当前' + plot.label + '使用率'">
            <dt>{{ plot.label }}</dt>
            <dd>{{ percent(metrics[plot.current]) }}</dd>
          </dl>
          <button v-if="timeline.points.length" type="button" class="btn subtle resource-peak" :aria-label="plot.key === 'cpu' ? 'CPU 峰值' : '内存峰值'"
            :aria-pressed="timeline.peakKey === plot.key" :disabled="!timeline.peaks[plot.key]"
            @click="timeline.selectPeak(plot.key)">
            峰值 <strong>{{ percent(timeline.peaks[plot.key]?.[plot.key]) }}</strong>
          </button>
        </div>
      </div>
      <div v-if="timeline.points.length" class="graph">
        <div class="resource-plot" ref="plotElement" role="slider" tabindex="0"
          aria-label="CPU 和内存使用率采样时间" aria-valuemin="0" :aria-valuemax="timeline.points.length - 1"
          :aria-valuenow="selectedIndex" :aria-valuetext="sampleLabel" :aria-describedby="chartId + '-hint'"
          @pointerdown="startSelection" @pointermove="preview" @pointerup="selectPointer"
          @pointerleave="hover = null" @pointercancel="hover = null" @keydown="selectKey">
          <svg viewBox="0 0 600 100" preserveAspectRatio="none" aria-hidden="true">
            <path v-for="value in guides" :key="value" class="plot-guide" :d="'M0 ' + plotY(value) + ' H600'" />
            <g v-for="plot in plots" :key="plot.key" :class="plot.key">
              <defs>
                <linearGradient :id="chartId + plot.key" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2="94">
                  <stop offset="0" stop-color="currentColor" stop-opacity=".25" />
                  <stop offset="1" stop-color="currentColor" stop-opacity=".015" />
                </linearGradient>
              </defs>
              <path class="plot-area" :fill="'url(#' + chartId + plot.key + ')'" :d="paths[plot.key].area" />
              <path class="plot-line" :d="paths[plot.key].line" />
            </g>
          </svg>
          <div class="resource-scale" aria-hidden="true">
            <span v-for="value in guides" :key="value" :style="{ top: plotY(value) + '%' }">{{ value }}%</span>
          </div>
          <span v-if="timeline.isSurge" class="surge-window" :style="timeline.surgeWindow"></span>
          <span v-for="surge in timeline.surges" :key="surge.metric + surge.time" class="surge-marker" :class="surge.metric"
            :style="{ left: timeline.position(surge.at) + '%', top: plotY(surge.after) + '%' }"></span>
          <div v-if="timeline.selected" class="plot-cursor" :style="{ left: timeline.position(timeline.selected.at) + '%' }">
            <template v-for="plot in plots" :key="plot.key">
              <span v-if="Number.isFinite(timeline.selected[plot.key])" class="plot-point" :class="plot.key"
                :style="{ top: plotY(timeline.selected[plot.key]) + '%' }"></span>
            </template>
          </div>
          <template v-if="hover">
            <span class="hover-line" :style="{ left: timeline.position(hover.at) + '%' }"></span>
            <div class="plot-value" aria-hidden="true" :class="{ right: timeline.position(hover.at) > 50 }"
              :style="{ left: timeline.position(hover.at) + '%' }">
              <time>{{ clockTime(hover.time) }}</time>
              <span v-for="plot in plots" :key="plot.key" :class="plot.key">{{ plot.label }} <b>{{ percent(hover[plot.key]) }}</b></span>
            </div>
          </template>
        </div>
        <div class="resource-axis" aria-hidden="true">
          <span v-for="tick in ticks" :key="tick.at" :class="{ selected: tick.selected }"
            :style="{ left: timeline.position(tick.at) + '%' }">{{ tick.label }}</span>
        </div>
        <span class="chart-hint" :id="chartId + '-hint'">点击、拖动或用左右方向键选择时间，查看当时运行的任务</span>
      </div>
      <p v-else class="resource-note">暂无资源采样</p>
    </div>
    <section v-if="timeline.surges.length" class="resource-surges" aria-labelledby="resource-surges-heading">
      <div class="surge-head">
        <h3 id="resource-surges-heading">资源突增</h3>
        <button v-if="timeline.surges.length > surgeLimit" class="btn subtle surge-toggle" type="button"
          :aria-controls="chartId + '-surges'" :aria-expanded="expanded" @click="expanded = !expanded">
          <ActionIcon :name="expanded ? 'up' : 'down'" />
          {{ expanded ? '收起' : '展开全部 ' + timeline.surges.length + ' 条' }}
        </button>
      </div>
      <div class="surge-choices" :id="chartId + '-surges'">
        <button v-for="surge in visibleSurges" :key="surge.metric + surge.time" type="button" class="surge-choice"
          :class="surge.metric" :aria-pressed="isSelectedSurge(surge)" @click="timeline.select(surge)">
          <span>{{ surge.metric === 'cpu' ? 'CPU' : '内存' }}</span>
          <time>{{ clockTime(surge.time) }}</time>
          <strong>+{{ Math.round((surge.after - surge.before) * 10) / 10 }} 个百分点</strong>
        </button>
      </div>
    </section>
  </div>
</template>

<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import ActionIcon from './ActionIcon.vue';
import { computed, ref, useId, watch } from 'vue';
import { displayDateTime } from '../timebase.js';
import { useChartWidth } from '../composables/useChartWidth.js';
import { clockTime, percent, plots } from '../composables/useResourceTimeline.js';

const { timeline } = defineProps({
  metrics: { type: Object, required: true },
  timeline: { type: Object, required: true },
});
const chartId = useId();
const guides = [100, 80, 60, 40, 20, 0];
const surgeLimit = 3;
const expanded = useViewPreference('dashboard.surges', false);
const hover = ref(null);
const plotElement = ref(null);
const width = useChartWidth(plotElement);
watch(() => timeline.samples, () => { hover.value = null; });

function isSelectedSurge(surge) {
  return timeline.isSurge && timeline.selected.metric === surge.metric && timeline.selected.time === surge.time;
}
const visibleSurges = computed(() => {
  const all = timeline.surges;
  if (expanded.value || all.length <= surgeLimit) return all;
  // Keep an older selection visible when collapsing or receiving new samples.
  const index = all.findIndex(isSelectedSurge);
  if (index >= surgeLimit) return [...all.slice(0, surgeLimit - 1), all[index]];
  return all.slice(0, surgeLimit);
});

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
  for (const sample of timeline.samples) {
    const valid = Number.isFinite(sample[key]);
    if (sample.gap_before || !valid) closeSegment();
    if (!valid) continue;
    const x = timeline.position(sample.at) * 6;
    if (!segment) firstX = x;
    segment += (segment ? 'L' : 'M') + x + ' ' + plotY(sample[key]);
  }
  closeSegment();
  return [key, { line, area }];
})));

function nearest(at) {
  const points = timeline.points;
  let closest = 0;
  for (let i = 1; i < points.length; i++) {
    if (Math.abs(points[i].at - at) < Math.abs(points[closest].at - at)) closest = i;
  }
  return closest;
}
const selectedIndex = computed(() => timeline.selected ? nearest(timeline.selected.at) : timeline.points.length - 1);
const sampleLabel = computed(() => {
  const sample = timeline.selected;
  if (!sample) return '未选择时间';
  return displayDateTime(sample.time) + '，CPU ' + percent(sample.cpu) + '，内存 ' + percent(sample.memory);
});
function pointerSample(event) {
  const bounds = event.currentTarget.getBoundingClientRect();
  return timeline.points[nearest(timeline.start + (event.clientX - bounds.left) / bounds.width * (timeline.end - timeline.start))];
}
// Preview while dragging. Only query matching runs after the pointer is released.
function startSelection(event) {
  if (!event.isPrimary || event.button !== 0) return;
  event.currentTarget.setPointerCapture(event.pointerId);
  hover.value = pointerSample(event);
}
function preview(event) {
  if (event.isPrimary && (event.pointerType === 'mouse' || event.currentTarget.hasPointerCapture(event.pointerId))) {
    hover.value = pointerSample(event);
  }
}
function selectPointer(event) {
  if (!event.isPrimary || !event.currentTarget.hasPointerCapture(event.pointerId)) return;
  const sample = pointerSample(event);
  const bounds = event.currentTarget.getBoundingClientRect();
  const y = (event.clientY - bounds.top) / bounds.height * 100;
  const surge = timeline.surges.filter(item => item.time === sample.time)
    .sort((a, b) => Math.abs(y - plotY(a.after)) - Math.abs(y - plotY(b.after)))[0];
  hover.value = null;
  timeline.select(surge || sample);
}
function selectKey(event) {
  const last = timeline.points.length - 1;
  const index = selectedIndex.value;
  const target = { ArrowLeft: index - 1, ArrowDown: index - 1, ArrowRight: index + 1, ArrowUp: index + 1, Home: 0, End: last }[event.key];
  if (target == null) return;
  event.preventDefault();
  hover.value = null;
  const sample = timeline.points[Math.max(0, Math.min(last, target))];
  timeline.select(timeline.surges.find(item => item.time === sample.time) || sample);
}

const ticks = computed(() => {
  const span = timeline.end - timeline.start;
  const short = span < 300000;
  const spacing = short ? 66 : 48;
  const intervals = Math.min(6, Math.floor(width.value / spacing), Math.floor(span / (short ? 1000 : 60000)));
  const ticks = [];
  const selection = timeline.selected;
  function add(at, selected) {
    const text = clockTime(new Date(at).toISOString());
    ticks.push({ at, selected, label: short ? text : text.slice(0, 5) });
  }
  if (selection) add(selection.at, true);
  for (let i = 0; i <= intervals; i++) {
    const at = timeline.start + span * i / (intervals || 1);
    if (!selection || Math.abs(at - selection.at) * width.value >= spacing * span && span > 0) add(at, false);
  }
  return ticks;
});
</script>

<style scoped>
.resource-review { display: grid; gap: 14px; min-width: 0; }
.resource-timeline {
  display: grid; grid-template-columns: var(--resource-inset) minmax(0, 1fr);
  padding-right: var(--resource-end);
}
.cpu { --curve-color: var(--cpu-line); --curve-text: var(--dashboard-accent); }
.memory { --curve-color: var(--memory-line); --curve-text: var(--memory-line); }
.readings { display: flex; flex-direction: column; justify-content: space-around; gap: 12px; margin-right: 55px; padding-right: 10px; border-right: 1px solid var(--line); }
.reading { display: flex; align-items: end; flex-wrap: wrap; gap: 5px 10px; }
.resource-current, dd { margin: 0; }
dt, .surge-choice span { display: flex; align-items: center; gap: 8px; }
dt { color: var(--ink); font-weight: 500; }
dt::before, .surge-choice span::before { content: ''; width: 19px; height: 3px; background: var(--curve-color); border-radius: 2px; }
dd { font-size: clamp(21px, 1.9vw, 30px); font-weight: 650; line-height: 1.3; color: var(--ink-strong); margin-top: 4px; }
.surge-choice { border: 0; padding: 0; background: transparent; color: var(--muted-strong); font-size: 13px; min-height: 32px; }
.resource-peak { padding-inline: 7px; gap: 4px; }
.resource-peak strong { font-weight: 500; }
.reading .resource-peak:is([aria-pressed=true], :enabled:hover, :focus-visible) {
  color: var(--curve-text); border-color: currentColor; background: color-mix(in srgb, var(--curve-color) 8%, var(--panel));
}
.no-history { grid-template-columns: minmax(0, 1fr); padding: 0; }
.no-history .readings { flex-direction: row; justify-content: center; gap: 50px; padding: 0; margin: 0; border: none; }
.no-history p { text-align: center; }
.graph { min-width: 0; }
.resource-plot {
  height: calc(var(--chart-height) + 24px); position: relative; cursor: crosshair;
  touch-action: pan-y pinch-zoom; user-select: none;
}
.resource-plot:focus-visible { outline: 2px solid var(--brand); outline-offset: 3px; }
.resource-plot svg { display: block; width: 100%; height: 100%; overflow: visible; }
g { color: var(--curve-color); }
.plot-line, .plot-guide { fill: none; vector-effect: non-scaling-stroke; }
.plot-line { stroke: currentColor; stroke-width: 2.6; stroke-linejoin: round; stroke-linecap: round; }
.plot-guide { stroke: var(--line-strong); stroke-width: 1; stroke-dasharray: 4 5; }
.resource-scale, .resource-axis { font-size: 12px; color: var(--muted-strong); }
.resource-scale span { position: absolute; right: calc(100% + 10px); transform: translateY(-50%); }
.resource-axis { position: relative; height: 18px; }
.resource-axis span { position: absolute; transform: translateX(-50%); }
.resource-axis .selected { color: var(--dashboard-accent); font-weight: 600; }
.chart-hint { width: 1px; height: 1px; overflow: hidden; position: absolute; clip-path: inset(50%); }
.surge-window, .surge-marker, .plot-cursor, .plot-point, .hover-line, .plot-value { position: absolute; pointer-events: none; }
.surge-window { inset-block: 6%; min-width: 3px; background: var(--accent-soft); }
.plot-cursor, .hover-line { inset-block: 0; width: 0; }
.plot-cursor::before, .hover-line::before { content: ''; position: absolute; inset-block: 6%; border-left: 2px dashed var(--chart-gold); }
.hover-line::before { border-left: 1px solid var(--muted-strong); }
.plot-point, .surge-marker {
  width: 8px; height: 8px; border-radius: 50%; background: var(--curve-color);
  box-shadow: 0 0 0 1.5px var(--panel); transform: translate(-50%, -50%);
}
.plot-point { width: 12px; height: 12px; border: 2px solid var(--ink-strong); }
.plot-value {
  top: 3%; transform: translateX(10px); display: grid; gap: 3px; width: 114px;
  padding: 8px 10px; border: 1px solid var(--line-strong); border-radius: 7px; background: var(--panel);
  font-size: 12px; box-shadow: var(--tooltip-shadow);
}
.plot-value.right { transform: translateX(calc(-100% - 10px)); }
.plot-value span { display: flex; justify-content: space-between; color: var(--curve-text); }
.resource-note { font-size: 13px; color: var(--muted); overflow-wrap: anywhere; margin: 0; padding-top: 12px; }
.resource-surges { border-top: 1px solid var(--line); padding-top: 10px; }
.surge-head, .surge-choice { display: flex; align-items: center; justify-content: space-between; gap: 4px 12px; }
.surge-head { margin-bottom: 6px; }
h3 { margin: 0; font-size: 14px; }
.surge-choices { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.surge-choice { padding: 6px 12px; flex-wrap: wrap; border: 1px solid var(--line); border-radius: var(--radius); min-height: 39px; }
.surge-choice span::before { width: 7px; height: 7px; border-radius: 50%; }
.surge-choice strong { font-weight: 500; color: var(--curve-text); }
.surge-choice:hover, .surge-choice[aria-pressed=true] { border-color: var(--curve-color); background: color-mix(in srgb, var(--curve-color) 8%, var(--panel)); }
@container overview (max-width: 900px) {
  .readings { margin-right: 48px; }
  .surge-choices { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@container overview (max-width: 720px) {
  .resource-timeline { grid-template-columns: minmax(0, 1fr); gap: 12px; }
  .readings { flex-direction: row; margin: 0; justify-content: start; gap: 24px; border: none; padding: 0; }
  .reading { gap: 2px 8px; }
  .graph { margin-left: var(--resource-inset); }
  .resource-scale, .resource-axis { font-size: 11px; }
  .resource-scale span { right: calc(100% + 6px); }
  .surge-choices { grid-template-columns: 1fr; }
}
@container overview (max-width: 500px) {
  .readings { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); margin-right: calc(-1 * var(--resource-end)); gap: 8px; }
  dd { font-size: 20px; }
  .resource-peak { font-size: 12px; min-height: 34px; }
  .resource-plot { height: 148px; }
  .plot-line { stroke-width: 2; }
}
</style>
