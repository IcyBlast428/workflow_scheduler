import { computed, reactive, ref } from 'vue';
import { displayDateTime, timestamp } from '../timebase.js';

export const plots = [
  { key: 'cpu', label: 'CPU', current: 'current' },
  { key: 'memory', label: '内存', current: 'current_memory' },
];

export function percent(value) {
  return value == null || !Number.isFinite(Number(value)) ? '—' : Number(value).toFixed(1) + '%';
}

export function clockTime(time) {
  return displayDateTime(time).slice(11, 19);
}

// The curves, highlighted interval and task bars all use the same time domain.
// Keep a manual selection across refreshes until it leaves the sampled window.
export function useResourceTimeline(metrics) {
  const mode = ref('auto');
  const point = ref(null);
  const samples = computed(() => (metrics.value.samples || [])
    .map(sample => ({ ...sample, at: timestamp(sample.time) }))
    .filter(sample => Number.isFinite(sample.at)).sort((left, right) => left.at - right.at));
  const start = computed(() => samples.value[0]?.at);
  const end = computed(() => samples.value.at(-1)?.at);
  const surges = computed(() => (metrics.value.surges || []).map(surge => ({
    ...surge, at: timestamp(surge.time), fromAt: timestamp(surge.from),
  })).filter(surge => surge.at >= start.value && surge.at <= end.value && surge.fromAt < surge.at));
  const points = computed(() => samples.value.filter(row => plots.some(({ key }) => Number.isFinite(row[key]))));
  const peaks = computed(() => Object.fromEntries(plots.map(({ key }) => [
    key, points.value.reduce((peak, row) =>
      Number.isFinite(row[key]) && (!peak || row[key] > peak[key]) ? row : peak, null),
  ])));
  const selected = computed(() => {
    if (mode.value === 'none') return null;
    if (point.value && point.value.at >= start.value && point.value.at <= end.value) return point.value;
    if (mode.value === 'auto' && surges.value.length) return surges.value[0];
    return peaks.value[mode.value] || peaks.value.cpu || peaks.value.memory;
  });
  const isSurge = computed(() => Boolean(selected.value?.from));
  const peakKey = computed(() => {
    if (!selected.value || isSurge.value) return null;
    const key = mode.value;
    if (peaks.value[key]?.at === selected.value.at) return key;
    return plots.find(plot => peaks.value[plot.key]?.at === selected.value.at)?.key;
  });
  const surgeWindow = computed(() => {
    if (!isSurge.value) return {};
    const left = position(selected.value.fromAt);
    return { left: left + '%', width: (position(selected.value.at) - left) + '%' };
  });

  function position(at) {
    const span = end.value - start.value;
    return span > 0 ? Math.max(0, Math.min(100, (at - start.value) * 100 / span)) : 50;
  }

  function select(sample) {
    mode.value = 'point';
    point.value = sample;
  }
  function selectPeak(key) {
    mode.value = key;
    point.value = null;
  }
  function clear() {
    mode.value = 'none';
    point.value = null;
  }
  return reactive({ samples, points, start, end, peaks, surges, selected, isSurge, peakKey, surgeWindow,
    position, select, selectPeak, clear });
}
