<template>
  <section class="surface-card version-storage">
    <div class="section-heading"><h3>任务版本占用</h3></div>
    <div class="filter-actions"><label class="storage-keep">每个任务至少保留最近 <input v-model.number="keep" class="input" type="number" min="20" max="500" aria-label="保留版本数" :disabled="loading" @input="reset"> 个版本</label><button class="btn" :disabled="loading || !validKeep" @click="load()">{{ loading ? '正在检查…' : '检查版本占用' }}</button></div>
    <p v-if="!validKeep" class="hint">保留版本数须为 20 至 500 的整数。</p>
    <p v-if="message" class="inline-alert success" role="status">{{ message }}</p>
    <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
    <template v-if="data"><div class="admin-metrics"><div class="mini-stat"><span>已扫描占用</span><strong>{{ size(data.bytes) }}</strong></div><div class="mini-stat"><span>其中回收站</span><strong>{{ size(data.trash_bytes) }}</strong></div><div class="mini-stat"><span>保留范围外候选</span><strong>{{ size(data.candidate_bytes) }}</strong></div></div>
      <p class="hint">{{ data.message }}</p><p v-if="data.truncated" class="inline-alert warning">本次达到扫描上限，显示已扫描部分；未完整检查的版本不会列为候选。</p>
      <template v-if="data.versions.length">
        <div class="filter-actions">
          <input type="search" class="input version-search" v-model="query" aria-label="搜索版本占用" placeholder="搜索任务编号、名称或版本号">
          <button type="button" class="btn" :disabled="!query" @click="query = ''"><ActionIcon name="close" />清空筛选</button>
        </div>
        <p class="hint">筛选仅影响下表。占用统计和清理计划不受筛选影响。</p>
        <div class="version-results">
          <span aria-live="polite">本次返回 {{ data.versions.length }} 个版本<template v-if="keyword"> · 匹配 {{ matched.length }} 个</template></span>
          <ReviewPager v-model="page" :total="matched.length" :size="pageSize" label="版本占用分页" />
        </div>
        <div v-if="visible.length" class="table-wrap storage-table">
          <table aria-label="版本占用明细">
            <thead><tr><th>任务</th><th>版本</th><th>占用</th><th>保留依据</th></tr></thead>
            <tbody>
              <tr v-for="item in visible" :key="item.pid + ':' + item.version">
                <td data-label="任务"><div>{{ item.name }}<small class="cell-subtitle">{{ item.trash ? '回收站 · ' : '' }}{{ item.pid }}</small></div></td>
                <td data-label="版本"><span class="mono">{{ item.version }}</span></td>
                <td data-label="占用">{{ size(item.bytes) }}{{ item.complete ? '' : '（部分）' }}</td>
                <td data-label="保留依据">{{ item.protected.join('、') || '保留范围外，须核对历史追溯需求' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else class="hint">本次扫描结果中没有匹配的版本。</p>
      </template>
      <p v-else class="hint">{{ data.truncated ? '本次扫描未返回版本明细。' : '尚无已管理的任务版本。' }}</p>
    </template>
    <details class="disclosure">
      <summary>清理未引用的旧版本</summary>
      <div class="disclosure-body">
        <p class="hint">需先进入维护模式，等待活动和预留执行结束并完成历史补写。在线检查不会扫描历史归档表，请先核对源码追溯需求。</p>
        <button class="btn" :disabled="loading || !validKeep" @click="previewCleanup">生成清理计划</button>
        <p v-if="planError" class="inline-alert danger" role="alert">{{ planError }}</p>
        <template v-if="plan">
          <p>候选 {{ plan.candidates.length }} 个 · {{ size(plan.bytes) }} · 每个任务至少保留最近 {{ plan.keep }} 个版本</p>
          <p v-if="plan.truncated" class="inline-alert warning">扫描不完整，不能在线清理。大规模执行历史可在停止服务后使用部署手册中的完整引用检查工具。</p>
          <p v-else-if="plan.candidates.length > 100" class="inline-alert warning">单次最多清理 100 个版本，请提高保留版本数后重新生成计划。</p>
          <p v-else-if="!plan.candidates.length" class="hint">本次没有可清理的旧版本。</p>
          <template v-else>
            <ul class="cleanup-items" aria-label="待清理版本" tabindex="0">
              <li v-for="item in plan.candidates" :key="item.pid + ':' + item.version">
                <strong>{{ item.pid }}</strong> · {{ size(item.bytes) }}<div class="mono">{{ item.version }}</div>
              </li>
            </ul>
            <label>输入“{{ plan.confirm }}”确认
              <input v-model="confirmation" class="input" aria-label="清理确认文字" :disabled="loading">
            </label>
            <button class="btn danger" :disabled="loading || !ready" @click="cleanup">执行清理计划</button>
          </template>
        </template>
      </div>
    </details>
  </section>
</template>
<script setup>
import ActionIcon from './ActionIcon.vue';
import {computed, onBeforeUnmount, ref, watch} from 'vue';
import {api} from '../api';
import ReviewPager from './ReviewPager.vue';
const props = defineProps({confirm:{type:Function, required:true}});
const plan = ref(null), confirmation = ref(''), planError = ref(''), message = ref('');
const keep = ref(20), data = ref(null), loading = ref(false), error = ref('');
const page = ref(1), pageSize = 10, query = ref('');
const keyword = computed(() => query.value.trim().toLowerCase());
const matched = computed(() => {
  const versions = data.value?.versions || [];
  const term = keyword.value;
  if (!term) return versions;
  return versions.filter(item => [item.pid, item.name, item.version].some(value => value?.toLowerCase().includes(term)));
});
const visible = computed(() => matched.value.slice((page.value - 1) * pageSize, page.value * pageSize));
watch(keyword, () => { page.value = 1; });
const validKeep = computed(() => Number.isInteger(keep.value) && keep.value >= 20 && keep.value <= 500);
const ready = computed(() => validKeep.value && plan.value?.keep === keep.value && !plan.value.truncated &&
  plan.value.candidates.length > 0 && plan.value.candidates.length <= 100 && plan.value.fingerprint &&
  confirmation.value && confirmation.value === plan.value.confirm);
const size = value => `${(value/1024**2).toFixed(1)} MiB`;
let disposed = false;
onBeforeUnmount(() => { disposed = true; });

function reset() {
  page.value = 1;
  query.value = '';
  plan.value = data.value = null;
  message.value = error.value = planError.value = confirmation.value = '';
}
async function load() {
  if (loading.value || !validKeep.value) return;
  loading.value = true;
  reset();
  try {
    data.value = await api.storage(keep.value);
  } catch (e) {
    error.value = e.message;
  } finally {
    loading.value = false;
  }
}
async function previewCleanup() {
  if (loading.value || !validKeep.value) return;
  loading.value = true;
  plan.value = null;
  confirmation.value = planError.value = error.value = message.value = '';
  try {
    plan.value = await api.cleanupPlan(keep.value);
  } catch (e) {
    planError.value = e.message;
  } finally {
    loading.value = false;
  }
}
async function cleanup() {
  if (loading.value || !ready.value) return;
  const current = plan.value;
  loading.value = true;
  try {
    const accepted = await props.confirm({
      title:'确认清理旧版本？',
      message:`将删除 ${new Set(current.candidates.map(item => item.pid)).size} 个任务的 ${current.candidates.length} 个旧版本，预计释放 ${size(current.bytes)}。`,
      details:[`每个任务至少保留最近 ${current.keep} 个版本。提交时会重新检查候选清单。`,
        '在线检查不会扫描历史归档表。请确认这些版本无需用于历史追溯。',
        '清理会删除版本目录中的代码和依赖环境，无法再从这些目录回滚。审计元数据会保留。'],
      confirmText:'确认清理', danger:true,
    });
    if (!accepted || disposed || plan.value !== current || !ready.value) return;
    const body = {keep:current.keep, fingerprint:current.fingerprint, confirm:confirmation.value};
    // 断网或中途失败也可能已删除部分目录，旧计划不能再次使用。
    reset();
    const result = await api.cleanupVersions(body);
    message.value = `已清理 ${result.cleaned.length} 个版本，释放 ${size(result.bytes)}。`;
    if (!disposed) {
      try {
        data.value = await api.storage(keep.value);
      } catch (e) {
        error.value = '版本占用刷新失败。' + e.message;
      }
    }
  } catch (e) {
    planError.value = e.message + ' 请核对版本占用后重新生成计划。';
  } finally {
    loading.value = false;
  }
}
</script>
<style scoped>
.version-storage{container:versions / inline-size;grid-template-columns:minmax(0,1fr)}
.version-storage .filter-actions,.storage-keep{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.version-storage .storage-keep input{width:88px}
.version-search{flex:1 1 240px;min-width:0}
.version-results{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;font-size:13px;color:var(--muted-strong)}
.version-storage .storage-table{max-height:none}
.storage-table table{min-width:0;table-layout:fixed;font-size:13px}
.storage-table th:nth-child(3){width:130px}
.storage-table td{overflow-wrap:anywhere}
@container versions (max-width:700px){
  .storage-table table,.storage-table tbody{display:block}
  .storage-table thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
  .storage-table tbody tr{display:grid;grid-template-columns:minmax(0,1fr);gap:6px;padding:12px 0;border-top:1px solid var(--line)}
  .storage-table td{display:grid;grid-template-columns:52px minmax(0,1fr);gap:8px;padding:0;border:0}
  .storage-table td::before{content:attr(data-label);color:var(--muted);font-size:12px}
}
.version-storage .disclosure-body,.version-storage .disclosure-body label{display:grid;gap:12px;grid-template-columns:minmax(0,1fr)}
.version-storage .disclosure-body button{justify-self:start}
.version-storage .disclosure-body input{max-width:300px}
.cleanup-items{margin:0;max-height:210px;overflow:auto;padding-left:22px;font-size:13px}
.cleanup-items li{padding:6px;overflow-wrap:anywhere}
.cleanup-items .mono{white-space:normal}
</style>
