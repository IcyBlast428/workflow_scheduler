<template>
  <ModalShell :open="Boolean(pid)" :label="`任务详情：${data.task_name || pid}`" panel-class="task-detail-modal task-workbench" drawer @close="close">
      <header class="modal-head task-detail-head">
        <div class="task-identity">
          <h3 :title="data.task_name || pid">{{ data.task_name || pid }}</h3>
          <span v-if="data.task_name && data.task_name !== pid" class="mono" :title="pid">{{ pid }}</span>
        </div>
        <button v-if="data.current_version && permitted('publish')" class="btn edit-dependencies" type="button"
          :disabled="loading" title="用当前代码创建新版本，补充或重装 Python 依赖"
          @click="$emit('reinstall', pid)">重装依赖</button>
        <button class="btn icon-only" type="button" title="关闭" aria-label="关闭" @click="close"><ActionIcon name="close" /></button>
      </header>
      <div class="modal-body task-detail-body">
        <dl v-if="data.pid" class="task-overview" aria-label="任务运行摘要">
          <div>
            <dt>调度配置</dt>
            <dd><span class="schedule-state" :class="scheduleStatus.tone">{{ scheduleStatus.label }}</span></dd>
          </div>
          <div>
            <dt>最近结果</dt>
            <dd v-if="latestCompleted">
              <span class="tag" :class="statusClass(latestCompleted.status)">{{ statusLabel(latestCompleted.status) }}</span>
              <small v-if="latestCompleted.start_time && latestCompleted.end_time">耗时 {{ duration(latestCompleted) }}</small>
            </dd>
            <dd v-else>暂无记录</dd>
          </div>
          <div><dt>下次执行</dt><dd>{{ displayDateTime(data.diagnostics?.next_run_time, '未安排') }}</dd></div>
          <div><dt>当前代码版本</dt><dd class="mono" :title="data.current_version">{{ data.current_version?.slice(0,12) || '未记录' }}</dd></div>
        </dl>
        <div v-if="taskIssue" class="inline-alert task-issue" :class="configurationIssue ? 'warning' : 'danger'">
          <strong>{{ configurationIssue ? '调度配置异常' : '最近执行异常' }}</strong>
          <span class="issue-reason">{{ taskIssue }}</span>
          <button v-if="!configurationIssue && latestRunIssue && latestCompleted.run_id" type="button" class="btn subtle" @click="openExecution(latestCompleted.run_id)"><ActionIcon name="history" />查看最近执行</button>
        </div>
        <div class="detail-toolbar">
          <div class="detail-tabs" role="tablist" aria-label="详情内容">
            <div v-for="group in groups" :key="group.label" class="tab-group" role="presentation">
              <span v-if="groups.length > 1" aria-hidden="true">{{ group.label }}</span>
              <button v-for="item in group.items" :key="item.id" :id="`${dialogId}-${item.id}`" role="tab"
                :aria-controls="`${dialogId}-panel-${item.id}`" :disabled="!data.pid || loading" :aria-selected="tab === item.id"
                :tabindex="tab === item.id ? 0 : -1" class="line-tab"
                @keydown="tabKey($event,tabs.indexOf(item))" @click="selectTab(item.id)">{{ item.label }}</button>
            </div>
          </div>
          <button type="button" class="btn subtle refresh-detail" :aria-disabled="refreshBusy"
            :aria-label="refreshBusy ? '刷新中…' : '刷新详情'" title="刷新详情" @click="refreshDetail">
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8"
              stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M20 10a8 8 0 1 0-1 6M20 4v6h-6" />
            </svg>
            <span>{{ refreshBusy ? '刷新中…' : '刷新详情' }}</span>
          </button>
        </div>
        <LoadingStatus compact :active="loading || Boolean(sectionLoading[tab])" label="正在读取任务详情…" />
        <div v-if="error" class="inline-alert danger" role="alert">{{ error }}</div>
        <div v-if="sectionErrors[tab]" class="inline-alert danger" role="alert">{{ sectionErrors[tab] }}</div>
        <div ref="panels" class="detail-panels" :aria-busy="loading || sectionLoading[tab]">
        <div v-if="tab === 'description' && data.pid === pid" role="tabpanel" :id="`${dialogId}-panel-description`" :aria-labelledby="`${dialogId}-description`" tabindex="0" class="detail-tab-panel" aria-label="说明与配置">
          <header class="configuration-head">
            <h4>任务配置</h4>
            <button v-if="permitted('schedule')" type="button" class="btn edit-schedule" @click="editSchedule">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"
                stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M15 5l4 4M4 16l-1 5 5-1L21 7a2.8 2.8 0 0 0-4-4Z" />
              </svg>
              编辑调度配置
            </button>
          </header>
          <dl class="task-metadata" aria-label="任务配置信息">
            <div class="schedule-rule">
              <dt>调度规则</dt>
              <dd>
                {{ scheduleRule || scheduleType || '尚未配置' }}
                <small v-if="scheduleType && scheduleRule && scheduleRule !== scheduleType">{{ scheduleType }}</small>
              </dd>
            </div>
            <div><dt>配置版本</dt><dd>{{ data.schedule?.version || 0 }}</dd></div>
            <div><dt>负责人</dt><dd>{{ data.schedule?.form?.owner || '未填写' }}</dd></div>
            <div><dt>入口文件</dt><dd class="mono">{{ data.schedule?.main_file || '—' }}</dd></div>
            <div><dt>并发上限</dt><dd>{{ data.schedule?.max_instances ?? '—' }}</dd></div>
            <div><dt>执行超时</dt><dd>{{ data.schedule?.timeout_seconds ? data.schedule.timeout_seconds + ' 秒' : '不限' }}</dd></div>
          </dl>
          <p v-if="data.schedule?.application?.message && data.schedule.application.message !== taskIssue" class="hint">{{ data.schedule.application.message }}</p>
          <p v-if="data.schedule?.form?.schedule_type === 'once_at' && data.schedule?.preview?.length === 0" class="hint">单次计划时间已过，刷新或重启不会重复执行。可以修改为未来时间重新安排，或手动执行一次。</p>
          <p v-if="data.diagnostics?.last_not_started" class="missed-run">
            <strong>最近未启动</strong>
            {{ data.diagnostics.last_not_started.reason }} · {{ displayDateTime(data.diagnostics.last_not_started.scheduled_time || data.diagnostics.last_not_started.created_at) }}
          </p>
          <details v-if="data.notifications?.length" class="task-alerts">
            <summary>最近告警</summary>
            <p v-for="alert in data.notifications" :key="alert.id">{{ alert.channel === 'sms' ? '短信' : '邮件' }} · {{ deliveryLabels[alert.status] }} · {{ alert.message }} · {{ displayDateTime(alert.created_at) }}</p>
          </details>
          <TaskDescription :key="pid" :pid="pid" :description="data.task_description"
            :fallback="data.schedule?.form?.description || data.description || ''"
            :can-view-code="Boolean(permitted('view_code'))" :confirm="confirm" @saved="acceptDescription" />
        </div>
        <section v-if="tab === 'policy' && canManage && data.pid === pid" class="detail-tab-panel" role="tabpanel"
          :id="`${dialogId}-panel-policy`" :aria-labelledby="`${dialogId}-policy`" tabindex="0">
          <header class="configuration-head policy-plan">
            <div><h4>{{ scheduleRule || scheduleType || '尚未配置调度' }}</h4>
              <small>配置版本 {{ data.schedule?.version ?? '—' }} · 并发上限 {{ data.schedule?.max_instances ?? '—' }} ·
                <span class="schedule-state" :class="scheduleStatus.tone">{{ scheduleStatus.label }}</span></small>
            </div>
            <div class="filter-actions">
              <button type="button" class="btn" @click="$emit('investigate',{target:'queue',pid})">查看执行队列</button>
              <button type="button" class="btn edit-schedule" @click="editSchedule">编辑调度配置</button>
            </div>
          </header>
          <TaskOperations ref="operations" :key="pid" :pid="pid" :published="Boolean(data.current_version)" :focus-connections="focusConnections"
            :confirm="confirm" @execution="openExecution" />
        </section>
        <section v-if="tab === 'access' && canManage && data.pid === pid" class="detail-tab-panel" role="tabpanel"
          :id="`${dialogId}-panel-access`" :aria-labelledby="`${dialogId}-access`" tabindex="0">
          <TaskAccess ref="access" :key="pid" :pid="pid" @policy="openMappings" />
        </section>
        <div v-if="tab === 'schema'" class="detail-tab-panel" role="tabpanel" :id="`${dialogId}-panel-schema`" :aria-labelledby="`${dialogId}-schema`" tabindex="0"><TaskSchema :key="pid" :pid="pid" :editable="permitted('publish')" :confirm="confirm" /></div>
        <div v-show="tab === 'runs'" role="tabpanel" :id="`${dialogId}-panel-runs`" :aria-labelledby="`${dialogId}-runs`" tabindex="0" class="table-wrap detail-tab-panel" aria-label="执行记录"><table><thead><tr><th>执行编号</th><th>状态</th><th>来源 / 操作人</th><th>时间 / 耗时</th><th>操作</th></tr></thead><tbody>
          <tr v-for="run in sections.runs || []" :key="run.run_id"><td class="mono">{{ run.run_id.slice(0,12) }}</td><td><span class="tag" :class="statusClass(run.status)">{{ statusLabel(run.status) }}</span><small class="cell-subtitle">{{ run.reason }}</small></td><td>{{ executionSource(run) }} / {{ run.actor }}</td><td :title="run.created_at">{{ displayDateTime(run.created_at) }}<small class="cell-subtitle">{{ duration(run) }}</small></td><td><button class="btn subtle" @click="selectedRun = run.run_id"><ActionIcon name="log" />查看执行</button></td></tr>
        </tbody></table><p v-if="sections.runs && !sections.runs.length" class="hint">还没有新版本的执行记录；旧历史可在执行记录中查看。</p></div>
        <section v-if="tab === 'history'" class="detail-tab-panel history-panel" role="tabpanel" :id="`${dialogId}-panel-history`" :aria-labelledby="`${dialogId}-history`" tabindex="0">
          <TaskReleaseDialog v-if="permitted('publish')" ref="releasePanel" embedded :pid="pid" :allow-operations="canManage"
            :confirm="confirm" @changed="load" @execution="openExecution">
            <template #history="releaseHistory">
              <TaskVersionHistory v-bind="releaseHistory" :configs="permitted('schedule') ? sections.history : undefined"
                :current-config="data.schedule?.version" :loading="sectionLoading.history || releaseHistory.loading" @restore="restore" />
            </template>
          </TaskReleaseDialog>
          <TaskVersionHistory v-else-if="permitted('schedule')" :configs="sections.history" :current-config="data.schedule?.version"
            :loading="sectionLoading.history" @restore="restore" />
        </section>
        <div v-if="tab === 'runs' && selectedRun"><ExecutionDialog embedded :run-id="selectedRun" :runs="sections.runs" @close="selectedRun = ''" /></div>
        <div v-show="tab === 'audit'" class="table-wrap detail-tab-panel" role="tabpanel" :id="`${dialogId}-panel-audit`" :aria-labelledby="`${dialogId}-audit`" tabindex="0"><table><thead><tr><th>操作人</th><th>操作</th><th>结果</th><th>时间</th></tr></thead><tbody><tr v-for="(item,index) in sections.audit || []" :key="index"><td>{{ item.actor }}</td><td>{{ actionLabel(item.action) }}</td><td>{{ item.outcome === 'success' ? '成功' : '失败' }}</td><td :title="item.created_at">{{ displayDateTime(item.created_at) }}</td></tr></tbody></table></div>
        <div v-if="codeVisited && data.pid === pid && permitted('view_code')" v-show="tab === 'source'" role="tabpanel"
          :id="`${dialogId}-panel-source`" :aria-labelledby="`${dialogId}-source`" tabindex="0" class="detail-tab-panel">
          <TaskCodeWorkspace :key="JSON.stringify([pid, data.current_version, data.schedule?.main_file])"
            :pid="pid" :release="data.current_version" :entry="data.schedule?.main_file" :active="tab === 'source'" />
        </div>
        </div>
      </div>
  </ModalShell>
</template>
<script setup>
import ActionIcon from './ActionIcon.vue';
import TaskDescription from './TaskDescription.vue';
import { timestamp, displayDateTime } from '../timebase';
const TaskReleaseDialog = defineAsyncComponent(() => import('./TaskReleaseDialog.vue'));
const TaskOperations = defineAsyncComponent(() => import('./TaskOperations.vue'));
const TaskAccess = defineAsyncComponent(() => import('./TaskAccess.vue'));
const panels = ref(null), operations = ref(null), access = ref(null);
import TaskSchema from './TaskSchema.vue';
import TaskVersionHistory from './TaskVersionHistory.vue';
import ExecutionDialog from './ExecutionDialog.vue';
import ModalShell from './ModalShell.vue';
import { defineAsyncComponent, computed, onMounted, onBeforeUnmount, ref, watch, nextTick, useId } from 'vue';
import { api } from '../api';
import {confirmUnsaved} from '../composables/useUnsavedChanges';
import { statusLabel, actionLabel, statusClass, executionSource } from '../executionLabels';
import TaskCodeWorkspace from './TaskCodeWorkspace.vue';
import LoadingStatus from './LoadingStatus.vue';
import { scheduleRuleText, typeOptions } from '../scheduleForm.js';
const props = defineProps({ pid: {type:String,default:''}, canManage:Boolean, confirm:Function });
const emit = defineEmits(['close','confirmRestore','schedule','reinstall','investigate']);
const data = ref({}), tab = ref('description'), error = ref(''), loading = ref(false);
const sections = ref({}), sectionErrors = ref({}), sectionLoading = ref({});
const releasePanel = ref(null), refreshing = ref(false);
const refreshBusy = computed(() => refreshing.value || loading.value || Boolean(sectionLoading.value[tab.value]));
const deliveryLabels = {pending:'待发送', sending:'发送中', sent:'网关已接受', unknown:'发送结果待核对',
  failed:'发送失败', resolved_sent:'人工确认已送达', resolved_not_sent:'人工确认未送达', resolved_manual:'已人工处理'};
const sectionReaders = {
  runs: pid => api.runs(pid),
  history: pid => api.taskDetail(pid, 'versions'),
  audit: pid => api.taskDetail(pid, 'audit'),
};
let sectionGeneration = 0;
async function loadSection(id, force = false) {
  const pid = props.pid;
  if (!pid || data.value.pid !== pid || !sectionReaders[id] || sectionLoading.value[id]) return;
  if (id === 'history' && !permitted('schedule')) return;
  if (!force && sections.value[id]) return;
  const generation = sectionGeneration;
  sectionLoading.value[id] = true;
  sectionErrors.value[id] = '';
  try {
    const records = await sectionReaders[id](pid);
    if (generation === sectionGeneration) sections.value[id] = Array.isArray(records) ? records : [];
  } catch (err) {
    if (generation === sectionGeneration) sectionErrors.value[id] = err.message;
  } finally {
    if (generation === sectionGeneration) sectionLoading.value[id] = false;
  }
}
watch(tab, id => {
  if (panels.value) panels.value.scrollTop = 0;
  loadSection(id);
});
const latestCompleted=computed(()=>data.value.runs?.find(run=>!['queued','running'].includes(run.status) && run.source!=='trial'));
const scheduleStatus = computed(() => {
  const { configuration_error, schedule } = data.value;
  if (configuration_error) return { label: '配置异常', tone: 'danger' };
  if (schedule?.application?.status === 'failed') return { label: '生效失败', tone: 'danger' };
  if (schedule?.application?.status === 'pending') return { label: '待生效', tone: 'warning' };
  if (!schedule?.configured) return { label: '未配置', tone: 'info' };
  return schedule.enabled ? { label: '已启用', tone: 'success' } : { label: '未启用', tone: 'info' };
});
const scheduleTypes = Object.values(typeOptions).flat();
const scheduleType = computed(() => {
  if (!data.value.schedule?.configured) return '';
  const type = data.value.schedule.form?.schedule_type;
  return scheduleTypes.find(item => item.value === type)?.label || '已配置调度规则';
});
const scheduleRule = computed(() => data.value.schedule?.configured && data.value.schedule.form
  ? scheduleRuleText(data.value.schedule.form) : '');
const latestRunIssue = computed(() => ['failed','timed_out','interrupted','skipped','missed'].includes(latestCompleted.value?.status));
const configurationIssue = computed(() => data.value.configuration_error ||
  (data.value.schedule?.application?.status === 'failed' ? data.value.schedule.application.message || '调度配置未生效' : ''));
const taskIssue = computed(() => configurationIssue.value ||
  (latestRunIssue.value ? latestCompleted.value.reason || statusLabel(latestCompleted.value.status) : ''));
const selectedRun = ref('');
const focusConnections = ref(false);
async function openMappings() {
  focusConnections.value = true;
  if (!await selectTab('policy')) focusConnections.value = false;
}
const codeVisited = ref(false);
watch(tab, id => {
  if (id === 'source') codeVisited.value = true;
  if (id !== 'policy') focusConnections.value = false;
});
async function close(){if(await confirmUnsaved(props.confirm))emit('close');}
async function selectTab(id) {
  if (id !== tab.value && !await confirmUnsaved(props.confirm)) return false;
  tab.value = id;
  return true;
}
async function openExecution(id) {
  if (await selectTab('runs')) selectedRun.value = id;
}
function acceptDescription(description, pid) {
  if (data.value.pid === pid) data.value.task_description = description;
}
const permitted = capability => props.canManage || data.value.permissions?.includes(capability);
function editSchedule() {
  if (data.value.pid !== props.pid || !permitted('schedule')) return;
  emit('schedule', { id: props.pid, name: data.value.task_name || props.pid });
}
const groups = computed(() => [
  {label:'概况与执行',items:[
    {id:'description',label:'说明与配置',available:true},
    {id:'runs',label:props.canManage ? '执行与输出' : '执行记录',available:true},
  ]},
  {label:'调度与运行',items:[{id:'policy',label:'运行策略',available:props.canManage}]},
  {label:'代码与发布',items:[
    {id:'source',label:'查看代码',available:permitted('view_code')},
    {id:'history',label:'版本历史',available:permitted('publish') || permitted('schedule')},
  ]},
  {label:'数据与权限',items:[
    {id:'schema',label:'DDL 与标签',available:permitted('view_code') || permitted('publish')},
    {id:'access',label:'业务连接',available:props.canManage},
    {id:'audit',label:'操作记录',available:props.canManage},
  ]},
].map(group => ({ ...group, items:group.items.filter(item => item.available) })).filter(group => group.items.length));
const tabs = computed(() => groups.value.flatMap(group => group.items));
let restoringLocation=false;
const legacyTabs = new Map([['optimization', 'source'], ['releases', 'history'], ['versions', 'history']]);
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
  const requested = legacyTabs.get(wanted) || wanted;
  const next = tabs.value.some(item => item.id === requested) ? requested : 'description';
  const run=next==='runs' && /^[a-f0-9]{32}$/i.test(params.get('detailRun') || '')?params.get('detailRun'):'';
  if((next!==tab.value || run!==selectedRun.value) && !await confirmUnsaved(props.confirm)){writeLocation(true);return;}
  restoringLocation=true;
  tab.value=next;selectedRun.value=run;
  await nextTick();restoringLocation=false;
  if(wanted!==next)writeLocation(true);
}
watch([tab,selectedRun], () => writeLocation(), {flush:'post'});
onMounted(()=>window.addEventListener('hashchange',restoreLocation));
const dialogId = useId();
watch(() => props.canManage, value => { if (!value) { tab.value = 'description'; codeVisited.value = false; } });
async function tabKey(event,index) {
  if (!['ArrowRight','ArrowLeft','Home','End'].includes(event.key)) return;
  event.preventDefault();
  const items = tabs.value;
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 :
    (index + (event.key === 'ArrowRight' ? 1 : -1) + items.length) % items.length;
  const id = items[next].id;
  if (await selectTab(id)) {
    await nextTick();
    document.getElementById(`${dialogId}-${id}`)?.focus();
  }
}
let generation = 0;
async function load(options) {
  if (!props.pid) return;
  const seq = ++generation; loading.value = true;
  try {
    const result = await api.taskDetail(props.pid);
    if (seq !== generation) return;
    // A summary requested before a description save can arrive after that save.
    const known = data.value.task_description;
    if (known && result.task_description && known.revision > result.task_description.revision) {
      result.task_description = { ...known, can_edit: result.task_description.can_edit };
    }
    data.value = result;
    error.value = '';
    if (options?.summaryOnly) return;
    await restoreLocation();
    if (seq === generation) await loadSection(tab.value, true);
  } catch (err) { if (seq === generation) error.value = err.message; }
  finally { if (seq === generation) loading.value = false; }
}
async function refreshDetail() {
  if (refreshBusy.value) return;
  refreshing.value = true;
  try {
    // The release list is loaded separately from the schedule history.
    await Promise.all([releasePanel.value?.refreshHistory(), operations.value?.refresh(), access.value?.refresh(), load()]);
  } finally {
    refreshing.value = false;
  }
}
// Saving in the nested editor must leave the current tab and any description draft intact.
function refresh() {
  // Previously visited history and audit tabs must fetch the newly saved revision.
  sectionGeneration++;
  for (const id of ['history', 'audit']) delete sections.value[id];
  sectionLoading.value = {};
  return load({ summaryOnly: true });
}
defineExpose({ refresh });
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
function restore(version) {
  if (!permitted('schedule') || Number(version) === Number(data.value.schedule?.version)) return;
  emit('confirmRestore', { pid: props.pid, restore_version: version, version: data.value.schedule.version, done: load });
}
watch(() => props.pid, () => {
  generation++;
  sectionGeneration++;
  sections.value = {};
  sectionErrors.value = {};
  sectionLoading.value = {};
  selectedRun.value = '';
  tab.value = 'description';
  codeVisited.value = false;
  data.value = {};
  error.value = '';
  loading.value = false;
  load();
}, {immediate:true});
onBeforeUnmount(() => {generation++;sectionGeneration++;window.removeEventListener('hashchange',restoreLocation);});
</script>

<style scoped>
.modal-head.task-detail-head { flex-direction:row; align-items:center; gap:12px; padding-block:12px; }
.task-detail-head > .btn { flex:none; }
.task-detail-head .edit-dependencies { margin-inline-start:auto; min-height:34px; padding:5px 10px; }
@media (max-width: 420px) {
  .modal-head.task-detail-head { gap:6px; padding-inline:2px; }
  .task-detail-head .edit-dependencies { font-size:13px; padding-inline:7px; }
}
.task-identity { display:flex; flex-wrap:wrap; align-items:baseline; gap:2px 12px; min-width:0; }
.task-identity h3 { color:var(--ink-strong); font-weight:600; }
.task-identity .mono { color:var(--muted); font-size:12px; }
.task-identity > * { min-width:0; overflow:hidden; white-space:nowrap; text-overflow:ellipsis; }
.task-overview {
  display:grid; grid-template-columns: .8fr 1.2fr 1.1fr .9fr; align-items:start; flex:none;
  padding:14px 0; margin:0 0 12px; background:var(--panel-soft); border-radius:var(--radius);
}
.task-overview > div { min-width:0; padding-inline:clamp(12px, 1.6vw, 22px); }
.task-overview > div + div { border-inline-start:1px solid var(--line); }
.task-overview dt, .task-overview small, .task-metadata dt, .task-metadata small {
  font-size:12px; color:var(--muted); font-weight:400;
}
.task-overview dd, .task-metadata dd { margin:4px 0 0; overflow-wrap:anywhere; font-variant-numeric:tabular-nums; }
.task-overview dd { display:flex; align-items:center; flex-wrap:wrap; gap:3px 8px; min-height:24px; font-weight:600; }
.task-overview .tag { max-width:100%; white-space:normal; }
.task-overview small { white-space:nowrap; }
.schedule-state { display:inline-flex; align-items:center; gap:7px; color:var(--muted-strong); }
.schedule-state::before { content:''; width:7px; height:7px; border-radius:50%; background:currentColor; }
.schedule-state.success { color:var(--success); }
.schedule-state.warning { color:var(--warning-ink); }
.schedule-state.danger, .task-issue.danger strong { color:var(--danger); }
.task-issue { display:flex; flex:none; align-items:center; gap:6px 12px; padding:10px 14px; margin-bottom:10px; }
.task-issue.warning { background:var(--warning-soft); border-color:transparent; }
.task-issue.warning strong, .missed-run strong { color:var(--warning-ink); }
.task-issue strong, .task-issue .btn { flex:none; }
.task-issue .issue-reason { flex:1; min-width:0; max-height:4.5em; overflow:auto; overflow-wrap:anywhere; color:var(--ink); }
.detail-toolbar { display:flex; align-items:center; flex:none; gap:18px; border-bottom:1px solid var(--line); }
.detail-tabs { display:flex; flex:1; flex-wrap:wrap; min-width:0; gap:8px clamp(16px,2.5vw,32px); }
.task-detail-body:has(.release-next) { padding-bottom:0; }
.tab-group { display:flex; flex-wrap:wrap; min-width:0; gap:0 12px; }
.tab-group > span { flex-basis:100%; color:var(--muted); font-size:12px; }
.detail-tabs .line-tab { margin-bottom:-1px; padding:6px 1px 9px; }
.policy-plan { margin-bottom:16px; padding-bottom:14px; border-bottom:1px solid var(--line); }
.policy-plan small { color:var(--muted-strong); }
.policy-plan .filter-actions { flex-wrap:wrap; }
.refresh-detail, .task-issue .btn, .edit-schedule { min-height:32px; padding:4px 10px; }
.refresh-detail { flex:none; padding-inline:8px; }
.refresh-detail[aria-disabled="true"] { opacity:.65; cursor:progress; }
.detail-panels { overflow:auto; padding-top:12px; }
.detail-panels > .detail-tab-panel { min-height:200px; height:auto; }
.detail-panels > .history-panel { overflow:visible; scrollbar-gutter:auto; }
.configuration-head { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:8px; }
.configuration-head h4 { margin:0; color:var(--ink-strong); }
.edit-schedule { color:var(--brand-strong); background:var(--brand-soft); border-color:transparent; }
.task-metadata { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:14px 20px; margin:14px 0; }
.task-metadata > div { min-width:0; }
.schedule-rule { grid-column:span 3; }
.schedule-rule dd { font-weight:600; color:var(--ink-strong); }
.schedule-rule small { display:inline-block; margin-left:8px; }
.task-alerts, .missed-run { margin:12px 0; color:var(--muted-strong); font-size:13px; }
.missed-run strong { margin-right:6px; }
.task-alerts summary { cursor:pointer; }
.detail-tab-panel > .task-description { margin:18px 0 0; padding:16px 0 0; border-top:1px solid var(--line); border-bottom:0; }
@media (max-width: 820px) {
  .task-overview { grid-template-columns:repeat(2,minmax(0,1fr)); row-gap:12px; padding:12px 0; }
  .task-overview > div:nth-child(odd) { border-inline-start:0; }
}
@media (max-width: 920px) {
  .detail-toolbar { gap:8px; }
  .detail-tabs { display:grid; grid-template-columns:minmax(0, 4fr) minmax(0, 5fr); gap:6px; }
  .tab-group { gap:0 8px; }
  .tab-group:only-child { grid-column:1 / -1; }
  .detail-tabs .line-tab { padding:6px 1px; font-size:13px; }
  .refresh-detail { min-height:36px; min-width:36px; padding:6px; border-color:var(--line); }
  .refresh-detail span { display:none; }
}
@media (max-width: 600px) {
  .task-detail-body { padding:12px; }
  .task-identity { display:grid; }
  .task-overview > div { padding-inline:10px; }
  .task-overview dd { font-size:13px; }
  .task-issue { flex-wrap:wrap; padding:10px; font-size:13px; }
  .task-issue .issue-reason { flex-basis:100%; order:1; }
  .task-issue .btn { margin-left:auto; }
  .task-issue .btn, .edit-schedule { min-height:34px; padding:5px 8px; }
  .task-metadata { grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px; }
  .schedule-rule { grid-column:auto; }
  .schedule-rule small { display:block; margin:3px 0 0; }
}
@media (max-width: 520px) {
  .detail-toolbar, .detail-tabs { gap:4px; }
  .detail-tabs { display:flex; gap:0 8px; }
  .tab-group { display:contents; }
  .tab-group > span { display:none; }
  .detail-tabs .line-tab { flex:1 0 auto; min-height:36px; padding-inline:0; }
  .detail-toolbar :is(.btn, .line-tab) { font-size:12px; }
}
@media (max-width: 600px), (max-height: 600px) {
  .task-detail-body { overflow:auto;overflow-anchor:none; }
  .task-detail-body > * { flex-shrink:0; }
  .detail-panels { flex:0 0 auto; overflow:visible; }
  .detail-panels > .detail-tab-panel { min-height:0; height:auto; }
}
</style>
