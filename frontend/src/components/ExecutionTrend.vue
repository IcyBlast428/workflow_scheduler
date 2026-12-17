<template>
  <section class="surface-card execution-trend" :class="{ quiet: !total }" :aria-labelledby="headingId">
    <header class="trend-head">
      <div>
        <h2 :id="headingId">执行趋势</h2>
        <span>按结束时间统计 · {{ days ? '今天未结束' : '本小时未结束' }}</span>
      </div>
      <div class="range" role="group" aria-label="趋势范围">
        <button v-for="value in [0, 7, 30]" :key="value" type="button"
          :aria-pressed="value === days" @click="days = value">{{ value ? value + ' 天' : '24 小时' }}</button>
      </div>
    </header>
    <p v-if="error" class="trend-empty" role="alert">每日趋势暂不可用 <button type="button" class="trend-logs" @click="loadDays()">重试</button></p>
    <p v-else-if="loading && !buckets.length" class="trend-empty" role="status">正在读取每日趋势…</p>
    <template v-else-if="total">
      <div class="trend-summary">
        <span><strong>{{ format(total) }}</strong> 次执行</span>
        <button class="rate-key" type="button" :aria-pressed="showRate" title="成功次数 ÷ 成功与失败次数之和，点击切换折线"
          @click="showRate = !showRate">成功率 {{ rateLabel(totals) }}</button>
        <dl class="trend-legend" aria-label="各类执行总数">
          <div v-for="item in categories" :key="item.key" :class="item.key">
            <dt>{{ item.label }}</dt>
            <dd>{{ format(totals[item.key]) }}</dd>
          </div>
        </dl>
      </div>

      <div class="trend-chart" :style="{ '--slots': buckets.length }">
        <div class="trend-scale" aria-hidden="true">
          <span v-for="value in ticks" :key="value">{{ format(value) }}</span>
        </div>
        <div class="trend-guides" aria-hidden="true">
          <span v-for="value in ticks" :key="value"></span>
        </div>
        <div class="trend-bars" role="group" :aria-label="days ? '按天查看执行记录，左右方向键切换日期' : '按小时查看执行记录，左右方向键切换小时'">
          <button v-for="(bucket, index) in buckets" :key="bucket.hour" class="trend-hour" type="button"
            :class="{ selected: bucket === selected }" :tabindex="bucket === selected ? 0 : -1"
            :aria-label="hourDescription(bucket)" :aria-disabled="!bucket.total"
            @pointermove="$event.pointerType === 'mouse' && inspect(bucket)" @focus="inspect(bucket)"
            @keydown="navigate($event, index)" @click="openLogs(bucket)">
            <span v-if="bucket.total" class="trend-stack" :style="{ height: bucket.total / ticks.at(-1) * 100 + '%' }"
              aria-hidden="true">
              <span v-for="item in categories" v-show="bucket[item.key]" :key="item.key"
                :class="item.key" :style="{ flexGrow: bucket[item.key] }"></span>
            </span>
          </button>
        </div>
        <div v-if="showRate && ratePoints.length" class="rate-line" aria-hidden="true">
          <svg viewBox="0 0 100 100" preserveAspectRatio="none">
            <path :d="ratePath" vector-effect="non-scaling-stroke" />
          </svg>
          <i v-for="point in ratePoints" :key="point.index" :class="{ inspected: point.index === selectedIndex }"
            :style="{ left: point.x + '%', top: point.y + '%' }"></i>
        </div>
        <div v-if="showRate && ratePoints.length" class="rate-scale" aria-hidden="true">
          <span>100%</span><span>50%</span><span>0%</span>
        </div>
        <div class="trend-axis" aria-hidden="true">
          <span v-for="tick in labels" :key="tick.index" :class="{ minor: tick.index % 8 && !tick.current }"
            :style="{ gridColumn: tick.index + 1 }">{{ tick.current ? days ? '今天' : '本小时' : tick.text }}</span>
        </div>
      </div>

      <div class="trend-detail" role="group" aria-label="选中时段">
        <div class="trend-period">
          <button type="button" :aria-label="days ? '前一天' : '上一个小时'" :disabled="selectedIndex === 0" @click="inspect(buckets[selectedIndex - 1])">
            <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m10 4-4 4 4 4" /></svg>
          </button>
          <strong aria-live="polite">{{ days ? selected.hour.slice(0, 10) : shortTime(selected.hour) }}{{ selected.current ? ' 至今' : days ? '' : '–' + selected.end }}</strong>
          <button type="button" :aria-label="days ? '后一天' : '下一个小时'" :disabled="selected.current" @click="inspect(buckets[selectedIndex + 1])">
            <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m6 4 4 4-4 4" /></svg>
          </button>
        </div>
        <div class="trend-breakdown" aria-live="polite" aria-atomic="true">
          <span>成功率 <strong>{{ rateLabel(selected) }}</strong></span>
          <span v-for="item in categories" :key="item.key">
            {{ item.label }} <strong :class="{ abnormal: item.key === 'failed' && selected.failed }">{{ format(selected[item.key]) }}</strong>
          </span>
        </div>
        <button type="button" class="trend-logs" :disabled="!selected.total" @click="openLogs(selected)">
          {{ selected.total ? '查看记录' : '暂无记录' }}
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 8h12m-5-5 5 5-5 5" /></svg>
        </button>
      </div>
    </template>
    <p v-else class="trend-empty">
      <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M2 17h16M5 13V8m5 5V3m5 10v-3" /></svg>
      该时段暂无已结束的执行记录
    </p>
  </section>
</template>

<script setup>
import { computed, onScopeDispose, ref, useId, watch } from 'vue';
import { api } from '../api.js';
import { successRate } from '../trendMetrics.js';

const props = defineProps({ hours: { type: Array, required: true } });
const emit = defineEmits(['logs']);
const headingId = useId();
const categories = [
  { key: 'success', label: '成功' },
  { key: 'failed', label: '失败' },
  { key: 'other', label: '其他' },
];
const { format } = new Intl.NumberFormat('zh-CN');
// API hours are local business time. No browser timezone conversion is needed.
function shortTime(hour) {
  return hour.slice(5, 16).replace('-', '/');
}
const days = ref(0), daily = ref([]), error = ref(false), loading = ref(false);
const showRate = ref(true);
let controller, lastRead = 0;
async function loadDays() {
  controller?.abort();
  error.value = false;
  loading.value = Boolean(days.value);
  if (!days.value) return;
  const request = new AbortController();
  controller = request;
  lastRead = Date.now();
  try {
    const data = await api.dashboard({ trend_days: days.value }, request.signal);
    if (request.signal.aborted) return;
    if (data.days !== days.value || data.trend?.length !== days.value) throw new Error('Invalid trend');
    daily.value = data.trend;
  } catch {
    if (!request.signal.aborted) error.value = true;
  } finally {
    if (!request.signal.aborted) loading.value = false;
  }
}
watch(days, () => {
  daily.value = [];
  inspected.value = '';
  loadDays();
});
// Reuse the dashboard refresh cadence. Never poll longer ranges in the background.
watch(() => props.hours, () => {
  if (days.value && !loading.value && Date.now() - lastRead >= 60000) loadDays();
});
onScopeDispose(() => controller?.abort());
const rows = computed(() => days.value ? daily.value : props.hours);
const buckets = computed(() => rows.value.map((row, index) => ({
  ...row,
  total: row.success + row.failed + row.other,
  current: index === rows.value.length - 1,
  end: String((Number(row.hour.slice(11, 13)) + 1) % 24).padStart(2, '0') + ':00',
})));
const totals = computed(() => Object.fromEntries(categories.map(({ key }) => [
  key, buckets.value.reduce((sum, row) => sum + row[key], 0),
])));
const total = computed(() => totals.value.success + totals.value.failed + totals.value.other);
const labels = computed(() => {
  const step = days.value === 30 ? 6 : days.value ? 2 : 4;
  return buckets.value.flatMap(({ hour, current }, index) =>
    index % step === 0 || current ? [{ index, current, text: days.value ? hour.slice(5, 10).replace('-', '/') : hour.slice(11, 16) }] : []);
});
function rateLabel(row) {
  const rate = successRate(row);
  return rate == null ? '—' : rate.toFixed(1) + '%';
}
const ratePoints = computed(() => buckets.value.flatMap((row, index) => {
  const rate = successRate(row);
  return rate == null ? [] : [{ index, x: (index + .5) * 100 / buckets.value.length, y: 100 - rate }];
}));
const ratePath = computed(() => ratePoints.value.map(({ x, y, index }, i, points) =>
  (points[i - 1]?.index === index - 1 ? 'L' : 'M') + x + ' ' + y).join(' '));

const ticks = computed(() => {
  // Use up to four equal intervals, always in whole executions.
  const peak = Math.max(1, ...buckets.value.map(row => row.total));
  const unit = 10 ** Math.floor(Math.log10(peak / 4));
  const step = [1, 2, 2.5, 5, 10].map(n => Math.ceil(n * unit)).find(n => 4 * n >= peak);
  return Array.from({ length: Math.ceil(peak / step) + 1 }, (_, i) => i * step);
});

// Keep a manual selection on the same clock hour when the dashboard refreshes.
const inspected = ref('');
const selected = computed(() => buckets.value.find(row => row.hour === inspected.value)
  ?? buckets.value.findLast(row => row.total > 0));
const selectedIndex = computed(() => buckets.value.indexOf(selected.value));
function inspect(bucket) {
  inspected.value = bucket.hour;
}
function openLogs(bucket) {
  inspect(bucket);
  if (bucket.total) emit('logs', days.value ? bucket.hour.slice(0, 10) : bucket.hour);
}
function hourDescription(bucket) {
  const time = days.value ? bucket.hour.slice(0, 10) : bucket.hour.slice(0, 16) + (bucket.current ? ' 至今，本小时未结束' : ' 至 ' + bucket.end);
  const counts = categories.map(item => item.label + ' ' + format(bucket[item.key]));
  return [time, ...counts, '成功率 ' + rateLabel(bucket), bucket.total ? '查看执行记录' : '暂无记录'].join('，');
}
function navigate(event, index) {
  const last = buckets.value.length - 1;
  const next = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: last }[event.key];
  if (next == null) return;
  event.preventDefault();
  event.currentTarget.parentElement.children[Math.max(0, Math.min(next, last))].focus();
}
</script>

<style scoped>
.execution-trend {
  container: trend / inline-size;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 14px;
  min-width: 0;
  color: var(--muted);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.execution-trend.quiet { align-self: start; }
.trend-head, .trend-head > div, .trend-summary, .trend-legend, .trend-legend > div,
.trend-detail, .trend-breakdown, .trend-period, .trend-logs, .trend-empty {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 12px;
}
.trend-head, .trend-summary, .trend-detail { justify-content: space-between; }
h2, dl, dd, p { margin: 0; }
h2 { color: var(--ink); font-size: 16px; font-weight: 600; }
strong, dd { color: var(--ink-strong); font-weight: 600; }
.trend-summary > span { display: flex; align-items: baseline; gap: 6px; }
.trend-summary > span strong { font-size: 22px; line-height: 1.25; }
.trend-legend { column-gap: 18px; }
.trend-legend > div, dt { display: flex; align-items: center; gap: 6px; }
dt::before { content: ''; width: 9px; height: 9px; border-radius: 3px; background: var(--tone); }
dd { font-size: 13px; }
.success { --tone: var(--chart-green); }
.failed { --tone: var(--danger); }
.other { --tone: var(--chart-neutral); }

.trend-chart {
  display: grid; grid-template-columns: auto minmax(0, 1fr); grid-template-rows: 136px auto;
  gap: 8px 10px; margin-top: 5px; font-size: 11px;
}
.rate-scale { display: flex; flex-direction: column; justify-content: space-between; grid-area: 1 / 3; line-height: 0; color: var(--brand-strong); }
.trend-scale, .trend-guides {
  display: flex; flex-direction: column-reverse; justify-content: space-between;
}
.trend-scale { grid-area: 1 / 1; line-height: 0; text-align: right; }
.trend-guides, .trend-bars { grid-area: 1 / 2; }
.trend-guides span { border-top: 1px dashed var(--line); }
.trend-guides span:first-child { border-top-style: solid; }
.trend-bars, .trend-axis { display: grid; grid-template-columns: repeat(var(--slots), minmax(0, 1fr)); }
.trend-bars { grid-template-rows: minmax(0, 1fr); }
.trend-axis { grid-area: 2 / 2; justify-items: center; white-space: nowrap; }
.trend-axis span:first-child { justify-self: start; }
.trend-axis span:last-child { justify-self: end; color: var(--muted-strong); }
.trend-hour {
  position: relative; display: flex; align-items: end; justify-content: center;
  min-width: 0; padding: 0; border: 0; border-radius: 5px 5px 0 0;
  background: transparent; touch-action: manipulation;
}
.trend-hour[aria-disabled='true'] { cursor: default; }
.trend-hour.selected { background: var(--brand-soft); }
.trend-hour.selected::after { position: absolute; content: ''; top: 0; bottom: 0; left: 50%; border-left: 1px dashed var(--brand); opacity: .65; }
.trend-head .range { gap: 2px; padding: 3px; border-radius: 8px; background: var(--panel-soft); }
.range button, .rate-key { font: inherit; color: var(--muted-strong); padding: 5px 9px; border: 0; border-radius: 6px; background: none; }
.range button[aria-pressed=true] { background: var(--panel); box-shadow: var(--control-shadow); color: var(--brand-strong); font-weight: 600; }
.range button:hover, .rate-key:hover { color: var(--brand-strong); }
.rate-key { display: flex; gap: 6px; align-items: center; padding-inline: 0; }
.rate-key::before { content: ''; width: 15px; border-top: 2px solid var(--chart-gold); }
.rate-key[aria-pressed=false]::before { border-top-style: dashed; border-color: var(--muted); }
.rate-line { position: relative; grid-area: 1 / 2; pointer-events: none; color: var(--chart-gold); }
.rate-line svg { position: absolute; inset: 0; width: 100%; height: 100%; stroke-width: 2px; overflow: visible; }
.rate-line i { position: absolute; width: 6px; height: 6px; border-radius: 50%; background: currentColor; transform: translate(-50%, -50%); box-shadow: 0 0 0 1px var(--panel); }
.rate-line .inspected { width: 9px; height: 9px; box-shadow: 0 0 0 2px var(--panel), 0 0 0 3px currentColor; }
@media (prefers-reduced-motion: no-preference) {
  .trend-chart { animation: reveal-trend 360ms var(--ease-out); }
  @keyframes reveal-trend { from { opacity: .25; clip-path: inset(-8px 100% -8px 0); } to { opacity: 1; clip-path: inset(-8px); } }
}
.trend-hour:focus-visible { z-index: 1; outline-offset: 0; }
.trend-stack {
  display: flex; flex-direction: column-reverse; width: min(64%, 24px); min-height: 3px;
  overflow: hidden; border-radius: 3px 3px 0 0;
}
.trend-stack span { background: var(--tone); min-height: 1px; flex-basis: 0; }
.trend-detail { padding-top: 10px; border-top: 1px solid var(--line); }
.trend-period { flex-wrap: nowrap; gap: 6px; white-space: nowrap; }
.trend-period button {
  display: none; place-items: center; width: 34px; height: 34px;
  border: 1px solid var(--line); border-radius: 8px; background: var(--panel); color: var(--ink);
}
.trend-logs {
  color: var(--brand); font-weight: 600; padding: 0; min-height: 30px; gap: 5px;
  border: 0; background: none; white-space: nowrap;
}
.trend-logs:enabled:hover { text-decoration: underline; text-underline-offset: 3px; }
.trend-logs:disabled { color: var(--muted); opacity: 1; }
.trend-logs:disabled svg { visibility: hidden; }
.abnormal { color: var(--danger); }
svg { width: 16px; height: 16px; stroke: currentColor; stroke-width: 1.6; fill: none; stroke-linecap: round; stroke-linejoin: round; }
.trend-empty { gap: 7px; padding-block: 3px; }
.trend-empty svg { width: 18px; height: 18px; }
@container trend (max-width: 460px) {
  .rate-scale { display: none; }
  .trend-head > div { flex: 1 0 100%; justify-content: space-between; }
  .trend-legend { column-gap: 12px; }
  .trend-axis .minor { display: none; }
  .trend-detail { gap: 8px; }
  .trend-breakdown { order: 1; width: 100%; }
  .trend-period button { display: grid; }
  .trend-logs { min-height: 34px; }
}
@container trend (max-width: 300px) {
  .trend-period { width: 100%; justify-content: space-between; }
  .trend-breakdown { order: 0; width: auto; }
}
@media (pointer: coarse) {
  .trend-period button { display: grid; }
}
</style>
