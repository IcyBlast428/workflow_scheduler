<template>
  <ModalShell :open="Boolean(pid)" :label="`任务详情：${data.task_name || pid}`" panel-class="task-detail-modal task-workbench" backdrop-class="task-workbench-backdrop" @close="close">
      <header class="modal-head task-detail-head">
        <h3>任务详情：{{ data.task_name || pid }}</h3>
        <div class="task-detail-head-actions">
          <button v-if="permitted('schedule')" class="btn" type="button" :disabled="data.pid !== pid" @click="editSchedule">编辑调度</button>
          <button class="btn icon-only" type="button" title="关闭" aria-label="关闭" @click="close">×</button>
        </div>
      </header>
      <div class="modal-body task-detail-body">
        <section v-if="data.pid" class="workbench-summary" aria-label="任务运行摘要">
          <div><small>调度状态</small><strong>{{ scheduleStatus }}</strong></div>
          <div><small>最近结果</small><strong><template v-if="latestCompleted"><span class="tag" :class="statusClass(latestCompleted.status)">{{ statusLabel(latestCompleted.status) }}</span><small v-if="latestCompleted.start_time && latestCompleted.end_time" class="run-duration">耗时 {{ duration(latestCompleted) }}</small></template><template v-else>暂无记录</template></strong></div>
          <div>
            <small>下次执行</small>
            <strong>{{ displayDateTime(data.diagnostics?.next_run_time, '未安排') }}</strong>
          </div>
          <div><small>当前代码版本</small><strong class="mono" :title="data.current_version">{{ data.current_version?.slice(0,12) || '未记录' }}</strong></div>
        </section>
        <div v-if="taskIssue" class="inline-alert warning"><strong>{{ taskIssue }}</strong><div class="filter-actions"><button v-if="latestRunIssue && latestCompleted.run_id" class="btn" @click="openLatestRun">查看最近执行</button><button v-if="data.schedule?.application?.status==='failed'" class="btn" @click="selectTab('description')">查看配置生效信息</button></div></div>
        <nav class="workbench-groups" aria-label="任务工作区"><button v-for="group in groups" :key="group.id" class="btn" :class="{primary:activeGroup===group.id}" :disabled="!data.pid || loading" :aria-pressed="activeGroup===group.id" @click="selectTab(group.tabs[0].id)">{{ group.label }}</button></nav>
        <div class="detail-toolbar">
          <div class="filter-actions detail-tabs" role="tablist" aria-label="详情内容"><button v-for="(item,index) in visibleTabs" :key="item.id" :id="`${dialogId}-${item.id}`" role="tab" :aria-controls="`${dialogId}-panel-${item.id}`" :disabled="!data.pid || loading" :aria-selected="tab === item.id" :tabindex="tab === item.id ? 0 : -1" class="btn" :class="tab === item.id ? 'primary' : ''" @keydown="tabKey($event,index)" @click="selectTab(item.id)">{{ item.label }}</button></div>
          <div class="filter-actions detail-actions" aria-label="详情操作">
            <button v-if="permitted('publish')" class="btn" @click="selectTab('releases')">管理代码版本</button>
            <button class="btn" @click="copyLink">{{ linkCopied ? '已复制链接' : '复制当前链接' }}</button>
            <button class="btn detail-refresh" :disabled="loading" @click="load">{{ loading ? '刷新中…' : '刷新详情' }}</button>
          </div>
        </div>
        <p v-if="linkError" class="hint" role="status">{{ linkError }}</p>
        <LoadingStatus :active="loading || (tab === 'source' && sourceLoading)" :label="tab === 'source' && sourceLoading ? '正在读取任务文件…' : '正在更新任务详情…'" />
        <div v-if="error" class="inline-alert danger" role="alert">{{ error }}</div>
        <div v-if="sectionErrors[tab]" class="inline-alert danger" role="alert">{{ sectionErrors[tab] }}</div>
        <div class="detail-panels" :aria-busy="loading || sectionLoading[tab]">
        <div v-if="tab === 'description' && data.pid === pid" role="tabpanel" :id="`${dialogId}-panel-description`" :aria-labelledby="`${dialogId}-description`" tabindex="0" class="detail-tab-panel" aria-label="说明与配置">
          <TaskDescription :key="pid" :pid="pid" :description="data.task_description"
            :fallback="data.schedule?.form?.description || data.description || ''"
            :can-view-code="Boolean(permitted('view_code'))" :confirm="confirm" @saved="acceptDescription" />
          <dl class="task-metadata" aria-label="任务配置信息">
            <div><dt>负责人</dt><dd>{{ data.schedule?.form?.owner || '未填写' }}</dd></div>
            <div><dt>入口文件</dt><dd class="mono">{{ data.schedule?.main_file || '—' }}</dd></div>
            <div><dt>配置版本</dt><dd>{{ data.schedule?.version || 0 }}</dd></div>
            <div><dt>生效状态</dt><dd>{{ ({applied:'已生效',pending:'待生效',failed:'生效失败',unconfigured:'未配置'})[data.schedule?.application?.status] || '待确认' }}</dd></div>
            <div><dt>修改人</dt><dd>{{ data.schedule?.updated_by || '—' }}</dd></div>
            <div><dt>修改时间 · UTC+8</dt><dd :title="data.schedule?.updated_at">{{ displayDateTime(data.schedule?.updated_at) }}</dd></div>
            <div><dt>并发上限</dt><dd>{{ data.schedule?.max_instances ?? '—' }}</dd></div>
            <div><dt>执行超时</dt><dd>{{ data.schedule?.timeout_seconds ? data.schedule.timeout_seconds + ' 秒' : '不限' }}</dd></div>
          </dl>
          <p v-if="data.schedule?.application?.message" class="hint">{{ data.schedule.application.message }}</p>
          <p v-if="data.schedule?.form?.schedule_type === 'once_at' && data.schedule?.preview?.length === 0" class="hint">单次计划时间已过；刷新或重启不会重复执行。可以修改为未来时间重新安排，或手动执行一次。</p>
          <template v-if="data.runs?.length"><h4>最近执行耗时</h4><div class="duration-trend"><span v-for="run in data.runs.slice(0,8)" :key="run.run_id" class="tag" :title="run.created_at">{{ statusLabel(run.status) }} · {{ duration(run) }}</span></div></template>
          <h4>调度诊断</h4><p>全局活动实例 {{ data.diagnostics?.active }} / {{ data.diagnostics?.capacity }} · 下次计划 {{ displayDateTime(data.diagnostics?.next_run_time, '暂无') }}</p><p v-if="data.diagnostics?.last_not_started">最近未启动：{{ data.diagnostics.last_not_started.reason }} · {{ displayDateTime(data.diagnostics.last_not_started.scheduled_time || data.diagnostics.last_not_started.created_at) }}</p>
          <template v-if="data.notifications?.length"><h4>最近告警</h4><p v-for="alert in data.notifications || []" :key="alert.id">{{ alert.channel === 'sms' ? '短信' : '邮件' }} · {{ {pending:'待发送',sending:'发送中',sent:'网关已接受',unknown:'发送结果待核对',failed:'发送失败',resolved_sent:'人工确认已送达',resolved_not_sent:'人工确认未送达',resolved_manual:'已人工处理'}[alert.status] }} · {{ alert.message }} · {{ displayDateTime(alert.created_at) }}</p></template><p v-else class="hint quiet-notifications">最近无告警</p>
        </div>
        <div v-if="tab === 'schema'" class="detail-tab-panel"><TaskSchema :pid="pid" :editable="permitted('publish')" :confirm="confirm" /></div>
        <div v-show="tab === 'runs'" role="tabpanel" :id="`${dialogId}-panel-runs`" :aria-labelledby="`${dialogId}-runs`" tabindex="0" class="table-wrap detail-tab-panel" aria-label="执行记录"><table><thead><tr><th>执行编号</th><th>状态</th><th>来源 / 操作人</th><th>时间 / 耗时</th><th>操作</th></tr></thead><tbody>
          <tr v-for="run in sections.runs || []" :key="run.run_id"><td class="mono">{{ run.run_id.slice(0,12) }}</td><td><span class="tag" :class="statusClass(run.status)">{{ statusLabel(run.status) }}</span><small class="cell-subtitle">{{ run.reason }}</small></td><td>{{ executionSource(run) }} / {{ run.actor }}</td><td :title="run.created_at">{{ displayDateTime(run.created_at) }}<small class="cell-subtitle">{{ duration(run) }}</small></td><td><button class="btn" @click="selectedRun = run.run_id">查看执行</button></td></tr>
        </tbody></table><p v-if="sections.runs && !sections.runs.length" class="hint">还没有新版本的执行记录；旧历史可在执行记录中查看。</p></div>
        <div v-if="tab === 'releases' && permitted('publish')" role="tabpanel" :id="`${dialogId}-panel-releases`" :aria-labelledby="`${dialogId}-releases`"><TaskReleaseDialog embedded :pid="pid" :allow-operations="canManage" :confirm="confirm" @changed="load" @execution="selectedRun=$event;tab='runs'" /></div>
        <div v-if="tab === 'connections' && canManage" role="tabpanel" :id="`${dialogId}-panel-connections`" :aria-labelledby="`${dialogId}-connections`"><TaskConnections :pid="pid" :confirm="confirm" /></div>
        <div v-if="tab === 'schedule' && permitted('schedule')" role="tabpanel" :id="`${dialogId}-panel-schedule`" :aria-labelledby="`${dialogId}-schedule`" tabindex="0" class="detail-tab-panel">
          <div class="schedule-entry">
            <strong>{{ scheduleRule || '尚未配置调度规则' }}</strong>
          </div>
        </div>
        <div v-if="tab === 'operations' && canManage" role="tabpanel" :id="`${dialogId}-panel-operations`" :aria-labelledby="`${dialogId}-operations`"><TaskOperations :pid="pid" :confirm="confirm" @execution="selectedRun=$event;tab='runs'" /></div>
        <div v-if="tab === 'runs' && selectedRun"><ExecutionDialog embedded :run-id="selectedRun" :can-replay="canManage" :replay-pending="replayPending" @replay="$emit('replay', $event)" @close="selectedRun = ''" /></div>
        <div v-show="tab === 'versions'" role="tabpanel" :id="`${dialogId}-panel-versions`" :aria-labelledby="`${dialogId}-versions`" tabindex="0" class="table-wrap detail-tab-panel" aria-label="配置历史"><table><thead><tr><th>版本</th><th>修改人</th><th>时间</th><th>操作</th></tr></thead><tbody>
          <tr v-for="item in sections.versions || []" :key="item.version"><td>{{ item.version }}</td><td>{{ item.changed_by }}</td><td :title="item.changed_at">{{ displayDateTime(item.changed_at) }}</td><td><button v-if="permitted('schedule')" class="btn" :disabled="restoring" @click="restore(item.version)">恢复此配置</button></td></tr>
        </tbody></table><p class="hint">恢复会生成新版本，不删除历史；沿用该版本的调度启用状态。</p></div>
        <div v-show="tab === 'audit'" role="tabpanel" :id="`${dialogId}-panel-audit`" :aria-labelledby="`${dialogId}-audit`" tabindex="0" class="table-wrap detail-tab-panel" aria-label="操作记录"><table><thead><tr><th>操作人</th><th>操作</th><th>结果</th><th>时间</th></tr></thead><tbody><tr v-for="(item,index) in sections.audit || []" :key="index"><td>{{ item.actor }}</td><td>{{ actionLabel(item.action) }}</td><td>{{ item.outcome === 'success' ? '成功' : '失败' }}</td><td :title="item.created_at">{{ displayDateTime(item.created_at) }}</td></tr></tbody></table></div>
        <div v-if="codeVisited && data.pid === pid && permitted('view_code')" v-show="codeTab" role="tabpanel"
          :id="`${dialogId}-panel-${codeTab || 'source'}`" :aria-labelledby="`${dialogId}-${codeTab || 'source'}`" tabindex="0" class="detail-tab-panel">
          <TaskCodeWorkspace :key="JSON.stringify([pid, data.current_version, data.schedule?.main_file])"
            :pid="pid" :release="data.current_version" :entry="data.schedule?.main_file" :tab="tab" :runtime-summary="runtimeSummary"
            :open-source="() => selectTab('source')" @loading="sourceLoading = $event" />
        </div>
        </div>
      </div>
  </ModalShell>
</template>
<script setup>
import TaskDescription from './TaskDescription.vue';
import { timestamp, displayDateTime } from '../timebase';
const TaskReleaseDialog = defineAsyncComponent(() => import('./TaskReleaseDialog.vue'));
const TaskOperations = defineAsyncComponent(() => import('./TaskOperations.vue'));
const TaskConnections = defineAsyncComponent(() => import('./TaskConnections.vue'));
import TaskSchema from './TaskSchema.vue';
import ExecutionDialog from './ExecutionDialog.vue';
import ModalShell from './ModalShell.vue';
import { defineAsyncComponent, computed, onMounted, onBeforeUnmount, ref, watch, nextTick, useId } from 'vue';
import { api } from '../api';
import { copyText } from '../clipboard';
import {confirmUnsaved} from '../composables/useUnsavedChanges';
import { statusLabel, actionLabel, statusClass, executionSource } from '../executionLabels';
import TaskCodeWorkspace from './TaskCodeWorkspace.vue';
import LoadingStatus from './LoadingStatus.vue';
import {typeOptions} from '../scheduleForm';
const props = defineProps({ pid: {type:String,default:''}, canManage:Boolean, confirm:Function, replayPending:Boolean });
const emit = defineEmits(['close','execution','confirmRestore','packages','schedule','replay']);
const data = ref({}), tab = ref('description'), error = ref(''), loading = ref(false), restoring = ref(false);
const sections = ref({}), sectionErrors = ref({}), sectionLoading = ref({});
const sectionReaders = {
  runs: pid => api.runs(pid),
  versions: pid => api.taskDetail(pid, 'versions'),
  audit: pid => api.taskDetail(pid, 'audit'),
};
let sectionGeneration = 0;
async function loadSection(id, force = false) {
  const pid = props.pid;
  if (!pid || data.value.pid !== pid || !sectionReaders[id] || sectionLoading.value[id]) return;
  if (!force && sections.value[id]) return;
  const generation = sectionGeneration;
  sectionLoading.value[id] = true;
  sectionErrors.value[id] = '';
  try {
    const records = await sectionReaders[id](pid);
    if (generation === sectionGeneration) sections.value[id] = records;
  } catch (err) {
    if (generation === sectionGeneration) sectionErrors.value[id] = err.message;
  } finally {
    if (generation === sectionGeneration) sectionLoading.value[id] = false;
  }
}
watch(tab, id => loadSection(id));
const latestCompleted=computed(()=>data.value.runs?.find(run=>!['queued','running'].includes(run.status) && run.source!=='trial'));
const runtimeSummary = computed(() => {
  const version = data.value.current_version;
  if (!version) return '尚未记录当前代码版本。';
  const runs = (data.value.runs || []).slice(0, 8);
  if (!runs.length) return '暂无执行记录。';
  const measured = runs
    .filter(run => run.code_version?.task_release === version && run.source !== 'trial' &&
      ['success', 'failed', 'timed_out', 'interrupted', 'cancelled'].includes(run.status))
    .map(elapsedSeconds)
    .filter(seconds => Number.isFinite(seconds) && seconds >= 0);
  const sample = `最近 ${runs.length} 条记录中`;
  if (!measured.length) return `${sample}暂无当前版本已结束的正式执行耗时。`;
  const mean = measured.reduce((sum, seconds) => sum + seconds, 0) / measured.length;
  return `${sample}，当前版本有 ${measured.length} 次正式执行计入统计 · 平均 ${mean.toFixed(1)} 秒 · 最长 ${Math.max(...measured).toFixed(1)} 秒`;
});
const scheduleStatus=computed(()=>data.value.configuration_error?'配置异常':data.value.schedule?.application?.status==='failed'?'生效失败':data.value.schedule?.application?.status==='pending'?'待生效':!data.value.schedule?.configured?'未配置':data.value.schedule.enabled?'已启用':'已暂停');
const scheduleTypes = Object.values(typeOptions).flat();
const scheduleRule = computed(() => {
  if (!data.value.schedule?.configured) return '';
  const type = data.value.schedule.form?.schedule_type;
  return scheduleTypes.find(item => item.value === type)?.label || '已配置调度规则';
});
const latestRunIssue = computed(() => ['failed','timed_out','interrupted','skipped','missed'].includes(latestCompleted.value?.status));
const taskIssue=computed(()=>data.value.configuration_error || (data.value.schedule?.application?.status==='failed' && (data.value.schedule.application.message || '调度配置未生效')) || (latestRunIssue.value ? latestCompleted.value.reason || statusLabel(latestCompleted.value.status) : '') || '');
const selectedRun = ref('');
const codeVisited = ref(false);
const codeTab = computed(() => ['source', 'optimization'].includes(tab.value) ? tab.value : '');
watch(codeTab, active => { if (active) codeVisited.value = true; });
const sourceLoading = ref(false);
async function close(){if(await confirmUnsaved(props.confirm))emit('close');}
async function selectTab(id) { if(id!==tab.value && !await confirmUnsaved(props.confirm))return; tab.value = id; }
async function openLatestRun() {
  const id = latestCompleted.value.run_id;
  await selectTab('runs');
  if (tab.value === 'runs') selectedRun.value = id;
}
function acceptDescription(description, pid) {
  if (data.value.pid === pid) data.value.task_description = description;
}
const permitted = capability => props.canManage || data.value.permissions?.includes(capability);
const tabs = computed(() => [
  {id:'description',label:'说明与配置',available:true},
  {id:'schema',label:'DDL 与标签',available:permitted('view_code') || permitted('publish')},
  {id:'optimization',label:'优化建议',available:permitted('view_code')},
  {id:'source',label:'查看代码',available:permitted('view_code')},
  {id:'runs',label:props.canManage ? '执行与输出' : '执行记录',available:true},
  {id:'releases',label:'代码版本',available:permitted('publish')},
  {id:'connections',label:'连接授权',available:props.canManage},
  {id:'schedule',label:'调度时间',available:permitted('schedule')},
  {id:'operations',label:'运行策略',available:props.canManage},
  {id:'versions',label:'配置历史',available:permitted('schedule')},
  {id:'audit',label:'操作记录',available:props.canManage},
].filter(item => item.available));
const groupDefinitions=[{id:'overview',label:'概览',ids:['description','optimization']},{id:'execution',label:'执行',ids:['runs']},{id:'configuration',label:'配置',ids:['schedule','operations','versions']},{id:'publication',label:'发布',ids:['releases','source','schema']},{id:'security',label:'安全与审计',ids:['connections','audit']}];
const groups=computed(()=>groupDefinitions.map(group=>({...group,tabs:group.ids.map(id=>tabs.value.find(item=>item.id===id)).filter(Boolean)})).filter(group=>group.tabs.length));
const activeGroup=computed(()=>groups.value.find(group=>group.ids.includes(tab.value))?.id || 'overview');
const visibleTabs=computed(()=>groups.value.find(group=>group.id===activeGroup.value)?.tabs || []);
const linkCopied=ref(false),linkError=ref('');
let restoringLocation=false;
function locationParams(){return new URLSearchParams(window.location.hash.split('?')[1] || '');}
function writeLocation(replace=false){
  if(!props.pid || !data.value.pid || restoringLocation)return;
  const params=locationParams();if(params.get('pid')!==props.pid)return;
  params.set('detail',tab.value);
  if(tab.value==='runs' && selectedRun.value)params.set('detailRun',selectedRun.value);else params.delete('detailRun');
  const hash=window.location.hash.split('?')[0]+'?'+params.toString();
  if(hash!==window.location.hash)window.history[replace?'replaceState':'pushState'](null,'',hash);
}
async function restoreLocation(){
  if(!props.pid || !data.value.pid || locationParams().get('pid')!==props.pid)return;
  const params=locationParams(),wanted=params.get('detail') || 'description';
  const next=tabs.value.some(item=>item.id===wanted)?wanted:'description';
  const run=next==='runs' && /^[a-f0-9]{32}$/i.test(params.get('detailRun') || '')?params.get('detailRun'):'';
  if((next!==tab.value || run!==selectedRun.value) && !await confirmUnsaved(props.confirm)){writeLocation(true);return;}
  restoringLocation=true;
  tab.value=next;selectedRun.value=run;
  await nextTick();restoringLocation=false;
  if(wanted!==next)writeLocation(true);
}
async function copyLink() {
  writeLocation(true);
  const href = window.location.href;
  const ok = await copyText(href);
  if (window.location.href !== href) return;
  linkCopied.value = ok;
  linkError.value = ok ? '' : '请从浏览器地址栏复制当前链接。';
}
watch([tab,selectedRun],()=>{linkCopied.value=false;writeLocation();},{flush:'post'});
onMounted(()=>window.addEventListener('hashchange',restoreLocation));
const dialogId = useId();
watch(() => props.canManage, value => { if (!value) { tab.value = 'description'; codeVisited.value = false; } });
async function tabKey(event,index) {
  if (!['ArrowRight','ArrowLeft','Home','End'].includes(event.key)) return;
  event.preventDefault();
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? visibleTabs.value.length-1 : (index+(event.key === 'ArrowRight' ? 1 : -1)+visibleTabs.value.length)%visibleTabs.value.length;
  await selectTab(visibleTabs.value[next].id); if(tab.value!==visibleTabs.value[next].id)return; await nextTick(); document.getElementById(`${dialogId}-${visibleTabs.value[next].id}`)?.focus();
}
let generation = 0;
async function load() {
  if (!props.pid) return;
  const seq = ++generation; loading.value = true;
    try {
      const result = await api.taskDetail(props.pid);
      if (seq === generation) {
        // A summary requested before a description save can arrive after that save.
        const known = data.value.task_description;
        if (known && result.task_description && known.revision > result.task_description.revision) {
          result.task_description = { ...known, can_edit: result.task_description.can_edit };
        }
        data.value = result;
        error.value = '';
        await restoreLocation();
        if (seq === generation) await loadSection(tab.value, true);
      }
    }
  catch (err) { if (seq === generation) error.value = err.message; }
  finally { if (seq === generation) loading.value = false; }
}
function elapsedSeconds(run) {
  return (timestamp(run.end_time) - timestamp(run.start_time)) / 1000;
}
function duration(run) {
  const seconds = elapsedSeconds(run);
  if (Number.isFinite(seconds) && seconds >= 0) return `${seconds.toFixed(1)} 秒`;
  if (run.status === 'running') return '尚未结束';
  if (run.status === 'queued') return '尚未开始';
  return '无耗时记录';
}
function editSchedule() {
  const pid = props.pid;
  if (data.value.pid !== pid || !permitted('schedule')) return;
  emit('schedule', {
    id: pid,
    name: data.value.task_name,
    group_name: data.value.schedule?.group_name,
    folder_name: data.value.schedule?.folder_name,
  }, () => props.pid === pid ? load() : undefined);
}
function restore(version) { emit('confirmRestore', {pid:props.pid, restore_version:version, version:data.value.schedule.version, done:load}); }
watch(() => props.pid, () => { generation++; sectionGeneration++; sections.value={}; sectionErrors.value={}; sectionLoading.value={}; selectedRun.value=''; tab.value = 'description'; codeVisited.value = false; sourceLoading.value = false; data.value = {}; linkCopied.value=false;linkError.value=''; error.value = ''; loading.value = false; load(); }, {immediate:true});
onBeforeUnmount(() => {generation++;sectionGeneration++;window.removeEventListener('hashchange',restoreLocation);});
</script>

<style>
.modal-backdrop.task-workbench-backdrop{display:flex;align-items:stretch;justify-content:flex-end;padding:12px}.task-detail-modal.task-workbench{width:min(1320px,100%);height:calc(100dvh - 24px);max-height:calc(100dvh - 24px);margin-left:auto}.workbench-groups{display:flex;gap:8px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid var(--line);flex:none}.workbench-groups .btn{min-height:38px}.task-workbench .detail-tabs{flex:1 1 240px}.task-workbench .detail-tabs .btn.primary{background:var(--brand-soft);color:var(--brand);border-color:var(--brand)}.task-workbench .detail-toolbar{padding-top:12px}.task-workbench .detail-panels{overflow:auto}.task-workbench .workbench-summary{gap:12px}.task-workbench .detail-tab-panel{min-height:200px;height:auto}.task-workbench .detail-tab-panel:has(.source-viewer){height:100%}
@media(max-width:600px){.modal-backdrop.task-workbench-backdrop{padding:0}.task-detail-modal.task-workbench{height:100dvh;max-height:100dvh;border-radius:0}.task-workbench .modal-body{padding:12px}.task-workbench .workbench-summary{grid-template-columns:repeat(2,minmax(0,1fr))}.task-workbench .detail-toolbar .btn{min-height:34px;padding:6px 10px}.task-workbench .task-detail-body > .loading-status{height:24px;padding:0}.workbench-groups{gap:4px}.workbench-groups .btn{padding:6px 10px}}
@media (max-width: 600px), (max-height: 600px) {
  .task-workbench .task-detail-body { overflow: auto; }
  .task-workbench .task-detail-body > * { flex-shrink: 0; }
  .task-workbench .detail-panels { flex: 0 0 auto; overflow: visible; }
  .task-workbench .detail-panels > .detail-tab-panel { min-height: 0; height: auto; }
}

</style>

<style scoped>
.task-metadata{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:18px 24px;margin:4px 0 20px;padding-bottom:20px;border-bottom:1px solid var(--line)}
.task-metadata>div{min-width:0}.task-metadata dt{font-size:12px;color:var(--muted);margin-bottom:6px}.task-metadata dd{margin:0;font-size:14px;line-height:1.6;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.run-duration{display:inline-block;margin-left:8px;font-weight:normal;font-variant-numeric:tabular-nums}.quiet-notifications{font-size:12px;padding-top:12px;border-top:1px solid var(--line)}
.task-detail-head { flex-direction: row; align-items: center; gap: 12px; }
.task-detail-head h3 { min-width: 0; overflow-wrap: anywhere; }
.task-detail-head-actions { display: flex; align-items: center; flex: none; gap: 8px; }
.task-detail-head-actions .btn { white-space: nowrap; }
.workbench-summary > div { align-content: start; }
.schedule-entry {
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--panel-soft);
}
@media(max-width:1100px){.task-metadata{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:480px){.task-metadata{gap:14px 16px}.task-metadata dd{font-size:13px}}
</style>
