<template>
  <section class="surface-card log-storage">
    <div class="section-heading"><h3>执行日志清理</h3><p>按结束时间保留日志，每批最多清理 500 条；执行记录、统计和历史摘要保留。不会清理运行中、排队中或尚未完成历史保存的执行。</p></div>
    <div class="filter-actions"><label class="retention-field">日志至少保留（天）<input v-model.number="days" class="input" type="number" min="7" max="3650" :disabled="busy" @input="invalidate" /></label><button class="btn" :disabled="busy || !validDays" @click="preview">{{ busy ? '处理中…' : '预览日志清理' }}</button></div>
    <p v-if="!validDays" class="hint">保留天数须为 7 至 3650 的整数。</p>
    <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
    <p v-if="message" class="inline-alert success" role="status">{{ message }}</p>
    <template v-if="plan">
      <div class="admin-metrics"><div class="mini-stat"><span>本批可清理</span><strong>{{ plan.count }} 条</strong></div><div class="mini-stat"><span>预计释放</span><strong>{{ size(plan.bytes) }}</strong></div><div class="mini-stat"><span>已检查执行</span><strong>{{ plan.inspected }} 条</strong></div></div>
      <p class="hint">结束时间早于 {{ plan.cutoff.split('.')[0] }}。{{ plan.missing }} 条日志为空或文件已不存在，仅更新清理标记。后台现有自动保留期为 {{ plan.automatic_retention_days }} 天，由运维部署配置管理；此处预览不改变自动保留期。</p>
      <p v-if="plan.partial" class="inline-alert warning">本次为有上限的分批检查，并非全部日志占用；完成本批后请再次预览。</p>
      <p v-if="plan.skipped" class="hint">已跳过 {{ plan.skipped }} 条不满足条件或路径无法安全清理的执行。</p>
      <template v-if="plan.count"><p>删除的日志文件不可恢复，需要留档请先备份。计划十分钟有效。</p><label>输入“{{ plan.confirm }}”确认<input v-model="confirmation" class="input" aria-label="日志清理确认文字" :disabled="busy" /></label><button class="btn danger" :disabled="busy || confirmation!==plan.confirm" @click="cleanup">清理本批执行日志</button></template>
      <p v-else class="hint">本次检查未发现可清理日志。</p>
    </template>
  </section>
</template>
<script setup>
import {computed, onBeforeUnmount, ref} from 'vue';
import {api} from '../api';
const days=ref(90),plan=ref(null),confirmation=ref(''),error=ref(''),message=ref(''),busy=ref(false);
const size=value=>`${(value/1024**2).toFixed(1)} MiB`;
const validDays = computed(() => Number.isInteger(days.value) && days.value >= 7 && days.value <= 3650);
let expiryTimer, expiresAt, disposed = false;
function invalidate() {
  clearTimeout(expiryTimer);
  plan.value = null;
  confirmation.value = message.value = error.value = '';
}
function expire() {
  invalidate();
  error.value = '日志清理计划已过期，请重新预览。';
}
async function preview() {
  if (busy.value || !validDays.value) return;
  busy.value = true;
  invalidate();
  // 与服务端签名的 600 秒有效期一致，提交时再检查一次，避免后台标签页延迟触发计时器。
  expiresAt = Date.now() + 600000;
  try {
    const result = await api.logStorage(days.value);
    if (disposed) return;
    plan.value = result;
    if (result.count) expiryTimer = setTimeout(expire, expiresAt - Date.now());
  } catch (e) {
    error.value = e.message;
  } finally {
    busy.value = false;
  }
}
async function cleanup() {
  if (busy.value || !plan.value?.count || confirmation.value !== plan.value.confirm) return;
  if (Date.now() >= expiresAt) return expire();
  const body = {token:plan.value.token, confirm:confirmation.value};
  busy.value = true;
  invalidate();
  try {
    const result = await api.cleanLogs(body);
    message.value = `已清理 ${result.count} 条，释放 ${size(result.bytes)}。${result.skipped} 条发生变化或无法处理，已跳过。可再次预览下一批。`;
  } catch (e) {
    error.value = e.message + ' 请核对清理结果后重新预览。';
  } finally {
    busy.value = false;
  }
}
onBeforeUnmount(() => {
  disposed = true;
  clearTimeout(expiryTimer);
});
</script>
<style scoped>.log-storage{margin-bottom:24px}.log-storage .input{max-width:300px}.log-storage .retention-field{display:grid;gap:8px;flex:0 0 190px}.retention-field .input{width:120px}.log-storage .filter-actions{align-items:end;flex-wrap:wrap}.log-storage>label{display:grid;gap:8px;margin:12px 0}.log-storage p{line-height:1.7}</style>
