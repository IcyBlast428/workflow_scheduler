<template>
  <section class="panel admin-panel">
    <LoadingStatus compact :active="loading" :label="refreshLabels[section]" />
    <SettingsNavigation :section="section" @select="selectSection">
      <button v-if="refreshLabels[section]" class="btn settings-refresh" :disabled="loading"
        @click="section === 'runtime' ? loadRuntime() : loadDirectory(section)">{{ loading ? '刷新中…' : '刷新' }}</button>
    </SettingsNavigation>
    <div class="panel-body">
    <div v-if="errors[section]" class="inline-alert danger" role="alert">{{ errors[section] }}</div>
    <DatabaseConnections v-if="visited.has('connections')" v-show="section==='connections'" :confirm="confirm" />
    <AiModelSettings v-if="visited.has('ai-models')" v-show="section==='ai-models'" :confirm="confirm" />
    <PackageRepositorySettings v-if="visited.has('repository')" v-show="section==='repository'" />
    <div v-if="visited.has('storage')" v-show="section==='storage'"><HistoryStoragePolicy :confirm="confirm" /><LogStorage /></div>
    <DispatchSettings v-if="visited.has('runtime')" v-show="section==='runtime'" />
    <section v-show="section==='runtime'" class="surface-card runtime-status" aria-labelledby="runtime-heading">
      <h3 id="runtime-heading">运行维护状态</h3>
      <div class="admin-metrics">
        <div class="mini-stat"><span>等待补写</span><strong>{{ runtime.journal?.pending_writes ?? '-' }} <small>条</small></strong></div>
        <div class="mini-stat"><span>历史统计</span><strong class="stat-status">{{ runtime.summary?.complete ? '已补算完成' : '补算中' }}</strong></div>
        <div class="mini-stat"><span>本地记录占用</span><strong>{{ ((runtime.journal?.journal_bytes || 0)/1024/1024).toFixed(1) }} <small>MiB</small></strong></div>
      </div>
      <p class="runtime-meta">上次维护：{{ (runtime.maintenance?.maintenance?.completed_at || '-').split('.')[0] }}</p>
      <p v-if="runtime.journal?.oldest_pending" class="runtime-meta">最早待补写：{{ runtime.journal.oldest_pending }}</p>
      <div class="runtime-alerts" role="group" aria-label="按状态查看通知">
        <button v-for="item in alertLinks" :key="item.status" type="button" class="btn" @click="showAlerts(item.status)">
          <span :class="['tag',item.tone]">{{ item.label }}</span>
          <strong>{{ runtime.alerts ? (runtime.alerts[item.status] ?? 0) : '—' }}</strong>
          <ActionIcon name="right" />
        </button>
        <button type="button" class="btn" @click="showAlerts('')"><ActionIcon name="history" />查看通知记录</button>
      </div>
      <p v-if="runtimeError" class="inline-alert warning" role="status">性能状态更新失败：{{ runtimeError }}。保留上次结果，稍后自动重试。</p>
      <RuntimeDiagnostics :runtime="runtime" />
    </section>
    <OperationalWorkbench v-show="['runtime','release','storage'].includes(section)" :section="section"
      :alert-filter="alertFilter" @investigate="$emit('investigate',$event)" @filter-change="saveAlertFilter"
      @notifications-changed="refreshNotifications" />
    <VersionStorage v-if="visited.has('storage')" v-show="section==='storage'" :confirm="confirm" />
    <AccountDirectory v-if="visited.has('accounts')" v-show="section==='accounts'"
      :accounts="accounts" :confirm="confirm" :current-user="currentUser" :refresh="refreshAccounts"
      :loading="!!reading.accounts" :error="errors.accounts" @authorize="taskAccess?.openFor($event)" />
    <TaskAccessEditor v-if="visited.has('accounts')" v-show="section==='accounts'" ref="taskAccess"
      :accounts="accounts" :confirm="confirm" />
    <AuditRecords v-if="visited.has('audit')" v-show="section==='audit'"
      :records="records" :loading="!!reading.audit" :error="errors.audit" />
    </div>
  </section>
</template>
<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import ActionIcon from './ActionIcon.vue';
import { ref, reactive, computed, watch, onMounted, onBeforeUnmount } from 'vue';
import { api } from '../api';
import SettingsNavigation, { settings } from './SettingsNavigation.vue';
import AccountDirectory from './AccountDirectory.vue';
import AuditRecords from './AuditRecords.vue';
import RuntimeDiagnostics from './RuntimeDiagnostics.vue';
import {useRefreshLoop} from '../composables/useRefreshLoop.js';
import LoadingStatus from './LoadingStatus.vue';
import DispatchSettings from './DispatchSettings.vue';
import OperationalWorkbench from './OperationalWorkbench.vue';
import TaskAccessEditor from './TaskAccessEditor.vue';
import VersionStorage from './VersionStorage.vue';
import DatabaseConnections from './DatabaseConnections.vue';
import AiModelSettings from './AiModelSettings.vue';
import PackageRepositorySettings from './PackageRepositorySettings.vue';
import LogStorage from './LogStorage.vue';
import HistoryStoragePolicy from './HistoryStoragePolicy.vue';
import { readFilter, filterValues } from '../investigationRoutes.js';
import { routeHash } from '../routeLocation.js';
defineProps({ currentUser: { type: String, required: true }, confirm: { type: Function, required: true } });
defineEmits(['investigate']);
const alertLinks = [
  { status: 'pending', label: '待发告警', tone: 'info' },
  { status: 'unknown', label: '待核对', tone: 'warning' },
  { status: 'failed', label: '发送失败', tone: 'danger' },
];
const alertFilter = ref(null);
function saveAlertFilter(filter) {
  if (section.value !== 'runtime' || !location.hash.startsWith('#admin')) return;
  const hash = routeHash('admin', { section: 'runtime', panel: 'alerts', ...filterValues(filter) });
  history.replaceState(history.state, '', hash);
}
function showAlerts(status) {
  alertFilter.value = { pid: '', query: '', status, page: 1 };
  saveAlertFilter(alertFilter.value);
}
async function refreshNotifications() {
  // A pending read may still contain counts from before the write.
  if (runtimePending) await runtimePending;
  if (alive && section.value === 'runtime') loadRuntime();
}
const visited=reactive(new Set());
const section=ref('runtime');
const preferredSection = useViewPreference('settings.section', 'runtime', settings.map(item => item.id));
function readSection() {
  const [route, query] = location.hash.slice(1).split('?');
  // Keep the current section while the app confirms navigation outside settings.
  if (!['admin', 'connections', 'repository'].includes(route)) return;
  const params = new URLSearchParams(query);
  const id = route === 'admin' ? params.get('section') ?? preferredSection.value : route;
  section.value = settings.some(item => item.id === id) ? id : 'runtime';
  alertFilter.value = section.value === 'runtime' && params.get('panel') === 'alerts'
    ? readFilter(params, 'alerts') : null;
  visited.add(section.value);
}
function selectSection(id) {
  if (section.value !== id) alertFilter.value = null;
  preferredSection.value = id;
  section.value = id;
  visited.add(id);
  history.replaceState(history.state, '', routeHash('admin', { section: id }));
}
readSection();
onMounted(()=>window.addEventListener('hashchange',readSection));onBeforeUnmount(()=>window.removeEventListener('hashchange',readSection));
const accounts = ref([]), records = ref([]), errors = reactive({}), taskAccess = ref(null);
const refreshLabels = { runtime: '正在更新运行状态…', accounts: '正在更新账户列表…', audit: '正在更新审计记录…' };
const reading = reactive({}), loading = computed(() => Boolean(reading[section.value]));
const runtime = ref({}), runtimeError=ref('');
let runtimePending=null, alive=true;
function loadRuntime(){
  if(runtimePending)return runtimePending;
  reading.runtime=true;
  runtimePending=api.runtime().then(value=>{if(alive){runtime.value=value;runtimeError.value='';}return true;})
    .catch(err=>{if(alive)runtimeError.value=err.message;return false;}).finally(()=>{runtimePending=null;reading.runtime=false;});
  return runtimePending;
}
useRefreshLoop({load:loadRuntime,enabled:()=>section.value==='runtime',interval:30000});
onBeforeUnmount(()=>{alive=false;});
const refreshAccounts = () => loadDirectory('accounts');
const sequences = { accounts: 0, audit: 0 };
async function loadDirectory(id) {
  const sequence = ++sequences[id];
  reading[id] = true;
  errors[id] = '';
  try {
    const rows = id === 'accounts' ? await api.users() : await api.audit();
    if (!Array.isArray(rows)) throw new Error('列表数据不完整，请重新刷新。');
    if (alive && sequence === sequences[id]) {
      if (id === 'accounts') accounts.value = rows;
      else records.value = rows;
      return rows;
    }
  } catch (err) {
    if (alive && sequence === sequences[id]) errors[id] = err.message;
  } finally {
    if (sequence === sequences[id]) reading[id] = false;
  }
}
watch(section, id => {
  if (id === 'accounts' || id === 'audit') loadDirectory(id);
}, { immediate: true });
</script>

<style scoped>
.admin-panel { container: settings / inline-size; }
.settings-refresh { min-height: 40px; min-width: 80px; }
.panel-body { grid-template-columns: minmax(0, 1fr); }
.runtime-status h3 { margin: 0 0 12px; }
.runtime-alerts .btn { gap: 8px; padding: 5px 9px; min-height: 38px; }
.runtime-alerts strong { font-variant-numeric: tabular-nums; }
.runtime-alerts .action-icon { color: var(--muted); }
</style>
