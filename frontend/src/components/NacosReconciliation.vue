<template>
  <section class="surface-card reconciliations" aria-labelledby="nacos-reconciliation-title">
    <div class="receipt-heading"><h3 id="nacos-reconciliation-title">数据库配置对账</h3>
      <button class="btn" type="button" :disabled="loading || Boolean(busy)" @click="load">刷新记录</button>
    </div>
    <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
    <p v-if="unreadable" class="inline-alert warning" role="status">{{ unreadable }} 条对账记录无法读取。请核对数据目录权限与原加密密钥，并从备份恢复损坏的记录。</p>
    <p v-if="!items.length && !error && !unreadable" class="hint">{{ loading ? '正在读取对账记录…' : '暂无 Nacos 数据库写入记录。' }}</p>
    <details v-for="row in items" :key="row.change_id" :open="row.status==='pending'" class="disclosure">
      <summary><span class="tag" :class="row.status==='pending'?'warning':row.status==='confirmed'?'success':'info'">{{ labels[row.status] }}</span>
        {{ row.kind==='platform'?'平台数据库':'业务数据库' }} · {{ row.name }}{{ row.name!==row.connection?' ('+row.connection+')':'' }}
      </summary>
      <div class="disclosure-body receipt">
        <p>{{ row.message }}</p>
        <dl><div><dt>目标配置版本（MD5）</dt><dd><code>{{ row.target_md5 }}</code></dd></div>
          <div><dt>最近读取的远端版本</dt><dd><code>{{ row.remote_md5 || '尚未取得' }}</code></dd></div>
          <div><dt>最近核对时间（UTC+8）</dt><dd>{{ row.checked_at || '尚未核对' }}</dd></div>
          <div><dt>两端上次确认一致（UTC+8）</dt><dd>{{ row.confirmed_at || '尚未确认' }}</dd></div></dl>
        <div v-if="row.status==='pending'" class="filter-actions">
          <button class="btn" type="button" :disabled="loading || Boolean(busy)" @click="review(row)">{{ busy===row.id?'处理中…':'重新核对' }}</button>
          <button v-if="row.can_close" class="btn" type="button" :disabled="loading || Boolean(busy)" @click="review(row,true)">保留现状并结束核对</button>
        </div>
      </div>
    </details>
  </section>
</template>
<script setup>
import {ref, watch} from 'vue';
import {api} from '../api';
const props=defineProps({active:Boolean,confirm:Function});
const labels={pending:'待核对',confirmed:'已确认',closed:'已结束'};
const items=ref([]), unreadable=ref(0), loading=ref(false), busy=ref(''), error=ref('');
async function load() {
  if (loading.value) return;
  loading.value=true;
  error.value='';
  try {
    const result=await api.nacosReconciliation();
    items.value=result.items;
    unreadable.value=result.unreadable_count || 0;
  }
  catch (e) { error.value=e.message; }
  finally { loading.value=false; }
}
async function review(row, close=false) {
  if (busy.value || loading.value) return;
  if (close && !await props.confirm({title:'结束这次配置核对？',message:'将保留当前本地登记和远端配置。需要继续同步时，请重新读取并编辑连接。',confirmText:'结束核对'})) return;
  busy.value=row.id;
  error.value='';
  try {
    const result=await api.changeNacos(close?'close-reconciliation':'reconcile',{id:row.id,change_id:row.change_id});
    items.value=items.value.map(item=>item.id===result.id?result:item)
      .sort((left,right)=>Number(right.status==='pending')-Number(left.status==='pending'));
  } catch (e) { error.value=e.message; }
  finally { busy.value=''; }
}
watch(()=>props.active, active=>{ if(active) load(); },{immediate:true});
</script>
<style scoped>
.receipt-heading,.filter-actions{display:flex;gap:12px;align-items:center;flex-wrap:wrap}.receipt-heading h3{margin-right:auto}
.reconciliations summary,.receipt dd{overflow-wrap:anywhere}.receipt{display:grid;gap:12px}.receipt dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:12px;margin:0}.receipt dt{color:var(--muted);font-size:.85em}.receipt dd{margin:4px 0 0}
</style>
