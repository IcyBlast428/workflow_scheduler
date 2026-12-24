<template>
<details class="disclosure dispatch-settings">
<summary>任务排队与负载保护</summary>
<div class="disclosure-body">
<p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p><p v-if="message" role="status">{{ message }}</p>
<p class="hint">请求到期后按任务优先级派发，同级按到期时间排序。等待派发超过 60 秒的到期请求优先处理。</p>
<form @submit.prevent="save"><fieldset :disabled="busy || !loaded">
<div class="filter-grid">
<label>全局并发名额<input v-model.number="form.max_active" class="input" type="number" min="1" max="20"></label>
<label>长任务并发上限<input v-model.number="form.max_long_active" class="input" type="number" min="0" max="20"></label>
<label>队列最多等待请求<input v-model.number="form.max_pending" class="input" type="number" min="1" max="10000"></label>
<label>单任务最多等待请求<input v-model.number="form.max_pending_per_task" class="input" type="number" min="1" max="1000"></label>
<label>最长等待（秒）<input v-model.number="form.max_wait_seconds" class="input" type="number" min="1" max="86400"></label>
</div>
<p class="hint">自动计划还受自身允许迟到时间约束，取较短值；错峰时间计入等待期限。修改等待期限只影响新请求。环境中的并发上限仍有效；已有运行不会被中止。</p>
<p class="hint">长任务并发上限为 0 时不额外限制。设置为小于全局名额的值，可给其他任务留出名额。请在任务运行策略中标记长任务。</p>
<h4>进程启动速率</h4>
<div class="filter-grid">
  <label>启动间隔模式
    <select v-model="form.interval_mode" class="input">
      <option value="fixed">固定间隔</option>
      <option value="adaptive">自适应间隔</option>
    </select>
  </label>
  <label v-if="adaptive">自适应最短间隔
    <select v-model.number="form.adaptive_min_ms" class="input">
      <option :value="500">500 毫秒</option>
      <option :value="250">250 毫秒</option>
      <option :value="100">100 毫秒</option>
    </select>
  </label>
  <label v-else>相邻进程启动间隔（毫秒）<input v-model.number="form.start_interval_ms" class="input" type="number" min="100" max="60000" required></label>
</div>
<p v-if="adaptive" class="hint">从 1000 毫秒起步。持续有任务等待启动时，每连续 3 次采样低于阈值可加快一档。负载过高、连接池繁忙或采样失效时回到 1000 毫秒。切回固定模式会沿用 {{ form.start_interval_ms }} 毫秒。</p>
<p class="hint" v-if="loaded">按{{ adaptive ? '最短' : '固定' }}间隔估算，理论上限 {{ rate }} 次/分。实际启动数还受任务耗时、并发名额和资源保护限制。</p>
<h4>启动保护</h4>
<label class="checkbox-row"><input v-model="form.load_protection" type="checkbox">主机持续高负载时暂缓启动</label>
<div v-if="adaptive || form.load_protection" class="filter-grid"><label>{{ adaptive ? 'CPU 高负载阈值（%）' : 'CPU 暂缓阈值（%）' }}<input v-model.number="form.cpu_high" class="input" type="number" min="20" max="99"></label><label>{{ adaptive ? '内存高负载阈值（%）' : '内存暂缓阈值（%）' }}<input v-model.number="form.memory_high" class="input" type="number" min="20" max="99"></label></div>
<p v-if="adaptive" class="hint">任一指标达到阈值即降速。只有 CPU 低于阈值 10 个百分点且内存低于阈值 5 个百分点，才允许使用短于 500 毫秒的间隔。{{ form.load_protection ? '' : '未勾选暂缓启动时，高负载只降速。' }}</p>
<p v-if="form.load_protection" class="hint">连续 3 次高负载采样后暂停启动。CPU 低于阈值 10 个百分点、内存低于阈值 5 个百分点，连续 3 次后恢复。采样异常时等待。此保护不能限制已运行任务的 CPU，重任务可另设 systemd 资源配额。</p>
<label>数据盘最低剩余空间（MiB）<input v-model.number="form.disk_min_mb" class="input" type="number" min="0" max="10485760"></label>
<p class="hint">设为 0 时只保留平台原有磁盘检查。开启后，空间不足或采样失效时暂缓新启动，空间不足后连续 3 次达标再恢复。</p>
<h4>队列积压预警</h4>
<div class="filter-grid">
<label>排队容量使用率（%）<input v-model.number="form.backlog_percent" class="input" type="number" min="0" max="100"></label>
<label>最长等待预警（秒）<input v-model.number="form.backlog_wait_seconds" class="input" type="number" min="0" max="86400"></label>
</div>
<p class="hint">任一指标达到阈值即在页面提醒，0 表示关闭该项。最长等待从入队算起，包含错峰和重试延迟。生产环境可配置通知接收人，连续 3 次采样超限后告警，恢复后再通知一次。</p>
<button class="btn primary" style="justify-self:start" type="submit">保存排队策略</button>
</fieldset></form>
</div></details>
</template>
<script setup>
import { computed,ref,onMounted,onBeforeUnmount } from 'vue';
import { api } from '../api';
import { useUnsavedChanges } from '../composables/useUnsavedChanges';
const form=ref({}),error=ref(''),message=ref(''),loaded=ref(false),busy=ref(false);
const adaptive = computed(() => form.value.interval_mode === 'adaptive');
const rate = computed(() => {
  const ms = adaptive.value ? form.value.adaptive_min_ms : form.value.start_interval_ms;
  return ms >= 100 && ms <= 60000 ? +(60000 / ms).toFixed(2) : '—';
});
const {saved}=useUnsavedChanges(()=>form.value,()=>loaded.value);
let alive=true;
async function save(){busy.value=true;error.value='';try{form.value=await api.saveOperationalPolicy('dispatch',form.value);saved();message.value='排队策略已保存；已有任务继续运行。';}catch(e){error.value=e.message;}finally{busy.value=false;}}
onMounted(async()=>{try{const value=await api.operationalPolicy('dispatch');if(alive){form.value={interval_mode:'fixed',adaptive_min_ms:250,...value};loaded.value=true;saved();}}catch(e){if(alive)error.value=e.message;}});
onBeforeUnmount(()=>{alive=false;});
</script>
<style scoped>
.dispatch-settings fieldset{display:grid;gap:16px;margin:0;padding:0;border:0;min-width:0}
.dispatch-settings label{display:grid;gap:8px;min-width:0}
.dispatch-settings select{width:100%;min-width:0}
.dispatch-settings .checkbox-row{display:flex}
.dispatch-settings .filter-grid{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(180px,1fr))}
.dispatch-settings p{margin:0}
</style>
