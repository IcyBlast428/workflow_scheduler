<template>
<section class="task-operations" aria-label="任务运行策略">
<header class="policy-state"><h3>运行策略</h3>
  <span v-if="loaded" class="tag" :class="dirty ? 'warning' : 'info'">{{ dirty ? '有未保存的修改' : form.revision ? '已保存版本 ' + form.revision : '默认策略' }}</span>
</header>
<p class="hint">调度配置与运行策略分别保存。重试与补跑默认关闭，请勿在运行参数中填写密码或令牌。</p>
<p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p><p v-if="message" role="status">{{ message }}</p>
<form @submit.prevent="save"><fieldset :disabled="busy || !loaded">
<label class="checkbox-row"><input v-model="form.idempotent" type="checkbox">已核实此任务可安全重复执行</label>
<label class="checkbox-row"><input v-model="form.retry_enabled" type="checkbox" :disabled="!form.idempotent">脚本失败后自动重试（超时、取消和中断不自动重试）</label>
<div class="filter-grid"><label>最多重试次数<input v-model.number="form.retry_limit" class="input" type="number" min="0" max="3"></label><label>首次重试等待（秒）<input v-model.number="form.retry_delay" class="input" type="number" min="10" max="86400"></label><label>每日期望完成时间<input v-model="form.expected_by" class="input" type="time"></label><label>长时间运行提醒（分钟）<input v-model.number="form.slow_minutes" class="input" type="number" min="1" max="10080"></label></div>
<label>允许错峰的最大延迟（秒）<input v-model.number="form.stagger_seconds" class="input" type="number" min="0" max="300"></label><p class="hint">0 表示不主动错峰。大于 0 时按任务标识固定偏移；原计划时间保留，排队与错峰合计不能超过允许迟到窗口。需要准点触发的任务请保持 0。</p>
<details class="disclosure">
  <summary>排队优先级与积压合并</summary>
  <div class="disclosure-body operational-stack">
    <label>排队优先级
      <select v-model.number="form.queue_priority" class="select">
        <option :value="1">高 · 关键任务</option>
        <option :value="0">普通</option>
        <option :value="-1">低 · 可延后任务</option>
      </select>
    </label>
    <p class="hint">调整后对等待中的请求生效。只改变到期后的派发顺序，不抢占运行中的任务。</p>
    <label class="checkbox-row"><input v-model="form.long_task" type="checkbox">标记为长任务，计入长任务并发上限</label>
    <label class="checkbox-row"><input v-model="form.merge_pending" type="checkbox">合并积压的自动计划，只执行最新一次</label>
    <p class="hint" :class="{ 'merge-warning': form.merge_pending }">仅适合只需最新结果的任务。相同日期、版本、配置和参数下，已到期的较早自动计划会标为已合并。逐笔处理或每次都必须执行的任务请勿开启。手动、补跑、重试和已派发的请求不参与合并。</p>
  </div>
</details>
<details class="disclosure">
  <summary>超时、停机漏调与连续失败保护</summary>
  <div class="disclosure-body operational-stack">
    <label>派发后启动时限（秒）<input v-model.number="form.launch_timeout_seconds" class="input" type="number" min="0" max="86400"></label>
    <p class="hint">0 表示沿用原启动期限。设置后取两个期限中较早的一个。任务的执行超时从进程创建成功开始计算。</p>
    <label>停机漏调处理
      <select v-model="form.missed_policy" class="select">
        <option value="record">仅记录错过</option>
        <option value="latest" :disabled="!form.idempotent">只补最近一次</option>
        <option value="daily" :disabled="!form.idempotent">按业务日期补跑</option>
        <option value="confirm" :disabled="!form.idempotent">人工确认后补最近一次</option>
      </select>
    </label>
    <label v-if="form.missed_policy==='daily'">最多补跑日期数<input v-model.number="form.missed_limit" class="input" type="number" min="1" max="7"></label>
    <p class="hint">仅核对上次保存的计划，最多回看 7 天。补跑需声明可安全重复执行，按北京时间取原计划日期。需确认的记录显示在下方执行请求中。</p>
    <div class="filter-grid">
      <label>连续失败提醒次数<input v-model.number="form.failure_warn" class="input" type="number" min="1" max="999"></label>
      <label>升级为严重告警的次数<input v-model.number="form.failure_high" class="input" type="number" min="2" max="1000"></label>
    </div>
    <label class="checkbox-row"><input v-model="form.failure_pause" type="checkbox">连续失败后暂停自动启动</label>
    <div v-if="form.failure_pause" class="filter-grid">
      <label>暂停触发次数<input v-model.number="form.failure_limit" class="input" type="number" min="2" max="1000"></label>
      <label>冷却时间（分钟）<input v-model.number="form.cooldown_minutes" class="input" type="number" min="1" max="1440"></label>
    </div>
    <p class="hint">默认只提醒。开启暂停后，冷却期间的自动计划和重试会取消，手动执行仍可用。冷却后下一次自动启动用于验证，成功后恢复正常调度。</p>
  </div>
</details>
<label>默认运行参数（JSON 对象）<textarea v-model="parameters" class="input mono" rows="4" spellcheck="false" /></label>
<p class="hint">保存运行策略后更新默认参数。下方的参数化执行和补跑会使用此处输入的内容，包括未保存的修改。</p>
<label>声明使用的业务连接（每行一个标识）<textarea ref="declaration" v-model="declared" class="input" rows="3" /></label>
<label>试运行连接替换（每行 原标识=测试标识）<textarea v-model="mapping" class="input" rows="3" placeholder="orders=orders_test" /></label>
<p class="hint">试运行不替换当前发布版本、调度策略或正式任务数据，只提供上述测试连接。脚本仍须避免自行连接生产系统或产生外部副作用。</p>
<label>执行隔离<select v-model="form.isolation" class="select"><option value="process">普通进程（可信脚本）</option><option value="systemd">systemd 隔离与资源限制（Linux）</option></select></label>
<div v-if="form.isolation === 'systemd' && form.resources" class="filter-grid"><label>整组内存上限（MiB）<input v-model.number="form.resources.memory_mb" class="input" type="number" min="64" max="32768"></label><label>整组进程与线程上限<input v-model.number="form.resources.processes" class="input" type="number" min="1" max="1024"></label><label>CPU 配额（100% 为一个核心）<input v-model.number="form.resources.cpu_percent" class="input" type="number" min="1" max="1600"></label></div>
<p class="hint">systemd 模式要求已冻结公共 SDK 的版本及指定连接授权；无法建立隔离时拒绝启动，不自动降级。</p>
<div class="filter-actions"><button class="btn" type="button" @click="probe">检测隔离能力</button><button class="btn primary" type="submit">保存运行策略</button></div><p v-if="probeResult" class="hint">{{ probeResult.message }}</p>
</fieldset></form>
<details v-if="published" class="disclosure">
  <summary>参数化运行与按业务日期补跑</summary>
  <div class="disclosure-body"><div class="operational-stack">
    <label>业务日期<input v-model="businessDate" class="input" type="date" :disabled="busy || !loaded"></label>
    <p v-if="loaded" class="hint">本次使用当前已发布版本和{{ parameterSource }}。补跑需先保存可安全重复执行的声明，并填写业务日期。</p>
    <p v-else class="hint">请等待运行策略加载成功后再提交。</p>
    <div class="filter-actions">
      <button class="btn" :disabled="busy || !canBackfill" @click="submit('backfill')">提交补跑请求</button>
      <button class="btn" :disabled="busy || !loaded" @click="submit('manual')">带参数执行一次</button>
    </div>
  </div></div>
</details>
<div class="filter-actions"><h4>执行请求</h4><button class="btn" :disabled="busy" @click="loadRequests">刷新请求</button></div>
<p v-if="requestError" role="alert" class="inline-alert danger">读取执行请求失败。{{ requestError }}{{ requests.length ? ' 仍显示上次读取的记录。' : '' }}</p>
<div class="table-wrap"><table><thead><tr><th>类型</th><th>状态</th><th>时间</th><th>结果</th></tr></thead><tbody><tr v-for="item in requests" :key="item.id"><td>{{ kinds[item.kind] || item.kind }}<small class="cell-subtitle" :title="item.id">{{ shortRequestId(item.id) }}</small></td><td>{{ item.kind==='missed' && item.status==='expired' ? '已错过' : statuses[item.status] || item.status }}</td><td>{{ displayDateTime(item.due_at) }}</td><td>{{ item.message }}<button v-if="item.confirmable" type="button" class="btn warning" :disabled="busy || !loaded" @click="confirmMissed(item)">确认补跑最近一次</button><button v-if="item.status === 'pending'" class="btn danger" :disabled="busy" @click="cancelRequest(item)">取消待派发请求</button><button v-if="item.run_id" class="btn subtle" @click="$emit('execution',item.run_id)"><ActionIcon name="log" />查看执行</button></td></tr></tbody></table></div>
</section>
</template>
<script setup>
import ActionIcon from './ActionIcon.vue';
import { computed,ref,watch,onBeforeUnmount } from 'vue';import { api } from '../api';
import {businessDate as today, displayDateTime} from '../timebase.js';
import {cancelRequestPrompt, missedRequestPrompt, shortRequestId} from '../composables/useTaskActions.js';
import {useUnsavedChanges} from '../composables/useUnsavedChanges';
const props=defineProps({pid:String,confirm:Function,published:{type:Boolean,default:true},focusConnections:Boolean});
const declaration = ref(null);
const emit = defineEmits(['execution', 'requests-read']);
const form=ref({}),parameters=ref('{}'),declared=ref(''),mapping=ref(''),businessDate=ref(''),error=ref(''),message=ref(''),busy=ref(false),loaded=ref(false),requests=ref([]),probeResult=ref(null);
const savedParameters=ref(''), savedIdempotent=ref(false);
const parameterSource=computed(()=>parameters.value===savedParameters.value ? '已保存的默认参数' : '上方未保存的临时参数（仅本次使用）');
const canBackfill=computed(()=>loaded.value && savedIdempotent.value && form.value.idempotent && Boolean(businessDate.value));
const {dirty,saved:markSaved}=useUnsavedChanges(()=>({form:form.value,parameters:parameters.value,declared:declared.value,mapping:mapping.value}),()=>loaded.value);
function policySaved(){
  savedParameters.value=parameters.value;
  savedIdempotent.value=form.value.idempotent;
  markSaved();
}
const kinds={missed:'停机漏调',direct:'手动执行',scheduled:'自动计划',trial:'试运行',retry:'自动重试',backfill:'业务补跑',manual:'参数化执行'},statuses={merged:'已合并',expired:'等待超时',rejected:'未接收',pending:'待派发',dispatching:'派发中',accepted:'已接收',unknown:'待人工核对',reviewed:'已人工结案',cancelled:'已取消'};let generation=0;
const requestError = ref('');
let requestSequence = 0;
async function loadRequests() {
  const seq = ++requestSequence, pid = props.pid;
  emit('requests-read', { pid, loading: true });
  try {
    const items = await api.executionRequests(pid);
    if (seq !== requestSequence) return;
    if (!Array.isArray(items)) throw new Error('执行请求列表无效。');
    requestError.value = '';
    requests.value = items;
    emit('requests-read', { pid, items });
  } catch (e) {
    if (seq !== requestSequence) return;
    requestError.value = e.message;
    emit('requests-read', { pid, error: e.message });
  }
}
// Refresh request status without discarding the open editor or racing a save.
function refresh(){
  return dirty.value || busy.value || businessDate.value ? loadRequests() : loadPolicy(props.pid);
}
defineExpose({ loadRequests, refresh });
async function loadPolicy(pid){
  const seq=++generation;
  loaded.value=false;
  busy.value=false;
  error.value=message.value=businessDate.value='';
  requests.value=[];
  requestError.value = '';
  loadRequests();
  form.value={};
  parameters.value='{}';
  declared.value=mapping.value='';
  try{
    const data=await api.operationalPolicy('task',pid);
    if(seq!==generation)return;
    form.value=data;
    parameters.value=JSON.stringify(data.parameters,null,2);
    declared.value=data.declared_connections.join('\n');
    mapping.value=Object.entries(data.test_connections).map(([a,b])=>a+'='+b).join('\n');
    loaded.value=true;
    policySaved();
  }catch(e){if(seq===generation)error.value=e.message;}
}
watch(()=>props.pid,loadPolicy,{immediate:true});
watch(loaded, ready => {
  if (ready && props.focusConnections) {
    declaration.value?.focus({preventScroll:true});
    declaration.value?.scrollIntoView({block:'center'});
  }
}, {flush:'post',once:true});

function readParameters(){
  let value;
  try{
    value=JSON.parse(parameters.value,(_,item)=>{
      if(typeof item==='number' && !Number.isFinite(item))throw new Error();
      return item;
    });
  }catch{
    // Native JSON errors may include part of the input.
    throw new Error('运行参数格式有误，请填写有效的 JSON 对象。');
  }
  if(!value || typeof value!=='object' || Array.isArray(value) || Object.keys(value).length>50)
    throw new Error('运行参数必须是最多 50 项的 JSON 对象。');
  if(Object.keys(value).some(key=>!/^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(key)))
    throw new Error('参数名须以英文字母开头，只能包含英文字母、数字和下划线，最多 64 个字符。');
  return value;
}

async function save(){
  if(busy.value || !loaded.value)return;
  const seq=generation;
  busy.value=true;
  error.value=message.value='';
  try{
    const connections=Object.fromEntries(mapping.value.split(/\r?\n/).filter(s=>s.trim()).map(s=>{
      const parts=s.split('=');
      if(parts.length!==2)throw new Error('测试连接请使用 原标识=测试标识。');
      return parts.map(v=>v.trim());
    }));
    const data=await api.saveOperationalPolicy('task',{...form.value,parameters:readParameters(),
      declared_connections:declared.value.split(/\r?\n/).map(v=>v.trim()).filter(Boolean),test_connections:connections},props.pid);
    if(seq!==generation)return;
    form.value=data;
    policySaved();
    message.value='运行策略已保存，下次执行生效。';
  }catch(e){if(seq===generation)error.value=e.message;}finally{if(seq===generation)busy.value=false;}
}
async function submit(kind){
  if(busy.value || !loaded.value || !props.published || (kind==='backfill' && !canBackfill.value))return;
  const seq=generation, pid=props.pid, day=businessDate.value;
  busy.value=true;
  error.value=message.value='';
  try{
    if(kind==='backfill' && day>today())throw new Error('补跑日期不能在未来。');
    const context={business_date:day,parameters:readParameters()};
    const confirmed=await props.confirm({
      title:kind==='backfill'?'按业务日期补跑':'带参数执行',
      message:`确认使用任务 ${pid} 当前已发布的版本执行？`,
      details:[`业务日期 ${day || '未指定'}`,`参数来源为${parameterSource.value}。`,
        '请核对目标连接及业务幂等规则。其他未保存的策略修改不会生效。'],
      confirmText:'提交执行请求',danger:true,
    });
    if(!confirmed || seq!==generation || !props.published)return;
    const receipt=await api.submitExecutionRequest(pid,{kind,context});
    if(seq!==generation)return;
    message.value=`执行请求 ${shortRequestId(receipt.id)} 已保存，请在下方核对派发状态。`;
    await loadRequests();
  }catch(e){if(seq===generation)error.value=e.message;}finally{if(seq===generation)busy.value=false;}
}
async function confirmMissed(item) {
  const seq = generation, pid = props.pid;
  if (busy.value || !await props.confirm(missedRequestPrompt(item)) || seq !== generation) return;
  busy.value = true;
  error.value = message.value = '';
  try {
    const receipt = await api.submitExecutionRequest(pid, {action:'confirm_missed', id:item.id});
    if (seq !== generation) return;
    message.value = `补跑请求 ${shortRequestId(receipt.id)} 已保存。`;
    await loadRequests();
  } catch (e) {
    if (seq === generation) error.value = e.message;
  } finally {
    if (seq === generation) busy.value = false;
  }
}
async function cancelRequest(item){
  const seq=generation;
  if(busy.value || !await props.confirm(cancelRequestPrompt(item,kinds[item.kind])) || seq!==generation)return;
  busy.value=true;
  error.value=message.value='';
  try{
    await api.cancelExecutionRequest(item.id);
    if(seq!==generation)return;
    message.value=`请求 ${shortRequestId(item.id)} 已取消。`;
    await loadRequests();
  }catch(e){if(seq===generation)error.value=e.message;}finally{if(seq===generation)busy.value=false;}
}
async function probe(){try{probeResult.value=await api.isolationProbe();}catch(e){error.value=e.message;}}
onBeforeUnmount(()=>{ generation++; requestSequence++; });
</script>
<style scoped>
.policy-state {display:flex;align-items:center;gap:12px}
.policy-state h3 {margin:0}
.task-operations,.task-operations fieldset {grid-template-columns:minmax(0,1fr)}
.merge-warning{color:var(--warning-ink)}.task-operations,.task-operations fieldset,.operational-stack{display:grid;gap:16px}.task-operations fieldset{border:0;padding:0;margin:0;min-width:0}.task-operations label{display:grid;gap:8px}.task-operations .checkbox-row{display:flex}.task-operations .filter-grid{grid-template-columns:repeat(auto-fit,minmax(min(200px,100%),1fr))}</style>
