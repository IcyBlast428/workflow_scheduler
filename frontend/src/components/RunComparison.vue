<template>
  <section class="run-comparison" aria-label="历史对比" :aria-busy="loading">
    <div v-if="loading" class="hint" role="status">正在读取参考执行…</div>
    <div v-else-if="failed" class="inline-alert danger" role="alert">
      <strong>参考执行加载失败</strong>
      <button class="btn" type="button" @click="load">重试</button>
    </div>
    <div v-else-if="!reference" class="empty-state compact">
      <strong>暂无可对比的正式执行</strong>
      <span>同一任务的近期记录中没有其他已结束的正式执行。</span>
    </div>
    <template v-else>
      <label class="reference-picker">
        参考执行
        <select aria-label="参考执行" :value="reference.id" @change="selected = $event.target.value">
          <option v-for="item in candidates" :key="item.id" :value="item.id">
            {{ formatTime(item.end) }} · {{ statusLabel(item.status) }} · {{ item.source || '来源未记录' }} · {{ item.id.slice(0, 12) }}
          </option>
        </select>
      </label>
      <div class="comparison-summary" role="status">
        <strong>{{ durationChange }}</strong>
        <span v-if="reference.end != null && current.end != null && reference.end > current.end">参考执行比本次更晚结束。</span>
        <span class="hint">按结束时间列出近期正式执行。未记录的字段不判断差异。</span>
      </div>
      <table aria-label="执行对比">
        <thead><tr><th scope="col">对比项</th><th scope="col">参考执行</th><th scope="col">本次执行</th></tr></thead>
        <tbody>
          <tr v-for="row in rows" :key="row.key" :class="{ changed: row.changed }">
            <th scope="row">{{ row.label }}<small v-if="row.changed">有变化</small></th>
            <td v-for="run in [reference, current]" :key="run.id">
              <span v-if="row.key === 'status'" class="tag" :class="statusClass(run.status)">{{ statusLabel(run.status) }}</span>
              <span v-else :class="{ mono: row.version }">{{ row.format(run[row.key]) }}</span>
            </td>
          </tr>
        </tbody>
      </table>
    </template>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue';
import { api } from '../api.js';
import { canCompareExecution, executionSource, statusClass, statusLabel } from '../executionLabels.js';
import { displayDateTime, timestamp } from '../timebase.js';

const props = defineProps({
  runId: { type: String, required: true },
  record: { type: Object, required: true },
  preferredId: String,
  runs: Array,
});
const candidates = shallowRef([]);
const selected = ref('');
const loading = ref(false);
const failed = ref(false);
let generation = 0;

function reasonCategory(run) {
  // 异常文本可能夹带参数、路径或连接信息。这里只返回预定义类别。
  const reason = typeof run.reason === 'string' ? run.reason.slice(0, 1024) : '';
  if (run.status === 'success') return null;
  if (run.status === 'failed' && /^Process exited with code -?\d+\./i.test(reason)) return '进程异常退出';
  if (/^Task exceeded TIMEOUT_SECONDS=/.test(reason)) return '执行超时';
  if (/^Could not enqueue execution\./.test(reason)) return '提交执行失败';
  if (/^启动前检查失败/.test(reason)) return '启动前检查失败';
  if (/^维护模式/.test(reason)) return '维护模式';
  if (/并发名额已满/.test(reason)) return '并发已满';
  return {
    timed_out: '超时或资源终止', interrupted: '执行中断', cancelled: '执行已取消',
    missed: '错过调度窗口', skipped: '任务未启动',
  }[run.status] || null;
}
function version(value) {
  return typeof value === 'string' && /^[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,127}$/.test(value)
    && value !== 'unknown' ? value : null;
}
function time(value) {
  const instant = typeof value === 'string' ? timestamp(value) : NaN;
  return Number.isFinite(instant) ? instant : null;
}
function snapshot(run, id) {
  const start = time(run.start_time);
  const end = time(run.end_time);
  const code = run.code_version || {};
  return {
    id, start, end, created: time(run.created_at), status: run.status,
    source: run.replay_of || ['manual', 'scheduled', 'retry', 'backfill'].includes(run.source)
      ? executionSource(run) : null,
    elapsed: start != null && end != null && end >= start && !['skipped', 'missed'].includes(run.status)
      ? end - start : null,
    reason: reasonCategory(run),
    exit: ['success', 'failed'].includes(run.status) && Number.isSafeInteger(run.state) ? run.state : null,
    release: version(code.task_release),
    revision: Number.isSafeInteger(run.schedule_revision) && run.schedule_revision > 0 ? run.schedule_revision : null,
    entry: version(code.entry_sha256),
    dependencies: version(code.dependency_sha256),
    sdk: version(code.shared_sdk_sha256),
  };
}
const current = computed(() => {
  const run = props.record;
  if (!canCompareExecution(run, props.runId)) return null;
  return snapshot(run, props.runId);
});

async function load() {
  const seq = ++generation;
  selected.value = '';
  candidates.value = [];
  failed.value = false;
  loading.value = Boolean(current.value);
  if (!current.value) return;
  const pid = props.record.pid;
  try {
    const records = props.runs ?? await api.runs(pid);
    if (seq !== generation) return;
    if (!Array.isArray(records)) {
      failed.value = true;
      return;
    }
    const seen = new Set([props.runId]);
    const options = [];
    for (const run of records) {
      if (!canCompareExecution(run) || run.pid !== pid || seen.has(run.run_id)) continue;
      seen.add(run.run_id);
      options.push(snapshot(run, run.run_id));
    }
    candidates.value = options.sort((a, b) => (b.end ?? -Infinity) - (a.end ?? -Infinity));
  } catch {
    if (seq === generation) failed.value = true;
  } finally {
    if (seq === generation) loading.value = false;
  }
}
watch([() => props.runId, () => props.record?.pid, () => Boolean(current.value), () => props.runs], load, { immediate: true });
onBeforeUnmount(() => { generation++; });

const reference = computed(() => {
  if (!current.value) return null;
  const before = current.value.start ?? current.value.created ?? current.value.end;
  const earlier = item => before != null && item.end != null && item.end < before;
  const options = candidates.value;
  return options.find(item => item.id === selected.value)
    || options.find(item => item.id === props.preferredId)
    || options.find(item => earlier(item) && item.status === 'success')
    || options.find(earlier)
    || options[0];
});
const formatTime = value => value == null ? '未记录' : displayDateTime(new Date(value).toISOString());
const seconds = value => value == null ? '未记录' : `${value / 1000} 秒`;
const durationChange = computed(() => {
  if (current.value.elapsed == null || reference.value.elapsed == null) return '耗时无法比较';
  const delta = current.value.elapsed - reference.value.elapsed;
  if (!delta) return '耗时相同';
  return `本次${delta > 0 ? '多用' : '少用'} ${seconds(Math.abs(delta))}`;
});
const fields = [
  ['status', '结果'], ['source', '来源'], ['elapsed', '执行耗时', seconds],
  ['start', '开始时间', formatTime], ['end', '结束时间', formatTime],
  ['reason', '原因类别'], ['exit', '退出码'], ['release', '任务版本'], ['revision', '配置版本'],
  ['entry', '入口文件摘要'], ['dependencies', '依赖摘要'], ['sdk', '公共 SDK 摘要'],
];
const rows = computed(() => fields.flatMap(([key, label, format]) => {
  const a = reference.value[key], b = current.value[key];
  if (a == null && b == null && ['entry', 'dependencies', 'sdk'].includes(key)) return [];
  const changed = format !== formatTime && a != null && b != null && a !== b;
  return [{ key, label, changed, version: ['release', 'entry', 'dependencies', 'sdk'].includes(key),
    format: format || (value => value ?? '未记录') }];
}));
</script>

<style scoped>
.run-comparison { display: grid; gap: 12px; grid-template-columns: minmax(0, 1fr); min-width: 0; }
.reference-picker { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 12px; align-items: center; font-weight: 600; }
.reference-picker select { min-width: 0; font-weight: 400; text-overflow: ellipsis; }
.comparison-summary { display: flex; align-items: center; gap: 6px 16px; flex-wrap: wrap; color: var(--muted-strong); }
.comparison-summary strong { color: var(--brand-strong); }
.comparison-summary .hint { font-size: 13px; }
table { table-layout: fixed; min-width: 0; font-variant-numeric: tabular-nums; }
th, td { position: static; padding: 10px 12px; overflow-wrap: anywhere; vertical-align: middle; }
thead th:first-child { width: 24%; }
tbody th { background: transparent; }
.changed th { color: var(--brand-strong); }
.changed small { display: inline-block; margin-inline-start: 6px; font-weight: 400; }
.changed td:last-child { background: var(--brand-soft); }
.tag { white-space: normal; }
@container (max-width: 540px) {
  .reference-picker { grid-template-columns: minmax(0, 1fr); gap: 6px; }
  th, td { padding: 8px 5px; font-size: 13px; }
  .changed small { display: block; margin-inline-start: 0; }
  .tag { padding: 3px 5px; }
}
</style>
