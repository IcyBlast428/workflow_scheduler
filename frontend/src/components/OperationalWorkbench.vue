<template>
<section class="operational-workbench" aria-label="发布与运维设置">
<p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p><p v-if="message" role="status">{{ message }}</p>
<details v-show="section==='release'" class="disclosure"><summary>发布环境与时间窗口</summary><div class="disclosure-body"><form class="operational-stack" @submit.prevent="saveRelease"><fieldset :disabled="busy || !loaded">
<label>发布环境标记<select v-model="release.environment" class="select"><option value="development">开发</option><option value="test">测试</option><option value="production">生产</option></select></label>
<label class="checkbox-row"><input v-model="release.require_trial" type="checkbox">候选版本必须有成功试运行记录</label>
<label>关注分支规则（每行一项，支持 *）<textarea v-model="branches" class="input" rows="3" /></label>
<div class="filter-grid"><label>发布窗口开始<input v-model="release.window_start" class="input" type="time"></label><label>发布窗口结束<input v-model="release.window_end" class="input" type="time"></label></div><p class="hint">环境标记不切换数据库或服务配置。发布和回滚均按北京时间校验窗口，留空表示不限。</p><button class="btn primary" type="submit">保存发布策略</button></fieldset></form></div></details>
<details v-show="section==='runtime'" class="disclosure"><summary>任务分组执行配额</summary><div class="disclosure-body"><fieldset class="operational-stack" :disabled="busy || !quotasLoaded"><p class="hint">限制同组同时占用的名额，给其他分组保留运行机会；未配置的分组沿用全局上限。</p><div v-for="(row,index) in quotas" :key="index" class="filter-actions"><input v-model.trim="row.group" class="input" aria-label="配额分组" placeholder="分组名称"><input v-model.number="row.limit" class="input" aria-label="分组并发名额" type="number" min="1" max="100"><button class="btn" @click="quotas.splice(index,1)">移除</button></div><div class="filter-actions"><button class="btn" @click="quotas.push({group:'',limit:1})">添加分组</button><button class="btn primary" @click="saveQuotas">保存配额</button></div></fieldset></div></details>
<NotificationReview v-show="section === 'runtime'" :active="section === 'runtime'"
  :state="notifications" :alert-filter="alertFilter"
  @refresh="loadAlerts()" @filter-change="filterAlerts" @resolved="notificationSaved"
  @investigate="$emit('investigate', $event)" />
<details v-show="section==='storage'" class="disclosure"><summary>备份与恢复记录</summary><div class="disclosure-body"><button class="btn" @click="loadBackup">刷新备份记录</button><p v-if="backup.backup?.at">最近成功生成备份：{{ backup.backup.at }} · {{ ((backup.backup.bytes || 0)/1024**2).toFixed(1) }} MiB</p><p class="mono">{{ backup.backup?.path }}</p><p v-if="!backup.backup?.at" class="hint">尚无本版本工具生成的成功备份记录。</p><p>最近恢复文件校验：{{ backup.restore?.at || '尚无记录' }}</p><p class="hint">文件校验不代表生产数据库恢复演练通过；数据库导入、业务核对和切换仍须在专用目标环境验收。</p></div></details>
</section>
</template>
<script setup>
import { computed,reactive,ref,watch,onBeforeUnmount } from 'vue';import { api } from '../api';
import {useUnsavedChanges} from '../composables/useUnsavedChanges';
import NotificationReview from './NotificationReview.vue';
const props=defineProps({section:{type:String,default:'runtime'},alertFilter:{type:Object,default:null}});
const emit = defineEmits(['investigate', 'notifications-changed', 'filter-change']);
const release=ref({}),groups=ref({}),quotas=ref([]),branches=ref('*'),backup=ref({}),error=ref(''),message=ref(''),busy=ref(false);let alive=true;
const releaseLoaded=ref(false), quotasLoaded=ref(false);
const loaded=computed(()=>props.section==='release' ? releaseLoaded.value : quotasLoaded.value);
const {dirty:releaseDirty,saved:releaseSaved}=useUnsavedChanges(()=>({release:release.value,branches:branches.value}),()=>releaseLoaded.value);
const {dirty:quotasDirty,saved:quotasSaved}=useUnsavedChanges(()=>quotas.value,()=>quotasLoaded.value);
let loadSequence=0;
async function load(){
  const sequence=++loadSequence,section=props.section;
  error.value='';message.value='';
  try{
    if(section==='release'){
      if(releaseDirty.value)return;
      releaseLoaded.value=false;
      const value=await api.operationalPolicy('release');
      if(!alive || sequence!==loadSequence)return;
      release.value=value;
      branches.value=(Array.isArray(value.branches) ? value.branches : ['*']).join('\n');
      releaseSaved();releaseLoaded.value=true;
    }else if(section==='runtime'){
      if(quotasDirty.value)return;
      quotasLoaded.value=false;
      const value=await api.operationalPolicy('groups');
      if(!alive || sequence!==loadSequence)return;
      groups.value=value;
      quotas.value=Object.entries(value.quotas || {}).map(([group,limit])=>({group,limit}));
      quotasSaved();quotasLoaded.value=true;
    }
  }catch(e){if(alive && sequence===loadSequence)error.value=e.message;}
}
async function work(action){if(busy.value)return;busy.value=true;error.value='';try{await action();if(alive){message.value='设置已保存。';}}catch(e){if(alive)error.value=e.message;}finally{if(alive)busy.value=false;}}
const lines=text=>text.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
function saveRelease(){work(async()=>{release.value=await api.saveOperationalPolicy('release',{...release.value,branches:lines(branches.value)});releaseSaved();});}
function saveQuotas(){work(async()=>{if(new Set(quotas.value.map(r=>r.group)).size!==quotas.value.length)throw new Error('分组名称不能重复。');groups.value=await api.saveOperationalPolicy('groups',{...groups.value,quotas:Object.fromEntries(quotas.value.map(r=>[r.group,r.limit]))});quotasSaved();});}
const notifications = reactive({
  filters: { pid: '', query: '', status: '', page: 1 },
  items: [], total: 0, size: 10, legacy: false, loading: false, loaded: false, error: '',
});
let alertRequest = 0;
function legacyPage(rows, { pid, query, status, page }) {
  const matched = rows.filter(row => (!pid || row.pid === pid)
    && (!query || row.pid?.toLowerCase().includes(query.toLowerCase()))
    && (!status || (status === 'resolved' ? row.status.startsWith('resolved_') : row.status === status)));
  const current = Math.min(page, Math.max(1, Math.ceil(matched.length / 10)));
  return { items: matched.slice((current - 1) * 10, current * 10), total: matched.length, page: current, page_size: 10 };
}
async function loadAlerts(filter = notifications.filters) {
  if (props.section !== 'runtime') return;
  const request = ++alertRequest;
  const params = { pid: filter.pid || '', query: filter.query || '', status: filter.status || '', page: Number(filter.page) || 1 };
  const changed = Object.keys(params).some(key => params[key] !== notifications.filters[key]);
  if (changed) Object.assign(notifications, { items: [], total: 0, loaded: false });
  Object.assign(notifications, { filters: params, loading: true, error: '' });
  try {
    const response = await api.notificationQueue(params);
    if (!alive || request !== alertRequest) return;
    const legacy = Array.isArray(response);
    const result = legacy ? legacyPage(response, params) : response;
    if (!Array.isArray(result?.items)) throw new Error('通知列表格式无效。');
    Object.assign(notifications, { items: result.items, total: result.total, size: result.page_size, legacy, loaded: true });
    if (result.page !== params.page) {
      notifications.filters.page = result.page;
      emit('filter-change', { ...notifications.filters });
    }
  } catch (e) {
    if (alive && request === alertRequest) notifications.error = e.message;
  } finally {
    if (alive && request === alertRequest) notifications.loading = false;
  }
}
function filterAlerts(filters) {
  loadAlerts(filters);
  emit('filter-change', filters);
}
function notificationSaved({ id, status, resolution }) {
  // 保存已经成功，后续读取失败也不能让原表单再次提交。
  const row = notifications.items.find(item => item.id === id);
  if (row) Object.assign(row, { status, resolution });
  emit('notifications-changed');
  loadAlerts();
}
async function loadBackup(){
  const sequence=loadSequence;
  try{
    const value=await api.backupStatus();
    if(alive && sequence===loadSequence && props.section==='storage')backup.value=value;
  }catch(e){if(alive && sequence===loadSequence && props.section==='storage')error.value=e.message;}
}
watch(()=>props.section,()=>{load();if(props.section==='storage')loadBackup();},{immediate:true});
watch([() => props.section, () => props.alertFilter], ([section, filter]) => {
  if (section !== 'runtime') {
    alertRequest++;
    notifications.loading = false;
    return;
  }
  loadAlerts(filter || notifications.filters);
}, { immediate: true, deep: true });
onBeforeUnmount(()=>{alive=false;loadSequence++;});
</script>
<style scoped>.operational-workbench,.operational-stack{display:grid;gap:16px}.operational-workbench p{margin:0}.operational-workbench fieldset{border:0;padding:0;margin:0;min-width:0;display:grid;gap:14px}.operational-workbench label{display:grid;gap:8px}.operational-workbench .checkbox-row{display:flex}.operational-workbench .filter-grid{grid-template-columns:repeat(auto-fit,minmax(180px,1fr))}.operational-workbench .surface-card{display:grid;gap:12px}.operational-workbench p{overflow-wrap:anywhere}</style>
