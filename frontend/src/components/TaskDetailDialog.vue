<template>
  <ModalShell :open="Boolean(pid)" :label="`任务详情：${data.task_name || pid}`" panel-class="task-detail-modal task-workbench" drawer @close="close">
      <header class="modal-head task-detail-head">
        <h3>{{ data.task_name || pid }}</h3>
        <button class="btn icon-only" type="button" title="关闭" aria-label="关闭" @click="close">×</button>
      </header>
      <div class="modal-body task-detail-body">
        <dl v-if="data.pid" class="task-overview" aria-label="任务运行摘要">
          <div><dt>调度配置</dt><dd>{{ scheduleStatus }}</dd></div>
          <div><dt>最近结果</dt><dd><template v-if="latestCompleted"><span class="tag" :class="statusClass(latestCompleted.status)">{{ statusLabel(latestCompleted.status) }}</span><small v-if="latestCompleted.start_time && latestCompleted.end_time">耗时 {{ duration(latestCompleted) }}</small></template><template v-else>暂无记录</template></dd></div>
          <div><dt>下次执行</dt><dd>{{ displayDateTime(data.diagnostics?.next_run_time, '未安排') }}</dd></div>
          <div><dt>当前代码版本</dt><dd class="mono" :title="data.current_version">{{ data.current_version?.slice(0,12) || '未记录' }}</dd></div>
        </dl>
        <div v-if="taskIssue" class="inline-alert warning task-issue">
          <strong>{{ taskIssue }}</strong>
          <button v-if="!configurationIssue && latestRunIssue && latestCompleted.run_id" class="btn" @click="openLatestRun">查看最近执行</button>
        </div>
        <div class="detail-toolbar">
          <div class="detail-tabs" role="tablist" aria-label="详情内容">
            <button v-for="(item,index) in primaryTabs" :key="item.id" :id="`${dialogId}-${item.id}`" role="tab"
              :aria-controls="`${dialogId}-panel-${item.id}`" :disabled="!data.pid || loading" :aria-selected="tab === item.id"
              :tabindex="tab === item.id || (activeAdvanced && index === 0) ? 0 : -1" class="btn" :class="{primary:tab === item.id}"
              @keydown="tabKey($event,index)" @click="selectTab(item.id)">{{ item.label }}</button>
          </div>
          <details ref="moreMenu" class="detail-more">
            <summary tabindex="0" class="btn" :class="{primary:activeAdvanced}">更多</summary>
            <div class="detail-more-items" role="group" aria-label="其他任务操作">
              <button v-for="item in advancedTabs" :key="item.id" class="btn" :disabled="!data.pid || loading"
                :aria-current="tab === item.id ? 'page' : undefined" @click="selectAdvanced(item.id)">{{ item.label }}</button>
              <button class="btn" :disabled="loading" @click="load">{{ loading ? '刷新中…' : '刷新详情' }}</button>
            </div>
          </details>
        </div>
        <LoadingStatus compact :active="loading || Boolean(sectionLoading[tab])" label="正在读取任务详情…" />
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
            <div><dt>调度规则</dt><dd>{{ scheduleRule || '尚未配置' }}</dd></div>
            <div><dt>配置版本</dt><dd>{{ data.schedule?.version || 0 }}</dd></div>
            <div><dt>并发上限</dt><dd>{{ data.schedule?.max_instances ?? '—' }}</dd></div>
            <div><dt>执行超时</dt><dd>{{ data.schedule?.timeout_seconds ? data.schedule.timeout_seconds + ' 秒' : '不限' }}</dd></div>
          </dl>
          <p v-if="data.schedule?.application?.message && data.schedule.application.message !== taskIssue" class="hint">{{ data.schedule.application.message }}</p>
          <p v-if="data.schedule?.form?.schedule_type === 'once_at' && data.schedule?.preview?.length === 0" class="hint">单次计划时间已过；刷新或重启不会重复执行。可以修改为未来时间重新安排，或手动执行一次。</p>
          <p v-if="data.diagnostics?.last_not_started">最近未启动：{{ data.diagnostics.last_not_started.reason }} · {{ displayDateTime(data.diagnostics.last_not_started.scheduled_time || data.diagnostics.last_not_started.created_at) }}</p>
          <details v-if="data.notifications?.length" class="task-alerts">
            <summary>最近告警</summary>
            <p v-for="alert in data.notifications" :key="alert.id">{{ alert.channel === 'sms' ? '短信' : '邮件' }} · {{ deliveryLabels[alert.status] }} · {{ alert.message }} · {{ displayDateTime(alert.created_at) }}</p>
          </details>
        </div>
        <div v-if="tab === 'schema'" class="detail-tab-panel" role="region" aria-label="DDL 与标签"><TaskSchema :key="pid" :pid="pid" :editable="permitted('publish')" :confirm="confirm" /></div>
        <div v-show="tab === 'runs'" role="tabpanel" :id="`${dialogId}-panel-runs`" :aria-labelledby="`${dialogId}-runs`" tabindex="0" class="table-wrap detail-tab-panel" aria-label="执行记录"><table><thead><tr><th>执行编号</th><th>状态</th><th>来源 / 操作人</th><th>时间 / 耗时</th><th>操作</th></tr></thead><tbody>
          <tr v-for="run in sections.runs || []" :key="run.run_id"><td class="mono">{{ run.run_id.slice(0,12) }}</td><td><span class="tag" :class="statusClass(run.status)">{{ statusLabel(run.status) }}</span><small class="cell-subtitle">{{ run.reason }}</small></td><td>{{ executionSource(run) }} / {{ run.actor }}</td><td :title="run.created_at">{{ displayDateTime(run.created_at) }}<small class="cell-subtitle">{{ duration(run) }}</small></td><td><button class="btn" @click="selectedRun = run.run_id">查看执行</button></td></tr>
        </tbody></table><p v-if="sections.runs && !sections.runs.length" class="hint">还没有新版本的执行记录；旧历史可在执行记录中查看。</p></div>
        <section v-if="tab === 'history'" class="detail-tab-panel" aria-label="版本历史">
          <TaskReleaseDialog v-if="permitted('publish')" embedded :pid="pid" :allow-operations="canManage"
            :confirm="confirm" @changed="load" @execution="selectedRun = $event; tab = 'runs'">
            <template #history="releaseHistory">
              <TaskVersionHistory v-bind="releaseHistory" :configs="permitted('schedule') ? sections.history : undefined"
                :current-config="data.schedule?.version" :loading="sectionLoading.history || releaseHistory.loading" @restore="restore" />
            </template>
          </TaskReleaseDialog>
          <TaskVersionHistory v-else-if="permitted('schedule')" :configs="sections.history" :current-config="data.schedule?.version"
            :loading="sectionLoading.history" @restore="restore" />
        </section>
        <div v-if="tab === 'runs' && selectedRun"><ExecutionDialog embedded :run-id="selectedRun" @close="selectedRun = ''" /></div>
        <div v-show="tab === 'audit'" role="region" tabindex="0" class="table-wrap detail-tab-panel" aria-label="操作记录"><table><thead><tr><th>操作人</th><th>操作</th><th>结果</th><th>时间</th></tr></thead><tbody><tr v-for="(item,index) in sections.audit || []" :key="index"><td>{{ item.actor }}</td><td>{{ actionLabel(item.action) }}</td><td>{{ item.outcome === 'success' ? '成功' : '失败' }}</td><td :title="item.created_at">{{ displayDateTime(item.created_at) }}</td></tr></tbody></table></div>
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
import TaskDescription from './TaskDescription.vue';
import { timestamp, displayDateTime } from '../timebase';
const TaskReleaseDialog = defineAsyncComponent(() => import('./TaskReleaseDialog.vue'));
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
import {typeOptions} from '../scheduleForm';
const props = defineProps({ pid: {type:String,default:''}, canManage:Boolean, confirm:Function });
const emit = defineEmits(['close','confirmRestore']);
const data = ref({}), tab = ref('description'), error = ref(''), loading = ref(false);
const sections = ref({}), sectionErrors = ref({}), sectionLoading = ref({});
const moreMenu = ref(null);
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
watch(tab, id => loadSection(id));
const latestCompleted=computed(()=>data.value.runs?.find(run=>!['queued','running'].includes(run.status) && run.source!=='trial'));
const scheduleStatus = computed(() => {
  const { configuration_error, schedule } = data.value;
  if (configuration_error) return '配置异常';
  if (schedule?.application?.status === 'failed') return '生效失败';
  if (schedule?.application?.status === 'pending') return '待生效';
  if (!schedule?.configured) return '未配置';
  return schedule.enabled ? '已启用' : '未启用';
});
const scheduleTypes = Object.values(typeOptions).flat();
const scheduleRule = computed(() => {
  if (!data.value.schedule?.configured) return '';
  const type = data.value.schedule.form?.schedule_type;
  return scheduleTypes.find(item => item.value === type)?.label || '已配置调度规则';
});
const latestRunIssue = computed(() => ['failed','timed_out','interrupted','skipped','missed'].includes(latestCompleted.value?.status));
const configurationIssue = computed(() => data.value.configuration_error ||
  (data.value.schedule?.application?.status === 'failed' ? data.value.schedule.application.message || '调度配置未生效' : ''));
const taskIssue = computed(() => configurationIssue.value ||
  (latestRunIssue.value ? latestCompleted.value.reason || statusLabel(latestCompleted.value.status) : ''));
const selectedRun = ref('');
const codeVisited = ref(false);
watch(tab, id => { if (id === 'source') codeVisited.value = true; });
async function close(){if(await confirmUnsaved(props.confirm))emit('close');}
async function selectTab(id) {
  if (id !== tab.value && !await confirmUnsaved(props.confirm)) return false;
  tab.value = id;
  if (moreMenu.value?.open) moreMenu.value.open = false;
  return true;
}
async function selectAdvanced(id) {
  if (await selectTab(id)) moreMenu.value?.querySelector('summary')?.focus();
}
async function openLatestRun() {
  const id = latestCompleted.value.run_id;
  await selectTab('runs');
  if (tab.value === 'runs') selectedRun.value = id;
}
function acceptDescription(description, pid) {
  if (data.value.pid === pid) data.value.task_description = description;
}
const permitted = capability => props.canManage || data.value.permissions?.includes(capability);
const primaryTabs = computed(() => [
  {id:'description',label:'说明与配置',available:true},
  {id:'runs',label:props.canManage ? '执行与输出' : '执行记录',available:true},
  {id:'source',label:'查看代码',available:permitted('view_code')},
].filter(item => item.available));
const advancedTabs = computed(() => [
  {id:'history',label:'版本历史',available:permitted('publish') || permitted('schedule')},
  {id:'schema',label:'DDL 与标签',available:permitted('view_code') || permitted('publish')},
  {id:'audit',label:'操作记录',available:props.canManage},
].filter(item => item.available));
const activeAdvanced = computed(() => advancedTabs.value.some(item => item.id === tab.value));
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
  const available = [...primaryTabs.value, ...advancedTabs.value];
  const requested = legacyTabs.get(wanted) || wanted;
  const next = available.some(item => item.id === requested) ? requested : 'description';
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
  const items = primaryTabs.value;
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 :
    (index + (event.key === 'ArrowRight' ? 1 : -1) + items.length) % items.length;
  const id = items[next].id;
  if (await selectTab(id)) {
    await nextTick();
    document.getElementById(`${dialogId}-${id}`)?.focus();
  }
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
function restore(version) {
  if (!permitted('schedule')) return;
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
  if (moreMenu.value?.open) moreMenu.value.open = false;
  load();
}, {immediate:true});
onBeforeUnmount(() => {generation++;sectionGeneration++;window.removeEventListener('hashchange',restoreLocation);});
</script>

<style scoped>
.task-overview { display:flex; flex-wrap:wrap; gap:6px 20px; margin:0 0 8px; padding:6px 0; border-bottom:1px solid var(--line); }
.task-overview > div, .task-overview dd { display:flex; align-items:baseline; gap:6px; }
.task-overview dt, .task-overview small { color:var(--muted); font-size:12px; }
.task-overview dd { margin:0; font-weight:600; }
.task-issue { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px; margin-bottom:10px; }
.detail-toolbar { display:flex; align-items:flex-start; flex:none; gap:8px 12px; margin-bottom:6px; }
.detail-tabs { display:flex; flex-wrap:wrap; flex:1 1 auto; min-width:0; gap:6px; }
.detail-tabs .btn.primary { background:var(--brand-soft); color:var(--brand); border-color:var(--brand); }
.detail-more { position:relative; flex:none; }
.detail-more > summary::after { content:''; width:5px; height:5px; border:solid currentColor; border-width:0 1.5px 1.5px 0; transform:translateY(-1px) rotate(45deg); }
.detail-more-items { position:absolute; z-index:5; inset-inline-end:0; top:calc(100% + 4px); display:grid; gap:3px; min-width:124px;
  max-height:min(50dvh,340px); overflow:auto; padding:6px; border:1px solid var(--line); border-radius:var(--radius); background:var(--panel); box-shadow:var(--shadow); }
.detail-more-items .btn { justify-content:flex-start; white-space:nowrap; }
.detail-more-items [aria-current='page'] { color:var(--brand); background:var(--brand-soft); }
.detail-panels { overflow:auto; }
.detail-panels > .detail-tab-panel { min-height:200px; height:auto; }
.task-metadata { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:14px 20px; margin:6px 0 16px; }
.task-metadata > div { min-width:0; }
.task-metadata dt { font-size:12px; color:var(--muted); margin-bottom:5px; }
.task-metadata dd { margin:0; overflow-wrap:anywhere; font-variant-numeric:tabular-nums; }
.task-alerts { margin-top:12px; }
.task-alerts summary { cursor:pointer; }
.task-detail-head { flex-direction:row; align-items:center; gap:12px; }
.task-detail-head h3 { min-width:0; overflow-wrap:anywhere; }
.task-detail-head > .btn { flex:none; }
@media (max-width: 600px) {
  .task-detail-body { padding:12px; }
  .detail-toolbar .btn { min-height:34px; padding:6px 9px; }
  .task-metadata { grid-template-columns:repeat(2,minmax(0,1fr)); }
}
@media (max-width: 600px), (max-height: 600px) {
  .task-detail-body { overflow:auto; }
  .task-detail-body > * { flex-shrink:0; }
  .detail-panels { flex:0 0 auto; overflow:visible; }
  .detail-panels > .detail-tab-panel { min-height:0; height:auto; }
}
</style>
