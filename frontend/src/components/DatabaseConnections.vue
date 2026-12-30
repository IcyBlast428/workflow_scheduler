<template>
  <section class="panel connection-panel">
    <div class="panel-head"><h2>数据库连接</h2></div>
    <nav class="connection-tabs" aria-label="数据库连接分类">
      <button class="btn section-tab" :aria-pressed="tab==='business'" @click="tab='business'">业务数据库 · {{ profiles.length }}</button>
      <button class="btn section-tab" :aria-pressed="tab==='platform'" @click="tab='platform'">平台数据库</button>
      <button class="btn section-tab" :aria-pressed="tab==='nacos'" @click="tab='nacos'">Nacos 连接</button>
    </nav>
    <PlatformDatabase v-show="tab==='platform'" :confirm="confirm" />
    <NacosSettings v-if="nacosVisited" v-show="tab==='nacos'" :active="tab==='nacos'" :confirm="confirm" />
    <div v-show="tab==='business'" class="panel-body connection-body">
      <div class="connection-list-tools" ref="tools" tabindex="-1">
        <label>查找业务连接<input class="input" type="search" v-model.trim="query" placeholder="名称、标识、类型、环境或负责人" /></label>
        <label>连接状态<select class="select" v-model="status">
          <option value="">全部状态</option>
          <option v-for="(label, key) in statuses" :key="key" :value="key">{{ label }} · {{ counts[key] }}</option>
        </select></label>
        <button class="btn" :disabled="locked" @click="load">刷新业务连接</button>
        <button class="btn primary" :disabled="locked || Boolean(pendingId)" @click="choose(empty())"><ActionIcon name="add" />新建业务连接</button>
      </div>
      <div class="inventory-bar">
        <div class="inventory-summary">
          <span>匹配 <strong>{{ filteredProfiles.length }}</strong> / {{ profiles.length }} 条</span>
          <button v-if="query || status" class="btn subtle link-btn" @click="query=''; status=''"><ActionIcon name="close" />清空筛选</button>
          <button v-if="form.revision || dirty" class="btn subtle link-btn" @click="locate(editor)"><ActionIcon name="down" />{{ dirty ? '继续编辑草稿' : '定位编辑区' }}</button>
        </div>
        <ReviewPager v-model="page" :total="filteredProfiles.length" :size="pageSize" label="业务连接分页" />
      </div>
      <LoadingStatus compact :active="loading" label="正在读取连接设置…" />
      <p v-if="loadError" class="inline-alert danger" role="alert">{{ loadError }}</p>
      <div class="table-scroll" ref="list" role="region" tabindex="0" aria-label="业务连接列表">
        <table class="connection-table">
          <thead><tr><th>业务连接</th><th>数据库类型</th><th>环境</th><th>关联任务</th><th>状态</th><th>管理</th></tr></thead>
          <tbody>
            <tr v-for="item in visibleProfiles" :key="item.id" class="connection-row" :class="{'selected-row': form.revision && form.id===item.id}">
              <td class="identity"><strong :title="item.name">{{ item.name || item.id }}</strong><small class="mono" :title="item.id">{{ item.id }}</small></td>
              <td class="dialect">{{ typeLabel(item.dialect) }}<small>{{ item.source==='nacos'?'Nacos 配置':'直接配置' }}</small></td>
              <td class="environment">{{ item.environment || '未标记' }}</td>
              <td class="references"><span>关联任务 </span>{{ usageById.get(item.id)?.usage?.length || 0 }}</td>
              <td class="state"><span class="tag" :class="tone(item)">{{ statuses[statusOf(item)] }}</span></td>
              <td class="edit"><button class="btn" :aria-label="'编辑 ' + item.id" :disabled="locked || Boolean(pendingId)" @click="choose(item)">编辑</button></td>
            </tr>
            <tr v-if="!filteredProfiles.length"><td colspan="6" class="hint">{{ loading ? '正在读取连接设置…' : loadError && !profiles.length ? '暂时无法读取连接，请刷新重试。' : profiles.length ? '没有匹配的连接。' : '尚无业务连接，请先新建，再授权给任务。' }}</td></tr>
          </tbody>
        </table>
      </div>
      <form class="surface-card connection-editor" @submit.prevent="run('save')">
        <header ref="editor" tabindex="-1">
          <h3>{{ form.revision ? '编辑业务连接 · ' + form.id : '新建业务连接' }}</h3>
          <span v-if="form.revision" class="tag" :class="tone(form)">{{ statuses[statusOf(form)] }}</span>
          <span v-if="dirty" class="tag warning">未保存</span>
          <button type="button" class="btn subtle link-btn" @click="locate(tools)"><ActionIcon name="up" />返回连接列表</button>
        </header>
        <section v-if="form.revision" class="usage-summary">
          <h4>关联任务与测试</h4>
          <p v-if="!usage?.usage?.length" class="hint">暂无关联任务。</p>
          <details v-else>
            <summary>查看 {{ usage.usage.length }} 个关联任务</summary>
            <ul><li v-for="task in usage.usage" :key="task.pid">{{ task.name }} · {{ task.pid }}</li></ul>
          </details>
          <p v-if="usage?.last_test?.at" class="hint">最近测试 {{ displayDateTime(usage.last_test.at) }} · {{ usage.last_test.ready?'通过':'未通过' }}<template v-if="usage.last_test.elapsed_ms != null"> · {{ usage.last_test.elapsed_ms }} ms</template></p>
          <p v-else class="hint">尚无测试记录。</p>
        </section>
        <p v-if="!canEditForm" class="inline-alert warning">此连接来自 Nacos，当前账号仅可查看。远端读取、修改及状态管理仅限内置管理员。</p>
        <p v-if="pendingId" class="inline-alert warning">状态已写入，正在等待刷新后的连接信息。</p>
        <p v-else-if="stale" class="inline-alert warning">列表中的连接已更新或移除，编辑区仍保留原内容。请刷新列表并重新选择。</p>
        <div v-if="loadError && message" class="inline-alert warning">列表未能刷新，请勿重复提交。<button type="button" class="btn subtle link-btn" @click="load"><ActionIcon name="retry" />重试刷新</button></div>
        <fieldset :disabled="locked || !canEditForm || stale">
          <label>业务配置来源<select class="select" v-model="form.source" @change="invalidateNacos"><option value="direct">直接配置</option><option value="nacos" :disabled="!canManageNacos">Nacos 配置</option></select></label>
          <NacosBindingFields v-if="form.source==='nacos'" v-model="form.nacos" :md5="form.nacos_md5" :disabled="!canEditForm || Boolean(busy) || loading" @invalidated="invalidateNacos" @loaded="loadNacos" @busy="nacosLoading=$event" />
          <div class="connection-grid">
            <label>连接标识<input aria-label="连接标识" v-model.trim="form.id" class="input" required :readonly="Boolean(form.revision)" pattern="[A-Za-z][A-Za-z0-9_-]{0,99}" maxlength="100" placeholder="例如 reports"><small class="hint">已有连接标识不能修改。</small></label>
            <label>连接名称<input v-model.trim="form.name" class="input" maxlength="100"></label>
            <label>数据库类型<select aria-label="数据库类型" v-model="form.dialect" class="select" @change="changeDialect"><option v-for="item in types" :key="item.dialect" :value="item.dialect">{{ item.label }}</option></select><small v-if="selectedType" class="hint">{{ selectedType.package }} · {{ driverStatus(selectedType) }}</small></label>
            <label>数据库地址<input v-model.trim="form.host" class="input" required maxlength="253" placeholder="主机名或 IP"></label>
            <label>端口<input v-model.number="form.port" class="input" type="number" required min="1" max="65535"></label>
            <label>{{ selectedType?.database_label || '数据库名称' }}<input v-model.trim="form.database" class="input" required maxlength="64"></label>
            <label>数据库用户名<input v-model.trim="form.user" class="input" required maxlength="100" autocomplete="off"></label>
            <label>数据库密码<input aria-label="数据库密码" v-model="form.password" type="password" class="input" :required="!form.password_set" maxlength="1024" autocomplete="new-password" :placeholder="form.password_set?'留空保留原密码':''"><small class="hint">密码加密保存，接口不回传原文。</small></label>
            <label>负责人<input v-model.trim="form.owner" class="input" maxlength="100"></label><label>用途<input v-model.trim="form.purpose" class="input" maxlength="500"></label><label>环境标签<input v-model.trim="form.environment" class="input" maxlength="30"></label>
            <label v-if="selectedType?.odbc_driver">ODBC 驱动名称<input v-model.trim="form.driver" class="input" required maxlength="120" :placeholder="selectedType.default_driver" /><small v-if="!selectedType.driver_ready" class="hint">服务端和任务环境均需安装对应驱动。</small></label>
            <label>连接加密<select v-model="form.tls" class="select"><option v-for="mode in selectedType?.tls_modes || ['disabled','verify_identity']" :key="mode" :value="mode">{{ tlsLabels[mode] }}</option></select><small v-if="selectedType?.tls_note" class="hint">{{ selectedType.tls_note }}</small></label>
            <label v-if="form.tls==='verify_identity' && selectedType?.ca_file!==false">服务器 CA 证书路径<input v-model.trim="form.ssl_ca" class="input" required><small class="hint">Web、调度和任务环境均须可读。</small></label>
          </div>
          <details class="disclosure"><summary>连接池设置</summary><div class="disclosure-body"><label class="checkbox-row"><input v-model="form.pool_enabled" type="checkbox">启用连接池</label><div v-if="form.pool_enabled" class="connection-grid"><label>常驻连接上限<input v-model.number="form.pool_size" class="input" type="number" min="1" max="20" required></label><label>临时额外连接上限<input v-model.number="form.max_overflow" class="input" type="number" min="0" max="20" required></label><label>连接回收周期（秒）<input v-model.number="form.pool_recycle" class="input" type="number" min="30" max="3600" required></label><label>等待空闲连接（秒）<input v-model.number="form.pool_timeout" class="input" type="number" min="1" max="120" required></label></div><p class="hint">同一进程复用连接池，各任务子进程独立计数，请按任务并发评估业务库连接数。</p></div></details>
          <p v-if="form.source==='nacos'" class="hint">测试不会发布配置；保存会同步到 Nacos，其他消费者也会读到修改。停用、归档或删除仅修改本地登记，不删除 Nacos 配置。</p>
          <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
          <p v-if="message && !loading" class="inline-alert success" role="status">{{ message }}</p>
          <div v-if="canEditForm" class="filter-actions"><button type="button" class="btn" :disabled="form.source==='nacos' && !form.nacos_md5" @click="run('test')">{{ busy==='test'?'测试中…':'测试连接' }}</button><button class="btn primary" type="submit" :disabled="form.source==='nacos' && !form.nacos_md5">{{ busy==='save'?'保存中…':'测试并保存' }}</button></div>
          <section v-if="form.revision && canEditForm" class="lifecycle">
            <h4>连接状态管理</h4>
            <p class="hint">状态变更在下次建立连接时生效。{{ references ? '已关联 ' + references + ' 个任务，请先核对依赖。' : '未发现显式关联，请另行核对动态使用的任务。' }}</p>
            <div class="filter-actions">
              <button type="button" class="btn" @click="change(form.enabled?'disable':'enable')">{{ form.enabled?'停用连接':'启用连接' }}</button>
              <button type="button" class="btn" :disabled="form.archived" @click="change('archive')">归档连接</button>
            </div>
            <template v-if="!form.enabled">
              <p class="hint">{{ references ? '删除前请先解除全部任务关联。' : '删除后无法恢复，请输入完整连接标识确认。' }}</p>
              <div class="filter-actions">
                <input v-model="confirmation" class="input" aria-label="删除连接确认" placeholder="输入完整连接标识">
                <button type="button" class="btn danger" :disabled="confirmation!==form.id || Boolean(references)" @click="change('delete')">删除已停用连接</button>
              </div>
            </template>
          </section>
        </fieldset>
      </form>
    </div>
  </section>
</template>
<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import ActionIcon from './ActionIcon.vue';
import {computed,nextTick,ref,watch,onMounted,onBeforeUnmount} from 'vue';
import ReviewPager from './ReviewPager.vue';
import {api} from '../api';
import {displayDateTime} from '../timebase';
import {useUnsavedChanges} from '../composables/useUnsavedChanges';
import LoadingStatus from './LoadingStatus.vue';
import PlatformDatabase from './PlatformDatabase.vue';
import NacosSettings from './NacosSettings.vue';
import NacosBindingFields from './NacosBindingFields.vue';
const props=defineProps({confirm:Function});
// 分栏通过 v-show 保留草稿；Nacos 设置首次访问时再加载，避免无关的远端管理请求。
const tab = useViewPreference('connections.tab', 'business', ['business', 'platform', 'nacos']);
const query=ref(''),nacosVisited=ref(tab.value === 'nacos'),nacosLoading=ref(false);
watch(tab,value=>{if(value==='nacos')nacosVisited.value=true;});
const tlsLabels={disabled:'不使用 TLS',require:'TLS（仅加密）',verify_identity:'TLS（校验证书和主机名）'};
const state=ref({}),profiles=ref([]),types=ref([]),usages=ref([]),error=ref(''),message=ref(''),busy=ref(''),loading=ref(false),confirmation=ref('');
const empty=()=>({source:'direct',nacos:{},nacos_md5:'',nacos_settings_token:'',id:'',name:'',host:'',port:5432,database:'',user:'',password:'',password_set:false,dialect:'postgresql',revision:0,tls:'disabled',ssl_ca:'',pool_enabled:true,driver:'',pool_size:1,max_overflow:1,pool_recycle:600,pool_timeout:10,owner:'',purpose:'',environment:'',enabled:true});
const form=ref(empty());const {dirty,saved}=useUnsavedChanges(()=>form.value);
const canManageNacos=computed(()=>state.value.can_manage_nacos===true);
const canEditForm=computed(()=>canManageNacos.value || (form.value.source!=='nacos'
  && !profiles.value.some(profile=>profile.id===form.value.id && profile.source==='nacos')));
const tools = ref(null), list = ref(null), editor = ref(null);
const status = ref(''), page = ref(1), pageSize = 20;
const loadError = ref(''), pendingId = ref('');
const locked = computed(() => Boolean(busy.value || loading.value || nacosLoading.value));
const usageById = computed(() => new Map(usages.value.map(item => [item.id, item])));
const usage = computed(() => usageById.value.get(form.value.id));
const references = computed(() => usage.value?.usage?.length || 0);
const selected = computed(() => profiles.value.find(item => item.id === form.value.id));
const stale = computed(() => Boolean(pendingId.value || (form.value.revision && selected.value?.revision !== form.value.revision)));
const selectedType=computed(()=>types.value.find(p=>p.dialect===form.value.dialect));
const typeLabel=dialect=>types.value.find(t=>t.dialect===dialect)?.label || dialect;
const driverStatus=type=>type.driver_ready?'驱动就绪':type.available&&type.odbc_driver?'需安装 ODBC 驱动':'需安装驱动';
const statuses = { enabled: '已启用', disabled: '已停用', archived: '已归档' };
const statusOf = item => item.archived ? 'archived' : item.enabled === false ? 'disabled' : 'enabled';
const tone = item => ({ enabled:'success', disabled:'warning', archived:'info' })[statusOf(item)];
const counts = computed(() => {
  const result = {enabled: 0, disabled: 0, archived: 0};
  for (const item of profiles.value) result[statusOf(item)]++;
  return result;
});
const filteredProfiles = computed(() => {
  const keyword = query.value.toLowerCase();
  return profiles.value.filter(p => (!status.value || statusOf(p) === status.value)
    && (!keyword || [p.id, p.name, p.environment, p.owner, p.dialect, typeLabel(p.dialect),
      p.source==='nacos' ? 'Nacos 配置' : '直接配置'].join(' ').toLowerCase().includes(keyword)));
});
const visibleProfiles = computed(() => filteredProfiles.value.slice((page.value-1)*pageSize, page.value*pageSize));
watch([query,status], () => { page.value=1; });
watch(() => filteredProfiles.value.length, n => { page.value=Math.min(page.value, Math.ceil(n/pageSize) || 1); });
watch([page,query,status], () => { if (list.value) list.value.scrollTop=0; });
function locate(element) {
  element?.focus({preventScroll:true});
  element?.scrollIntoView({block:'start'});
}
let generation=0;
// 接口只返回 password_set；空密码表示沿用已存密文，不能把掩码当成真实密码回传。
function assign(item){form.value={...empty(),...item,nacos:JSON.parse(JSON.stringify(item.nacos||{})),nacos_md5:'',nacos_settings_token:'',password:''};confirmation.value='';saved();}
// 定位改变后旧 MD5 和密码状态不能用于另一份 JSON，必须先显式读取。
function invalidateNacos(){form.value.nacos_md5='';form.value.nacos_settings_token='';form.value.password='';if(form.value.source==='nacos')form.value.password_set=false;}
function loadNacos(result){const value=result.profile||{};for(const key of ['host','port','database','user','schema','password_set'])if(key in value)form.value[key]=value[key];form.value.password='';form.value.nacos=result.binding||form.value.nacos;form.value.nacos_md5=result.md5;form.value.nacos_settings_token=result.nacos_settings_token;message.value='已读取 Nacos 配置，可编辑连接信息后测试或同步保存。';error.value='';}
// 端口、驱动与 TLS 能力来自后端类型目录，换类型时清空不适用的旧驱动/证书设置。
function changeDialect(){form.value.port=selectedType.value?.port || 5432;form.value.driver=selectedType.value?.default_driver || '';form.value.tls='disabled';form.value.ssl_ca='';}
// 常规刷新保留草稿，只有状态变更成功后才用服务端新版本替换编辑器。
async function load() {
  const seq = ++generation;
  loading.value = true;
  loadError.value = '';
  try {
    const [s,u] = await Promise.all([api.databaseConnections(), api.connectionUsage()]);
    if (seq !== generation) return;
    state.value = s;
    profiles.value = s.profiles;
    types.value = s.supported_databases;
    usages.value = u;
    if (pendingId.value) {
      assign(profiles.value.find(p => p.id === pendingId.value) || empty());
      pendingId.value = '';
    }
  } catch (e) {
    if (seq === generation) loadError.value = '业务连接列表刷新失败。' + e.message;
  } finally {
    if (seq === generation) loading.value = false;
  }
}
async function choose(item) {
  if (locked.value || pendingId.value) return;
  if (dirty.value && !await props.confirm({title:'放弃未保存的修改？', message:'切换连接会丢失未保存内容。', confirmText:'切换', cancelText:'继续编辑'})) return;
  assign(item);
  message.value = error.value = '';
  await nextTick();
  locate(editor.value);
}
async function run(action) {
  if (locked.value || stale.value || !canEditForm.value) return;
  const nacos = form.value.source==='nacos';
  if (nacos && !form.value.nacos_md5) {
    error.value = '请先读取 Nacos 配置，再测试或保存。';
    return;
  }
  if (action==='save' && nacos && !await props.confirm({title:'同步业务连接至 Nacos？', message:'通过数据库连接测试后，将修改同步到这份 Nacos JSON。其他消费者也会读到修改，当前运行中的任务保留原配置，下次执行读取新配置。', confirmText:'测试并同步保存'})) return;
  if (action==='save' && !nacos && dirty.value && form.value.revision && references.value
    && !await props.confirm({title:'更新关联任务使用的连接？', message:form.value.id+' 已关联 '+references.value+' 个任务。测试通过后将保存修改，下次执行使用新配置。',confirmText:'确认测试并保存'})) return;
  busy.value = action;
  error.value = message.value = '';
  try {
    const result = await api.changeDatabaseConnection(action,form.value);
    if (action==='save') {
      // 后续刷新失败时，仍以保存接口返回的版本为准，防止重新选中旧版本。
      const index = profiles.value.findIndex(item => item.id === result.profile.id);
      if (index < 0) profiles.value.push(result.profile);
      else profiles.value[index] = result.profile;
      assign(result.profile);
      message.value = result.nacos_synced ? '业务连接已同步至 Nacos 并保存，下次任务执行生效，运行中任务保留原配置。' : '业务连接已保存，下次任务执行生效，运行中任务保留原配置。';
    } else {
      message.value = '连接测试通过。' + (nacos?'尚未写入 Nacos。':'未保存配置。');
    }
    await load();
  } catch (e) { error.value=e.message; }
  finally { busy.value=''; }
}
async function change(action) {
  if (locked.value || stale.value || !canEditForm.value) return;
  const {id,revision} = form.value;
  const label = {enable:'启用',disable:'停用',archive:'归档',delete:'删除'}[action];
  const impact = [
    id+' 将'+label+'，已关联 '+references.value+' 个任务，请核对依赖及动态使用。',
    action==='delete' ? '删除后无法恢复。' : '下次建立连接时生效。',
    dirty.value ? '确认后将放弃未保存的修改。' : '',
    selected.value?.source==='nacos' ? '此操作仅修改本地登记，不删除 Nacos 配置。' : '',
  ].join('');
  if (!await props.confirm({title:label+'业务连接',message:impact,confirmText:'确认操作',danger:action!=='enable' || dirty.value})) return;
  busy.value = action;
  error.value = message.value = '';
  try {
    await api.connectionLifecycle({id,action,revision,confirm:confirmation.value});
    pendingId.value = id;
    assign(selected.value || empty());
    message.value = '连接状态已更新。'+id+' 已'+label+'。';
    await load();
  } catch (e) { error.value=e.message; }
  finally { busy.value=''; }
}
onMounted(load);onBeforeUnmount(()=>generation++);
</script>
<style scoped>
.connection-tabs,.connection-list-tools,.inventory-bar,.inventory-summary,header,.usage-summary,.filter-actions {
  display:flex; flex-wrap:wrap; align-items:center; gap:10px;
}
.connection-tabs { padding:16px var(--panel-padding) 0; gap:8px; }
.connection-body { min-width:0; gap:14px; container: inventory / inline-size; }
.connection-body > *,fieldset > *,label,header h3 { min-width:0; }
.connection-list-tools { align-items:end; }
.connection-list-tools label:first-child { flex:1 1 225px; }
.connection-list-tools label:nth-child(2) { flex:0 1 150px; }
.inventory-bar { justify-content:space-between; }
.inventory-summary { color:var(--muted-strong); font-size:13px; font-variant-numeric:tabular-nums; }
.inventory-summary strong,h3,h4,.identity strong { color:var(--ink-strong); }
.inline-alert .link-btn { justify-self: start; }
.connection-body > .loading-status { margin-block:-6px; }
.table-scroll { overflow:auto; max-height:clamp(300px,44vh,500px); border:1px solid var(--line); border-radius:var(--radius); }
.connection-table { min-width:0; table-layout:fixed; }
.connection-table td,.connection-table th { padding:10px; text-align:left; vertical-align:middle; overflow-wrap:anywhere; }
.connection-table th:nth-child(2) { width:21%; }
.connection-table th:nth-child(3) { width:15%; }
.connection-table th:nth-child(4),.connection-table th:nth-child(5) { width:82px; }
.connection-table th:last-child { width:74px; }
.connection-table td { font-size:13px; }
.connection-table tr:last-child td { border-bottom:none; }
.connection-table small { display:block; color:var(--muted-strong); margin-top:3px; font-size:12px; }
.connection-table .btn { min-height:32px; padding:4px 10px; }
.identity strong,.identity .mono { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.references span { display:none; }
.selected-row { background:var(--brand-soft); box-shadow:inset 3px 0 var(--brand); }
.connection-editor { display:grid; grid-template-columns:minmax(0,1fr); gap:16px; margin-top:4px; overflow-wrap:anywhere; }
header,.connection-list-tools { scroll-margin-top:84px; }
header .link-btn { margin-left:auto; }
.connection-body :is(p,h3,h4) { margin:0; }
h3 { font-size:16px; }
h4 { font-size:14px; }
.usage-summary { padding:12px; border-radius:var(--radius); background:var(--panel-soft); gap:8px 18px; }
.usage-summary details { min-width:0; font-size:13px; color:var(--muted-strong); }
.usage-summary summary { cursor:pointer; color:var(--brand); }
.usage-summary ul { max-height:160px; overflow:auto; padding-left:18px; margin-bottom:0; }
.connection-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(220px,100%),1fr)); gap:16px; }
fieldset { border:0; padding:0; margin:0; display:grid; grid-template-columns:minmax(0,1fr); gap:16px; min-width:0; }
label { display:grid; grid-template-columns:minmax(0,1fr); gap:7px; align-content:start; }
.checkbox-row { display:flex; align-items:center; }
.filter-actions input { max-width:300px; }
.lifecycle { display:grid; gap:10px; padding-top:16px; border-top:1px solid var(--line); }
@container inventory (max-width:660px) {
  .connection-table,.connection-table tbody { display:block; }
  .connection-table thead { position:absolute; clip-path:inset(50%); width:1px; height:1px; overflow:hidden; }
  .connection-table tr { display:block; }
  .connection-table .connection-row {
    display:grid; grid-template-columns:minmax(0,1fr) auto auto;
    grid-template-areas:'name name state' 'type env edit' 'type refs edit';
    padding:12px; gap:4px 12px; align-items:center;
  }
  .connection-table tr+tr { border-top:1px solid var(--line); }
  .connection-row td { min-width:0; border:none; padding:0; }
  .identity { grid-area:name; }
  .dialect { grid-area:type; }
  .state { grid-area:state; justify-self:end; }
  .edit { grid-area:edit; justify-self:end; }
  .environment { grid-area:env; max-width:9ch; }
  .references { grid-area:refs; }
  .references span { display:inline; }
  .connection-row .references,.connection-row .environment { color:var(--muted-strong); font-size:12px; }
}
@container inventory (max-width:460px) {
  .connection-list-tools label:first-child { flex-basis:100%; }
  .connection-list-tools label:nth-child(2) { flex:1 1 100%; }
  .connection-list-tools .btn { flex:1; padding-inline:8px; }
  .connection-table .connection-row { gap:5px 8px; padding:10px; }
}
@container inventory (max-width:340px) {
  .connection-table .connection-row {
    grid-template-columns:minmax(0,1fr) auto;
    grid-template-areas:'name state' 'type edit' 'env refs';
  }
  .environment { max-width:none; }
}
</style>
