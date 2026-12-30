<template>
  <section class="trial-feedback" aria-label="候选版本试运行">
    <div class="trial-head">
      <strong>{{ receipt ? '本次试运行' : '所选版本试运行' }}</strong>
      <span class="tag" role="status" :class="status.tone">{{ status.label }}</span>
    </div>
    <p v-if="firstRelease" class="hint">首次发布前可试运行。试运行不会发布代码或启用调度。</p>
    <dl class="trial-identifiers">
      <div><dt>代码版本</dt><dd>{{ version }}</dd></div>
      <div v-if="request || (receipt?.id && !receipt.uncertain)"><dt>请求编号</dt><dd>{{ request?.id || receipt.id }}</dd></div>
      <div v-if="run"><dt>执行编号</dt><dd>{{ run.run_id }}</dd></div>
    </dl>
    <p v-if="request" class="hint">{{ receipt ? '提交' : '最近一次提交' }} {{ displayDateTime(request.created_at) }}
      <template v-if="request.status === 'pending' && request.expires_at"> · 等待截止 {{ displayDateTime(request.expires_at) }}</template>
    </p>
    <p v-if="failure" class="inline-alert danger" role="alert">{{ failure }}</p>
    <p v-else-if="request?.message || run?.reason" class="hint">{{ run?.reason || request.message }}</p>
    <p v-if="status.next" class="next">{{ status.next }}</p>
    <div class="filter-actions">
      <button v-if="run" class="btn primary" :disabled="locked" @click="$emit('execution',run.run_id)">查看试运行日志</button>
      <button class="btn" :disabled="locked || reading" @click="$emit('refresh')">刷新试运行状态</button>
      <button v-if="failure || status.tone === 'danger' || request?.status === 'unknown'" class="btn"
        :disabled="locked" @click="$emit('settings')">查看设置与请求</button>
      <button class="btn" :disabled="!canSubmit" @click="submit">使用测试连接试运行此版本</button>
    </div>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { api } from '../api.js';
import { createRequestId } from '../requestId.js';
import { displayDateTime } from '../timebase.js';
import { statusLabel } from '../executionLabels.js';

const props = defineProps({
  pid: String, version: String, firstRelease: Boolean, locked: Boolean,
  snapshot: Object, receipt: Object, evidence: Object,
});
const emit = defineEmits(['execution', 'refresh', 'submit', 'settings']);
function requestedVersion(context) {
  try { return (typeof context === 'string' ? JSON.parse(context) : context)?.version; }
  catch { return null; }
}
// A previous successful trial can satisfy the release gate, never a new request.
const request = computed(() => {
  if (props.receipt && !props.receipt.id) return;
  return props.snapshot.items?.find(row => row.pid === props.pid && row.kind === 'trial'
    && (!props.receipt || row.id === props.receipt.id) && requestedVersion(row.context) === props.version);
});
const run = ref(null), loading = ref(false), readError = ref(''), idError = ref('');
watch(request, async (row, previous, onCleanup) => {
  let current = true;
  onCleanup(() => { current = false; });
  run.value = null;
  readError.value = '';
  loading.value = Boolean(row?.run_id);
  if (row?.id) api.acknowledgeTrial(props.pid, props.version, row.id);
  if (!row?.run_id) return;
  try {
    const { record } = await api.execution(row.run_id);
    if (!current) return;
    if (record?.run_id !== row.run_id || record.pid !== props.pid || record.source !== 'trial'
      || record.requested_version !== props.version || (record.request_id && record.request_id !== row.id)) {
      throw new Error('执行记录与当前试运行不匹配。');
    }
    run.value = record;
  } catch (error) {
    if (current) readError.value = '读取执行记录失败。' + error.message;
  } finally {
    if (current) loading.value = false;
  }
}, { immediate: true });
const reading = computed(() => props.snapshot.loading || loading.value);
const failure = computed(() => idError.value || readError.value || props.snapshot.error
  || (!request.value && props.receipt?.error));
const waiting = {
  pending: ['待派发', '请求已排队，等待调度器分配名额。可刷新查看进度。'],
  dispatching: ['派发中', '等待调度器返回执行编号，请勿重复提交。'],
  accepted: ['已接收', '尚未读到实际执行结果，请刷新核实。'],
  unknown: ['派发待核对', '请先在执行队列核对是否已启动，避免重复执行。'],
};
const stopped = {
  expired: ['等待超时', '请检查队列容量及等待时限。'],
  cancelled: ['请求已取消', '如仍需试运行，请核对设置后重新提交。'],
  rejected: ['派发未接收', '请根据提示检查运行策略及候选版本。'],
  reviewed: ['已人工结案', '人工结案不能证明试运行成功，请核对执行记录。'],
};
const result = (label, next = '', tone = 'info') => ({ label, next, tone });
const status = computed(() => {
  if (reading.value) return result('正在核实…');
  if (readError.value || props.snapshot.error) return result('读取失败', '请刷新试运行状态核实，刷新不会提交新的请求。', 'danger');
  if (!request.value) {
    if (props.receipt?.uncertain) return result('提交结果未确认', '请先刷新并核对执行请求，避免重复提交。', 'warning');
    if (props.receipt?.error) return result('提交被拒绝', '请根据提示检查试运行设置和队列容量。', 'danger');
    if (props.receipt) return result('请求已保存', '最近 100 条执行请求中尚未找到匹配记录，请刷新核实。', 'warning');
    if (props.evidence?.passed) return result('已有成功试运行', '发布检查已核实历史执行 ' + props.evidence.run_id + '。', 'success');
    return result('暂无匹配请求', '此任务最近 100 条执行请求中没有找到该版本的试运行。');
  }
  if (!run.value) {
    const key = request.value.status;
    if (waiting[key]) return result(...waiting[key], 'warning');
    if (stopped[key]) return result(...stopped[key], 'danger');
    return result('请求状态待核实', '请查看执行请求。', 'warning');
  }
  const { status, run_id } = run.value;
  if (status === 'success') return result('试运行成功', props.evidence?.run_id === run_id
    ? '发布检查已识别该记录，请核对其余发布条件。' : '请刷新发布检查，核实该版本的试运行条件。', 'success');
  if (['queued', 'running'].includes(status)) return result(statusLabel(status), '查看实时日志或刷新试运行状态。', 'active');
  return result(statusLabel(status), '请查看日志并核对候选代码、依赖与测试连接。', 'danger');
});
const canSubmit = computed(() => !props.locked && !reading.value && !readError.value && !props.snapshot.error
  && (!request.value ? !props.receipt?.id || props.receipt.uncertain : (run.value ? !['queued', 'running'].includes(run.value.status) : Boolean(stopped[request.value.status]))));
function submit() {
  if (!canSubmit.value) return;
  idError.value = '';
  try {
    const id = props.receipt?.uncertain && !request.value ? props.receipt.id : createRequestId();
    emit('submit', id);
  } catch (error) { idError.value = error.message; }
}
defineExpose({ canSubmit });
</script>

<style scoped>
.trial-feedback { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; padding-top: 14px; border-top: 1px solid var(--line); font-size: 13px; }
.trial-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.trial-identifiers { margin: 0; display: grid; gap: 5px; }
.trial-identifiers > div { display: grid; grid-template-columns: 62px minmax(0,1fr); gap: 6px; }
dt { color: var(--muted); }
dd { margin: 0; font-family: var(--font-mono, monospace); overflow-wrap: anywhere; }
.hint, .next { color: var(--muted-strong); line-height: 1.6; }
.filter-actions { flex-wrap: wrap; }
</style>
