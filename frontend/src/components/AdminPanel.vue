<template>
  <section class="panel admin-panel">
    <LoadingStatus compact :active="loading" :label="refreshLabels[section]" />
    <div class="settings-heading">
      <nav class="settings-nav" aria-label="平台设置分组"><button v-for="item in groups" :key="item.id" class="btn" :class="{primary:group.id===item.id}" :aria-pressed="group.id===item.id" @click="selectSection(item.sections[0].id)">{{ item.label }}</button></nav>
      <button v-if="refreshLabels[section]" class="btn settings-refresh" :disabled="loading" @click="section === 'runtime' ? loadRuntime() : loadDirectory(section)">{{ loading ? '刷新中…' : '刷新' }}</button>
    </div>
    <nav v-if="group.sections.length>1" class="settings-nav" aria-label="平台设置分栏"><button v-for="item in group.sections" :key="item.id" class="btn" :class="{primary:section===item.id}" :aria-pressed="section===item.id" @click="selectSection(item.id)">{{ item.label }}</button></nav>
    <div class="panel-body">
    <div v-if="errors[section]" class="inline-alert danger" role="alert">{{ errors[section] }}</div><div v-if="section === 'accounts' && message" class="inline-alert success" role="status">{{ message }}</div>
    <DatabaseConnections v-if="visited.has('connections')" v-show="section==='connections'" :confirm="confirm" />
    <AiModelSettings v-if="visited.has('ai-models')" v-show="section==='ai-models'" :confirm="confirm" />
    <PackageRepositorySettings v-if="visited.has('repository')" v-show="section==='repository'" />
    <div v-if="visited.has('storage')" v-show="section==='storage'"><HistoryStoragePolicy /><LogStorage /></div>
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
          <span aria-hidden="true">›</span>
        </button>
        <button type="button" class="btn" @click="showAlerts('')">查看通知记录</button>
      </div>
      <p v-if="runtimeError" class="inline-alert warning" role="status">性能状态更新失败：{{ runtimeError }}。保留上次结果，稍后自动重试。</p>
      <RuntimeDiagnostics :runtime="runtime" />
    </section>
    <OperationalWorkbench v-show="['runtime','release','storage'].includes(section)" :section="section"
      :alert-filter="alertFilter" @investigate="$emit('investigate',$event)" @filter-change="saveAlertFilter"
      @notifications-changed="refreshNotifications" />
    <VersionStorage v-show="section==='storage'" />
    <TaskAccessEditor v-show="section==='accounts'" :confirm="confirm" />
    <section v-show="section==='accounts'" class="admin-section" aria-labelledby="accounts-heading">
    <div class="section-heading"><h3 id="accounts-heading">账户管理</h3></div>
    <form class="filter-grid account-form" @submit.prevent="save">
      <div class="form-row"><label for="account-name">用户名</label><input id="account-name" v-model.trim="form.username" class="input" required maxlength="100" :disabled="saving"></div>
      <div class="form-row"><label for="account-password">设置密码</label><input id="account-password" v-model="form.password" class="input" type="password" autocomplete="new-password" minlength="12" placeholder="已有账户留空表示不变" :disabled="saving"></div>
      <div class="form-row"><label for="account-role">角色</label><select id="account-role" v-model="form.role" class="select" :disabled="saving"><option value="viewer">普通用户（只读）</option><option v-if="form.role === 'operator'" value="operator">普通用户（原操作员）</option><option value="admin">管理员</option><option value="maintainer">任务维护员（按任务授权）</option></select></div>
      <div class="filter-actions"><label class="checkbox-row"><input v-model="form.enabled" type="checkbox" :disabled="saving">允许登录</label><button class="btn primary" :disabled="saving">{{ saving ? '正在保存…' : '保存账户' }}</button></div>
    </form>
    <div class="table-wrap"><table><thead><tr><th>用户名</th><th>角色</th><th>状态</th><th>操作</th></tr></thead><tbody><tr v-for="item in accounts" :key="item.username"><td>{{ item.username }}</td><td>{{ roles[item.role] }}</td><td>{{ item.enabled ? '启用' : '禁用' }}</td><td><span v-if="item.managed_by">通过服务配置管理</span><button v-else class="btn" :disabled="saving" @click="edit(item)">编辑</button></td></tr></tbody></table></div>
    </section>
    <section v-show="section==='audit'" class="admin-section" aria-labelledby="audit-heading"><div class="section-heading"><h3 id="audit-heading">最近 100 条操作记录</h3></div><div class="table-wrap"><table><thead><tr><th>操作人</th><th>操作</th><th>对象</th><th>结果</th><th>时间</th></tr></thead><tbody><tr v-for="(item,index) in records" :key="index"><td>{{ item.actor }}</td><td>{{ actionLabel(item.action) }}</td><td>{{ item.target || '-' }}</td><td><span class="tag" :class="item.outcome === 'success' ? 'success' : 'danger'">{{ item.outcome === 'success' ? '成功' : '失败' }}</span></td><td class="nowrap">{{ item.created_at }}</td></tr></tbody></table><p v-if="!records.length" class="table-empty-note">暂无操作记录。</p></div></section>
    </div>
  </section>
</template>
<script setup>
import { ref, reactive, computed, watch, onMounted, onBeforeUnmount } from 'vue';
import { api } from '../api';
import { actionLabel } from '../executionLabels';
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
import { useUnsavedChanges } from '../composables/useUnsavedChanges';
import { readFilter, filterValues } from '../investigationRoutes.js';
import { routeHash } from '../routeLocation.js';
const props = defineProps({ confirm: { type: Function, required: true } });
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
const groups=[{id:'operations',label:'运行与发布',sections:[{id:'runtime',label:'运行策略'},{id:'release',label:'发布设置'}]},{id:'connections',label:'连接与依赖',sections:[{id:'connections',label:'数据库连接'},{id:'repository',label:'依赖仓库'},{id:'ai-models',label:'AI 模型'}]},{id:'accounts',label:'账户与权限',sections:[{id:'accounts',label:'账户权限'}]},{id:'storage',label:'审计与存储',sections:[{id:'audit',label:'审计记录'},{id:'storage',label:'存储清理与备份'}]}];
const sections=groups.flatMap(item=>item.sections);
const visited=reactive(new Set());
const section=ref('runtime');
const group=computed(()=>groups.find(item=>item.sections.some(s=>s.id===section.value)) || groups[0]);
function readSection() {
  const [route, query] = location.hash.slice(1).split('?');
  // Keep the current section while the app confirms navigation outside settings.
  if (!['admin', 'connections', 'repository'].includes(route)) return;
  const params = new URLSearchParams(query);
  const id = route === 'admin' ? params.get('section') : route;
  section.value = sections.some(item => item.id === id) ? id : 'runtime';
  alertFilter.value = section.value === 'runtime' && params.get('panel') === 'alerts'
    ? readFilter(params, 'alerts') : null;
  visited.add(section.value);
}
function selectSection(id){section.value=id;visited.add(id);history.replaceState(null,'',location.pathname+'#admin?section='+id);}
readSection();
onMounted(()=>window.addEventListener('hashchange',readSection));onBeforeUnmount(()=>window.removeEventListener('hashchange',readSection));
const accounts = ref([]), records = ref([]), errors = reactive({}), message = ref(''), saving = ref(false);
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
const roles = {viewer:'普通用户',operator:'普通用户（原操作员）',admin:'管理员',maintainer:'任务维护员'};
const form = reactive({username:'',password:'',role:'viewer',enabled:true});
const { dirty: accountDirty, saved: markAccountSaved } = useUnsavedChanges(() => ({ ...form }));
async function edit(item) {
  if (saving.value) return;
  if (accountDirty.value && !await props.confirm({
    title: '放弃未保存的账户修改？',
    message: '读取账户会覆盖表单中尚未保存的修改。',
    confirmText: '放弃修改',
    cancelText: '继续编辑',
    danger: true,
  })) return;
  Object.assign(form, { username: item.username, password: '', role: item.role, enabled: Boolean(item.enabled) });
  markAccountSaved();
  message.value = '';
}
const sequences = { accounts: 0, audit: 0 };
async function loadDirectory(id) {
  const sequence = ++sequences[id];
  reading[id] = true;
  errors[id] = '';
  try {
    const rows = id === 'accounts' ? await api.users() : await api.audit();
    if (alive && sequence === sequences[id]) {
      if (id === 'accounts') accounts.value = rows;
      else records.value = rows;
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
async function save() {
  if (saving.value) return;
  saving.value = true;
  try {
    message.value = await api.saveUser({ ...form });
    form.password = '';
    markAccountSaved();
    await loadDirectory('accounts');
  } catch (err) {
    errors.accounts = err.message;
  } finally {
    saving.value = false;
  }
}
</script>

<style scoped>
.settings-heading, .settings-nav { display: flex; align-items: start; flex-wrap: wrap; gap: 8px; }
.settings-heading, .admin-panel > .settings-nav { padding: 16px 20px; border-bottom: 1px solid var(--line); }
.settings-nav .btn, .settings-refresh { min-height: 40px; }
.settings-refresh { margin-inline-start: auto; }
.runtime-status h3 { margin: 0 0 12px; }
.runtime-alerts .btn { gap: 8px; padding: 5px 9px; min-height: 38px; }
.runtime-alerts strong { font-variant-numeric: tabular-nums; }
.runtime-alerts [aria-hidden] { color: var(--muted); font-size: 18px; }
</style>
