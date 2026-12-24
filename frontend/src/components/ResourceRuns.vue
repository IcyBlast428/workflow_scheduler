<template>
  <section class="surface-card resource-results" aria-labelledby="resource-peak-heading">
    <header>
      <h3 id="resource-peak-heading">{{ timeline.isSurge ? '突增时运行' : timeline.peakKey ? '峰值时运行' : '选中时运行' }}的任务</h3>
      <span v-if="!loading && !error" class="count">{{ runs.length }}{{ truncated ? '+' : '' }} 个</span>
      <div class="sample" aria-live="polite" aria-atomic="true">
        <span v-if="timeline.isSurge">
          {{ displayDateTime(selected.from) }} – {{ clockTime(selected.time) }}
        </span>
        <time v-else :title="displayDateTime(selected.time)">{{ clockTime(selected.time) }}</time>
        <span v-if="timeline.isSurge" :class="selected.metric">
          {{ selected.metric === 'cpu' ? 'CPU' : '内存' }} {{ percent(selected.before) }} → {{ percent(selected.after) }}
        </span>
        <template v-else>
          <span class="cpu">CPU {{ percent(selected.cpu) }}</span>
          <span class="memory">内存 {{ percent(selected.memory) }}</span>
        </template>
      </div>
      <button type="button" class="clear" @click="$emit('clear')">清除选择 <span aria-hidden="true">×</span></button>
    </header>
    <p v-if="loading" class="resource-note" role="status">正在查找当时运行的任务…</p>
    <p v-else-if="error" class="resource-note" role="alert">
      {{ error }} <button type="button" class="btn" @click="retry++">重试</button>
    </p>
    <ul v-else-if="runs.length">
      <li v-for="run in runs" :key="run.run_id" class="resource-run">
        <div class="run-caption">
          <button class="resource-task" :title="run.task_name" type="button"
            @click="$emit('execution', run.run_id, run.history || null)">{{ run.task_name }}</button>
          <span class="run-time">{{ runLabel(run) }}</span>
          <span v-if="timeline.isSurge" :class="['run-timing', { 'recent-start': recentStart(run) }]">{{ startLabel(run) }}</span>
        </div>
        <div class="run-track" aria-hidden="true">
          <span v-if="timeline.isSurge" class="surge-window" :style="timeline.surgeWindow"></span>
          <span class="run-bar" :style="runBar(run)"></span>
          <span class="plot-cursor" :style="{ left: timeline.position(selected.at) + '%' }"></span>
        </div>
      </li>
    </ul>
    <p v-else class="resource-note">{{ timeline.isSurge ? '突增期间没有任务在运行。' : '该时刻没有任务在运行。' }}</p>
    <p v-if="truncated" class="resource-note">仅显示最近启动的任务。</p>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { api } from '../api.js';
import { displayDateTime, timestamp } from '../timebase.js';
import { clockTime, percent } from '../composables/useResourceTimeline.js';

const { timeline } = defineProps({ timeline: { type: Object, required: true } });
defineEmits(['execution', 'clear']);
const selected = computed(() => timeline.selected);
const runs = ref([]);
const truncated = ref(false);
const loading = ref(false);
const error = ref('');
const retry = ref(0);

function runLabel(run) {
  return clockTime(run.start_time) + ' – ' + (run.end_time ? clockTime(run.end_time) : '运行中');
}
function recentStart(run) {
  return timestamp(run.start_time) >= timeline.selected.fromAt - 30000;
}
function startLabel(run) {
  if (timestamp(run.start_time) >= timeline.selected.fromAt) return '突增期间启动';
  return recentStart(run) ? '突增前刚启动' : '此前已在运行';
}
function runBar(run) {
  const left = timeline.position(timestamp(run.start_time));
  const right = run.end_time ? timeline.position(timestamp(run.end_time)) : 100;
  return { left: left + '%', width: Math.max(0, right - left) + '%' };
}

watch([() => timeline.selected?.time, () => timeline.selected?.from, retry], async ([time, from], _, onCleanup) => {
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
header, .sample { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 14px; font-size: 14px; }
header { padding-bottom: 9px; border-bottom: 1px solid var(--line); }
h3 { margin: 0; font-size: 16px; font-weight: 600; }
.count, .clear, .run-time, .run-timing, .resource-note { color: var(--muted); font-size: 13px; }
.sample { padding-left: 16px; border-left: 1px solid var(--line-strong); }
.cpu { color: var(--dashboard-accent); }
.memory { color: var(--memory-line); }
.clear, .resource-task { background: transparent; border: none; padding: 0; }
.clear { margin-inline-start: auto; min-height: 36px; color: var(--muted-strong); }
.clear span { font-size: 18px; vertical-align: -1px; }
.clear:hover, .resource-task:hover { color: var(--brand-strong); text-decoration: underline; text-underline-offset: 3px; }
.resource-note { text-align: center; padding-block: 22px; margin: 0; overflow-wrap: anywhere; }
.resource-note[role='alert'] { color: var(--danger); }
ul { padding: 0; margin: 0; list-style: none; }
.resource-run { display: grid; grid-template-columns: var(--resource-inset) minmax(0, 1fr); padding-right: var(--resource-end); }
.resource-run + .resource-run { border-top: 1px solid var(--line); }
.run-caption { min-width: 0; display: grid; padding: 9px 12px 9px 0; gap: 2px; align-content: center; }
.resource-task {
  max-width: 100%; justify-self: start; font-weight: 600; line-height: 1.6; text-align: start;
  color: var(--ink-strong); overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.run-timing, .run-time { font-size: 12px; }
.run-timing.recent-start { color: var(--warning-ink); }
.run-track { position: relative; }
.run-track::before, .run-bar {
  content: ''; position: absolute; inset: 50% 0 auto; height: 6px; border-radius: 5px;
  transform: translateY(-50%); background: var(--panel-soft);
}
.run-bar { right: auto; height: 12px; min-width: 2px; background: color-mix(in srgb, var(--active) 70%, var(--panel)); }
.surge-window, .plot-cursor { position: absolute; inset-block: 0; }
.surge-window { min-width: 3px; background: var(--accent-soft); }
.plot-cursor { border-left: 2px dashed var(--chart-gold); }
@container overview (max-width: 860px) {
  .sample { order: 1; flex-basis: 100%; padding: 0; border: none; font-size: 13px; }
  h3 { font-size: 14px; }
  header, .sample { gap: 4px 9px; }
}
@container overview (max-width: 720px) {
  .resource-run { display: block; padding-block: 9px; }
  .run-caption { padding: 0; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; }
  .resource-task { font-size: 13px; }
  .run-track { margin: 4px 0 0 var(--resource-inset); height: 18px; }
  .run-bar { height: 9px; }
}
</style>
