<template>
<section class="panel execution-queue" aria-label="执行队列">
  <div class="panel-body">
    <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p><p v-if="message" role="status">{{ message }}</p>
    <div class="queue-summary" aria-label="队列概况">
      <div class="mini-stat"><span>等待派发</span><strong>{{ state.counts?.pending || 0 }}</strong></div>
      <div class="mini-stat"><span>占用名额 / 上限</span><strong>{{ state.active || 0 }} / {{ state.max_active || '—' }}</strong></div>
      <div class="mini-stat"><span>当前最长等待</span><strong>{{ waiting(state.oldest_wait_seconds) }}</strong></div>
      <div class="mini-stat"><span>近 24 小时等待超时</span><strong>{{ state.counts?.expired || 0 }}</strong></div>
    </div>
    <div v-if="state.reason" class="queue-health"><span class="tag warning">{{ state.reason }}</span><span>CPU {{ percent(state.cpu_percent) }} · 内存 {{ percent(state.memory_percent) }}</span></div>
    <form class="queue-filters" @submit.prevent="search">
      <label>任务名称或 ID<input v-model.trim="query" class="input" maxlength="200" placeholder="查找任务"></label>
      <label>请求状态<select v-model="status" class="select" aria-label="请求状态"><option value="">全部状态</option><option v-for="(label,value) in statuses" :key="value" :value="value">{{ label }}</option></select></label>
      <div class="filter-actions">
        <button class="btn primary" type="submit">查询</button>
        <button class="btn" type="button" @click="reset">清空筛选</button>
        <button class="btn" type="button" :disabled="loading" @click="load()">{{ loading ? '刷新中…' : '刷新队列' }}</button>
      </div>
    </form>
    <p class="hint">终态请求保留 7 天，待核对请求持续保留。已派发表示已交给执行器。</p>
    <div class="table-wrap">
      <table class="queue-table">
        <thead><tr><th>任务 / 类型</th><th>状态</th><th>等待时长 / 最晚启动</th><th>等待原因或结果说明</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="item in state.items || []" :key="item.id">
            <td><button class="task-name-link" :title="item.pid" @click="$emit('detail',item.pid)">{{ item.task_name }}</button><small class="cell-subtitle" :title="item.id">{{ kinds[item.kind] || item.kind }} · {{ shortRequestId(item.id) }}</small></td>
            <td><span class="tag" :class="tone(item.status)">{{ statuses[item.status] || item.status }}</span></td>
            <td>{{ item.wait_seconds == null ? '—' : waiting(item.wait_seconds) }}<small class="cell-subtitle">{{ item.kind === 'direct' ? '即时提交' : displayDateTime(item.expires_at, '旧请求未设期限') }}</small></td>
            <td>{{ requestMessage(item) }}</td>
            <td><div class="filter-actions">
              <button v-if="item.status==='pending'" class="btn" :disabled="busy===item.id" @click="cancel(item)">取消请求</button>
              <button v-if="item.status==='unknown'" class="btn" @click="reviewing=item">核对执行</button>
              <button v-if="item.run_id" class="btn" @click="$emit('execution',item.run_id)">查看执行</button>
            </div></td>
          </tr>
        </tbody>
      </table>
    </div>
    <DispatchReview v-if="reviewing" :key="reviewing.id" :item="reviewing" :confirm="confirm" @close="reviewing=null" @resolved="reviewed" />
    <p v-if="loaded && !state.items?.length" class="empty-state">{{ applied.query || applied.status ? '没有匹配的请求，可清空筛选重试。' : '暂无执行请求。' }}</p>
    <div class="filter-actions queue-pagination"><span class="hint">共 {{ state.total || 0 }} 条 · 第 {{ state.page || 1 }} / {{ Math.max(1,Math.ceil((state.total || 0)/25)) }} 页</span><button class="btn" :disabled="loading || (state.page || 1)<=1" @click="go(-1)">上一页</button><button class="btn" :disabled="loading || (state.page || 1)*25 >= (state.total || 0)" @click="go(1)">下一页</button></div>
    <DispatchCapacity v-if="state.capacity" :report="state.capacity" />
  </div>
</section>
</template>
<script setup>
import { ref,onMounted,onBeforeUnmount } from 'vue';
import {useRefreshLoop} from '../composables/useRefreshLoop.js';
import {cancelRequestPrompt, shortRequestId} from '../composables/useTaskActions.js';
import DispatchReview from './DispatchReview.vue';
import { api } from '../api';
import { displayDateTime } from '../timebase';
import DispatchCapacity from './DispatchCapacity.vue';
const props=defineProps({confirm:Function,active:{type:Boolean,default:true}});defineEmits(['execution','detail']);
const state=ref({}),error=ref(''),message=ref(''),loading=ref(false),busy=ref(''),query=ref(''),status=ref('');
const applied=ref({query:'',status:'',page:1}),loaded=ref(false);let alive=true,generation=0,inFlight=false;
const statuses={pending:'等待派发',dispatching:'派发中',accepted:'已派发',expired:'等待超时',rejected:'未接收',unknown:'待人工核对',reviewed:'已人工结案',cancelled:'已取消'};
const reviewing=ref(null);
async function reviewed(result){reviewing.value=null;message.value=result.message;await load();}
const kinds={direct:'手动执行',scheduled:'自动计划',manual:'参数化执行',trial:'试运行',retry:'重试',backfill:'补跑',replay:'历史重跑'};
const waiting=value=>value==null?'—':value<60?value+' 秒':Math.floor(value/60)+' 分 '+value%60+' 秒';
const percent=value=>value==null?'待采样':value+'%';
const tone=status=>({pending:'warning',dispatching:'active',expired:'danger',rejected:'danger',unknown:'warning',accepted:'info',cancelled:'info'})[status];
function requestMessage(item) {
  if (item.status === 'pending' && item.message === state.value.reason) return '—';
  return item.message || '—';
}
async function load(silent=false){if(silent===true && inFlight)return;const seq=++generation;inFlight=true;if(silent!==true)loading.value=true;try{const value=await api.dispatchStatus({...applied.value,capacity:1});if(!alive || seq!==generation)return;state.value=value;loaded.value=true;applied.value.page=value.page;error.value='';}catch(e){if(alive && seq===generation)error.value=e.message;return false;}finally{if(alive && seq===generation){loading.value=false;inFlight=false;}}}
function search(){applied.value={query:query.value,status:status.value,page:1};load();}
function reset(){query.value='';status.value='';search();}
function go(delta){applied.value={...applied.value,page:(state.value.page || 1)+delta};load();}
async function cancel(item){
  if(!await props.confirm(cancelRequestPrompt(item, kinds[item.kind])))return;
  busy.value=item.id;
  try{
    await api.cancelExecutionRequest(item.id);
    message.value=`请求 ${shortRequestId(item.id)} 已取消。`;
    await load();
  }catch(e){error.value=e.message;return false;}finally{busy.value='';}
}
function refresh(event){if(props.active)load(event?.detail?.silent===true);}
useRefreshLoop({load:()=>load(loaded.value),enabled:()=>props.active && !busy.value});
onMounted(()=>{window.addEventListener('wfs:matrix-refresh',refresh);});onBeforeUnmount(()=>{alive=false;generation++;window.removeEventListener('wfs:matrix-refresh',refresh);});
</script>
<style scoped>
.execution-queue p{margin:0}.queue-summary{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}.queue-summary strong{font-size:23px}.queue-health{display:flex;gap:12px;flex-wrap:wrap;align-items:center;font-size:13px}.queue-filters{display:grid;grid-template-columns:minmax(180px,1fr) minmax(160px,.6fr) auto;gap:16px;align-items:end}.queue-filters label{display:grid;gap:8px}.queue-table{min-width:850px}.queue-table td{max-width:300px;overflow-wrap:anywhere}.queue-table .filter-actions{flex-wrap:wrap}.queue-pagination{justify-content:flex-end}.queue-pagination>span{margin-right:auto}@media(max-width:760px){.queue-summary{grid-template-columns:1fr 1fr}.queue-filters{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.queue-filters>.filter-actions{grid-column:1/-1}.queue-summary strong{font-size:20px}}
</style>
