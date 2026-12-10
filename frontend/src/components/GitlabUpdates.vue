<template>
  <div class="gitlab-workspace">
    <section class="surface-card gitlab-intro">
      <div class="gitlab-heading">
        <h3>GitLab</h3>
        <div class="gitlab-actions">
          <button class="btn" :disabled="loading" @click="refresh">刷新列表</button>
          <button v-if="canConfigure" class="btn primary" :disabled="!settings?.enabled || state?.scanning || checking" @click="scan">{{ state?.scanning || checking ? '正在检查…' : '立即检查' }}</button>
        </div>
      </div>
      <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
      <p v-if="settingsError" class="inline-alert danger" role="alert">{{ settingsError }}</p>
      <p v-if="message" class="inline-alert success" role="status">{{ message }}</p>
      <div v-if="state || taskChanges" class="gitlab-status">
        <span v-if="!(state?.enabled ?? taskChanges?.enabled)" class="badge">未连接</span>
        <span v-else-if="state?.checked_at || taskChanges?.checked_at" class="hint">最近检查 {{ timeLabel(state?.checked_at || taskChanges?.checked_at) }}</span>
        <span v-if="state?.enabled && !state.count && !state.error && !state.scanning && !checking" class="hint">
          {{ state.checked_at ? '暂无版本差异' : '等待首次检查' }}
        </span>
        <button v-if="state?.unread" class="btn" @click="acknowledge">标记本批已读</button>
      </div>
      <p v-if="state?.error" class="inline-alert danger" role="alert">{{ state.error }}<span v-if="state.count">（保留上次结果）</span></p>
      <details v-if="state?.warnings?.length" class="gitlab-warnings">
        <summary>检查提示（{{ state.warnings.length }}）</summary>
        <ul><li v-for="warning in state.warnings" :key="warning">{{ warning }}</li></ul>
      </details>
    </section>

    <section v-if="taskChanges?.enabled || pendingTasks.length || taskError || taskChanges?.error" class="surface-card gitlab-task-list" aria-label="待审查任务">
      <h3>待审查任务<span v-if="pendingTasks.length" class="badge">{{ pendingTasks.length }}</span></h3>
      <p v-if="taskError || taskChanges?.error" class="inline-alert warning" role="alert">{{ taskError || taskChanges.error }}</p>
      <p v-else-if="!pendingTasks.length" class="hint">{{ taskChanges.complete ? '暂无待审查任务' : '任务检查尚未完成' }}</p>
      <ul v-if="pendingTasks.length">
        <li v-for="item in pendingTasks" :key="item.id" class="gitlab-task-row">
          <div>
            <h4>{{ item.recovery?.task_name || item.task_name }}</h4>
            <p class="hint">{{ item.group_name }} / {{ item.folder_name }}</p>
            <p v-if="item.error" class="danger-text">{{ item.error }}</p>
            <template v-if="canConfigure && migration?.id === item.id">
              <p>{{ migration.old_source.path }} → {{ migration.project }}/{{ migration.path }} @ {{ short(migration.sha) }}</p>
              <details v-if="migration.differences.length">
                <summary>与生效代码的差异（{{ migration.differences.length }}）</summary>
                <ul><li v-for="file in migration.differences" :key="file.path">{{ file.status }} · {{ file.path }}</li></ul>
              </details>
              <p v-else>文件与当前生效版本一致。</p>
            </template>
          </div>
          <div class="gitlab-actions">
            <span class="tag" :class="item.kind === 'delete' ? 'danger' : 'info'">{{ changeLabels[item.kind] || '待审查' }}</span>
            <button v-if="item.source_migration && canConfigure" type="button" class="btn" :disabled="migrating" @click="migrate(item)">
              {{ migration?.id === item.id ? '确认仅迁移来源' : '预览来源迁移' }}
            </button>
            <span v-else-if="item.kind === 'recover' && !canConfigure" class="hint">仅管理员可恢复</span>
            <button v-else class="btn" type="button" :disabled="item.blocked" @click="$emit('release', item.pid)">
              {{ item.kind === 'recover' ? '恢复原任务' : item.kind === 'delete' ? '查看删除变更' : '审查并发布' }}
            </button>
          </div>
        </li>
      </ul>
    </section>

    <details v-if="canConfigure && settings" class="surface-card gitlab-settings">
      <summary>GitLab 设置</summary>
      <form @submit.prevent="save">
        <fieldset :disabled="saving">
          <div class="gitlab-form-grid">
            <label>GitLab 地址<input v-model.trim="form.url" class="input" type="url" required placeholder="https://gitlab.example.com" maxlength="1000"></label>
            <label>任务项目 ID 或路径<input v-model.trim="form.project" class="input" required placeholder="group/project" maxlength="300"></label>
            <label>目标分支<input v-model.trim="form.target" class="input" required maxlength="200"></label>
            <label>检查间隔（秒）<input v-model.number="form.interval" class="input" type="number" min="60" max="3600" required></label>
            <label>只读访问令牌<input v-model="form.token" class="input" type="password" autocomplete="new-password" maxlength="2048" :placeholder="settings.token_set ? '已保存，留空保留' : '私有项目需要 read_api 权限'"></label>
            <label>HTTPS 内部 CA 路径（可选）<input v-model.trim="form.ca_bundle" class="input" maxlength="1024" placeholder="服务端可读的 CA 文件路径"></label>
            <label>任务代码根目录（每行一项）<textarea v-model="taskRoots" class="input" rows="3" required></textarea></label>
            <label>公共模块 / 依赖路径（每行一项）<textarea v-model="sharedPaths" class="input" rows="3" required></textarea></label>
          </div>
          <div class="gitlab-actions gitlab-options">
            <label><input v-model="form.enabled" type="checkbox"> 自动检查</label>
            <label><input v-model="form.allow_http" type="checkbox"> 允许内网 HTTP（令牌将通过明文连接传输）</label>
            <label v-if="settings.token_set"><input v-model="form.clear_token" type="checkbox"> 清除已保存令牌</label>
          </div>
          <details class="gitlab-baseline">
            <summary>独立平台仓库</summary>
            <div class="gitlab-form-grid">
              <label>平台项目 ID 或路径<input v-model.trim="form.platform_project" class="input" placeholder="留空使用任务仓库" maxlength="300"></label>
              <template v-if="form.platform_project">
                <label>平台目标分支<input v-model.trim="form.platform_target" class="input" required maxlength="200"></label>
                <label>平台只读令牌<input v-model="form.platform_token" class="input" type="password" autocomplete="new-password" maxlength="2048" :placeholder="settings.platform_token_set ? '已保存，留空保留' : '私有平台项目需要 read_api 权限'"></label>
                <label v-if="settings.platform_token_set"><input v-model="form.clear_platform_token" type="checkbox"> 清除平台令牌</label>
              </template>
            </div>
          </details>
          <div class="gitlab-baseline">
            <label for="gitlab-platform-commit">平台已部署提交</label>
            <div class="gitlab-actions"><input id="gitlab-platform-commit" v-model.trim="form.platform_commit" class="input" maxlength="64" placeholder="完整 SHA，可留空"><button v-if="settings.running_commit" class="btn" type="button" @click="form.platform_commit = settings.running_commit">使用当前程序提交</button></div>
            <small class="hint">留空仅跳过平台版本对比。</small>
          </div>
          <div class="gitlab-binding-head"><strong>任务目录与已发布提交</strong><button class="btn" type="button" @click="form.tasks.push({ pid: '', path: '', commit: '' })">添加任务绑定</button></div>
          <p class="hint">目录改名或移动时，绑定原任务可保留编号。</p>
          <div v-for="(task, index) in form.tasks" :key="index" class="gitlab-binding">
            <label>任务编号<select v-model="task.pid" class="select" required><option value="">选择任务</option><option v-for="item in tasks" :key="item.pid" :value="item.pid">{{ item.task_name }} · {{ item.pid }}</option><option v-if="task.pid && !tasks.some(item => item.pid === task.pid)" :value="task.pid">{{ task.pid }}</option></select></label>
            <label>仓库中的任务目录<input v-model.trim="task.path" class="input" required placeholder="app/jobs/group/job"></label>
            <label>当前已发布提交<input v-model.trim="task.commit" class="input" maxlength="64" placeholder="完整提交 SHA"></label>
            <button class="btn" type="button" :aria-label="`移除任务绑定 ${index + 1}`" @click="form.tasks.splice(index, 1)">移除</button>
          </div>
          <button class="btn primary" type="submit">{{ saving ? '保存中…' : '保存 GitLab 设置' }}</button>
          <p class="hint">推送通知地址为 <code>/api/integrations/gitlab/webhook</code>。在服务配置和 GitLab 中设置同一个独立令牌。</p>
        </fieldset>
      </form>
    </details>

    <p v-if="loading && !state && !taskChanges" role="status">正在读取更新…</p>
    <div v-if="state?.count" class="gitlab-review-layout">
      <section class="surface-card gitlab-update-list" aria-label="代码更新列表">
        <div class="gitlab-filters">
          <button v-for="choice in filters" :key="choice.id" class="btn" :aria-pressed="filter === choice.id" @click="filter = choice.id">
            {{ choice.label }} {{ state[choice.count] ?? 0 }}
          </button>
        </div>
        <button v-for="item in filtered" :key="item.id" class="gitlab-update-row" :class="{ selected: selected?.id === item.id }" @click="select(item)">
          <span class="gitlab-row-title">{{ item.kind === 'branch' && item.repository_role ? (item.repository_role === 'platform' ? '平台仓 · ' : '任务仓 · ') : '' }}{{ kindLabel(item.kind) }} · {{ item.kind === 'task' ? item.pid : item.branch }}</span>
          <span class="hint">{{ short(item.base) }} → {{ short(item.head) }} · {{ item.files.length }} 个文件</span>
          <span class="gitlab-badges"><span v-for="category in item.categories" :key="category" class="badge">{{ categoryLabel(category) }}</span><span v-if="item.incomplete" class="badge">差异不完整</span></span>
        </button>
        <p v-if="!filtered.length" class="hint">此筛选下没有更新。</p>
      </section>
      <section v-if="selected" class="surface-card gitlab-review" aria-label="代码差异审查">
        <div class="gitlab-heading"><h3>{{ kindLabel(selected.kind) }} · {{ selected.kind === 'task' ? selected.pid : selected.branch }}</h3><div class="gitlab-actions"><a class="btn" :href="selected.compare_url" target="_blank" rel="noopener noreferrer">在 GitLab 查看完整差异</a><a v-if="selected.merge_url" class="btn primary" :href="selected.merge_url" target="_blank" rel="noopener noreferrer">去 GitLab 查看合并请求</a></div></div>
        <p v-if="selected.incomplete" class="inline-alert warning">差异可能不完整，请在 GitLab 核对。</p>
        <details>
          <summary>比对详情</summary>
          <div class="gitlab-shas"><span v-if="selected.target">目标分支 <code>{{ selected.target }}</code></span><span>基线 <code>{{ selected.base }}</code></span><span>候选 <code>{{ selected.head }}</code></span></div>
          <p v-if="selected.tasks.length" class="hint">涉及任务 {{ selected.tasks.join('、') }}</p>
          <ul v-if="selected.commits.length" class="gitlab-commits"><li v-for="commit in selected.commits" :key="commit.sha"><code>{{ short(commit.sha) }}</code> {{ commit.title }} <span class="hint">{{ commit.author }}</span></li></ul>
        </details>
        <div class="gitlab-file-layout">
          <div class="gitlab-files" aria-label="修改文件"><button v-for="(file, index) in selected.files" :key="index" class="btn" :aria-pressed="fileIndex === index" @click="loadDiff(index)"><span>{{ fileKind(file.kind) }}</span><span>{{ file.path }}</span><small v-if="file.kind === 'renamed'">原路径：{{ file.old_path }}</small></button></div>
          <div class="gitlab-diff"><p v-if="diffLoading" role="status">正在读取差异…</p><p v-else-if="diffError" class="inline-alert danger" role="alert">{{ diffError }}<button class="btn" @click="loadDiff(fileIndex)">重试</button></p><template v-else-if="fileDiff"><p v-if="fileDiff.truncated" class="inline-alert warning">差异已截断，请在 GitLab 查看完整内容。</p><pre v-if="fileDiff.diff" tabindex="0" aria-label="文件差异"><code><span v-for="(line, index) in diffLines" :key="index" :class="line.startsWith('+') ? 'diff-add' : line.startsWith('-') ? 'diff-delete' : ''">{{ line }}{{ '\n' }}</span></code></pre><p v-else class="hint">无文本差异。</p></template><p v-else class="hint">选择文件查看差异。</p></div>
        </div>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, onBeforeUnmount, reactive, ref } from 'vue';
import {useRefreshLoop} from '../composables/useRefreshLoop.js';
import { api } from '../api';
import { useUnsavedChanges } from '../composables/useUnsavedChanges';
import { displayDateTime } from '../timebase.js';

const props = defineProps({ canConfigure: { type: Boolean, default: true } });
const emit = defineEmits(['state', 'release']);
const taskChanges = ref(null), taskError = ref('');
const pendingTasks = computed(() => taskChanges.value?.items || []);
const settings = ref(null), state = ref(null), tasks = ref([]), loading = ref(false), saving = ref(false), checking = ref(false);
const migration = ref(null), migrating = ref(false);
const error = ref(''), settingsError = ref(''), message = ref(''), selected = ref(null), fileDiff = ref(null), fileIndex = ref(-1), diffLoading = ref(false), diffError = ref('');
const form = reactive({ tasks: [] }), taskRoots = ref(''), sharedPaths = ref(''), filter = ref('all');
const {saved:settingsSaved}=useUnsavedChanges(()=>({form,roots:taskRoots.value,paths:sharedPaths.value}),()=>Boolean(settings.value));
let sequence = 0, stateSequence = 0, alive = true,refreshInFlight=0,visibleRefreshes=0;
const filters = [
  { id: 'all', label: '全部', count: 'count' },
  { id: 'branch', label: '待合并', count: 'pending_merge' },
  { id: 'release', label: '版本差异', count: 'pending_release' },
];
const filtered = computed(() => (state.value?.items || []).filter(item => filter.value === 'all' || (filter.value === 'branch' ? item.kind === 'branch' : item.kind !== 'branch')));
const diffLines = computed(() => (fileDiff.value?.diff || '').split('\n'));
const short = value => value?.slice(0, 8) || '—';
function timeLabel(value) {
  if (!value) return '尚未检查';
  const instant = new Date(Number(value) * 1000);
  return displayDateTime(Number.isFinite(instant.getTime()) ? instant.toISOString() : value, '尚未检查');
}
const changeLabels = { new: '待发布', update: '待更新', delete: '待删除', recover: '待恢复' };
const kindLabel = kind => ({ branch: '待合并', platform: '平台待部署', task: '任务待发布' }[kind] || kind);
const categoryLabel = value => ({ platform: '平台代码', task: '任务代码', shared: '公共变更' }[value] || value);
const fileKind = value => ({ added: '新增', modified: '修改', deleted: '删除', renamed: '移动' }[value] || value);
function applySettings(value) {
  settings.value = value;
  Object.assign(form, JSON.parse(JSON.stringify(value)), { token: '', platform_token: '', clear_token: false, clear_platform_token: false });
  taskRoots.value = value.task_roots.join('\n'); sharedPaths.value = value.shared_paths.join('\n');
  settingsSaved();
}
function applyState(value) {
  state.value = value; emit('state', value);
  if (selected.value && !value.items.some(item => item.id === selected.value.id)) {
    sequence += 1; selected.value = null; fileDiff.value = null; fileIndex.value = -1;
  }
  if (selected.value) {
    const latest = value.items.find(item => item.id === selected.value.id);
    if (latest && latest.files[fileIndex.value]?.path !== selected.value.files[fileIndex.value]?.path) select(latest);
    else if (latest) selected.value = latest;
  }
  if (!selected.value && value.items.length) select(value.items[0]);
}
async function refresh(silent=false) {
  if(silent===true && refreshInFlight)return;
  const current = ++stateSequence;
  refreshInFlight++;
  if(silent!==true){visibleRefreshes++;loading.value = true;}
  try {
    const [platform,tasks]=await Promise.allSettled([
      props.canConfigure ? api.gitlabState() : Promise.resolve(null),
      api.gitlabTasks(),
    ]);
    if(alive && current===stateSequence){
      if(tasks.status==='fulfilled'){taskChanges.value=tasks.value;taskError.value='';}
      else{taskChanges.value=null;taskError.value=tasks.reason.message;}
      if(platform.status==='rejected')throw platform.reason;
      if (platform.value) applyState(platform.value);
      error.value='';
    }
  }
  catch (exc) { if (alive && current === stateSequence) error.value = exc.message; return false; }
  finally { refreshInFlight--;if(silent!==true)visibleRefreshes--;if(alive)loading.value=visibleRefreshes>0; }
}
async function save() {
  stateSequence += 1;
  saving.value = true; error.value = ''; message.value = '';
  try {
    const value = await api.saveGitlabConfiguration({ ...form, task_roots: taskRoots.value.split('\n').map(v => v.trim()).filter(Boolean), shared_paths: sharedPaths.value.split('\n').map(v => v.trim()).filter(Boolean) });
    if (!alive) return;
    applySettings(value); message.value = '设置已保存。'; await refresh();
  } catch (exc) { if (alive) error.value = exc.message; }
  finally { if (alive) saving.value = false; }
}
async function migrate(item) {
  if (migrating.value) return;
  migrating.value = true;
  error.value = '';
  try {
    const confirmation = migration.value?.id === item.id ? migration.value.confirmation : undefined;
    const result = await api.migrateTaskSource(item.id, confirmation);
    if (!alive) return;
    migration.value = result.migrated ? null : { ...result, id: item.id };
    if (result.migrated) {
      message.value = '已迁移任务来源。';
      await refresh();
    }
  } catch (exc) {
    migration.value = null;
    if (alive) error.value = exc.message;
  } finally {
    if (alive) migrating.value = false;
  }
}
async function scan() {
  const current = ++stateSequence;
  checking.value = true; error.value = '';
  try {
    const value = await api.scanGitlab();
    if (!alive || current !== stateSequence) return;
    if (Array.isArray(value.items)) applyState(value);
    if (!value.scanning) await refresh();
  }
  catch (exc) { if (alive) error.value = exc.message; }
  finally { if (alive) checking.value = false; }
}
async function acknowledge() {
  try { await api.acknowledgeGitlab(state.value.fingerprint); if (alive) await refresh(); }
  catch (exc) { if (alive) error.value = exc.message; }
}
function select(item) { selected.value = item; fileDiff.value = null; fileIndex.value = -1; sequence += 1; if (item.files.length) loadDiff(0); }
async function loadDiff(index) {
  if (!selected.value) return;
  const current = ++sequence, id = selected.value.id;
  fileIndex.value = index; fileDiff.value = null; diffLoading.value = true; diffError.value = '';
  try { const value = await api.gitlabDiff(id, index); if (alive && current === sequence && selected.value?.id === id) fileDiff.value = value; }
  catch (exc) { if (alive && current === sequence) diffError.value = exc.message; }
  finally { if (alive && current === sequence) diffLoading.value = false; }
}
function refreshAfterRelease() { refresh(); }
onMounted(async () => {
  window.addEventListener('wfs:task-releases-refresh', refreshAfterRelease);
  if (!props.canConfigure) return;
  try {
    const [configuration, packages] = await Promise.all([api.gitlabConfiguration(), api.packages()]);
    if (!alive) return;
    applySettings(configuration); tasks.value = packages.tasks.filter(task => !task.deleted_at);
  } catch (exc) { if (alive) settingsError.value = exc.message; }
});
useRefreshLoop({ load: () => {
  if (!saving.value && !checking.value && !loading.value) return refresh(Boolean(state.value || taskChanges.value));
} });
onBeforeUnmount(() => {
  alive = false;
  sequence += 1;
  stateSequence += 1;
  window.removeEventListener('wfs:task-releases-refresh', refreshAfterRelease);
});
</script>

<style scoped>
.gitlab-workspace{display:grid;gap:16px;min-width:0}.gitlab-intro,.gitlab-settings,.gitlab-update-list,.gitlab-review{padding:20px;min-width:0}.gitlab-heading,.gitlab-binding-head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px}.gitlab-heading h3{margin:0 0 8px}.gitlab-actions,.gitlab-status,.gitlab-badges,.gitlab-filters{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.gitlab-status{margin-top:14px}.gitlab-warnings{padding-left:22px;color:var(--muted);line-height:1.7}.gitlab-settings summary{cursor:pointer;font-weight:600}.gitlab-settings form{margin-top:18px}.gitlab-settings fieldset{border:0;padding:0;margin:0;min-width:0}.gitlab-form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.gitlab-settings label{display:grid;gap:7px;min-width:0;font-size:13px}.gitlab-settings .input,.gitlab-settings .select{width:100%;min-width:0}.gitlab-options{margin:18px 0}.gitlab-options label{display:flex;align-items:center}.gitlab-baseline{display:grid;gap:8px;margin:20px 0}.gitlab-baseline .input{flex:1;min-width:160px}.gitlab-binding{display:grid;grid-template-columns:minmax(140px,1fr) minmax(160px,1fr) minmax(180px,1.4fr) auto;gap:10px;align-items:end;margin:12px 0}.gitlab-review-layout{display:grid;grid-template-columns:minmax(240px,300px) minmax(0,1fr);gap:16px;align-items:start}.gitlab-update-list{display:grid;gap:10px}.gitlab-update-row{display:grid;gap:8px;text-align:left;background:transparent;color:inherit;border:1px solid var(--line);border-radius:12px;padding:14px;cursor:pointer;overflow-wrap:anywhere}.gitlab-update-row.selected{border-color:var(--brand);background:var(--accent-soft)}.gitlab-row-title{font-weight:600}.gitlab-shas{display:grid;gap:6px;margin:16px 0;font-size:12px;overflow-wrap:anywhere}.gitlab-commits{padding-left:18px;line-height:1.8;overflow-wrap:anywhere}.gitlab-file-layout{display:grid;grid-template-columns:minmax(160px,220px) minmax(0,1fr);gap:14px;margin-top:18px}.gitlab-files{display:grid;align-content:start;gap:7px;max-height:600px;overflow:auto}.gitlab-files .btn{display:grid;gap:5px;text-align:left;white-space:normal;overflow-wrap:anywhere}.gitlab-files .btn[aria-pressed=true]{border-color:var(--brand)}.gitlab-diff{min-width:0}.gitlab-diff pre{margin:0;max-height:650px;overflow:auto;padding:14px;border:1px solid var(--line);border-radius:10px;background:var(--gitlab-diff-bg);font-size:12px;line-height:1.7;tab-size:4}.diff-add{color:var(--gitlab-diff-add)}.diff-delete{color:var(--gitlab-diff-delete)}.gitlab-review details{margin:12px 0}
.gitlab-workspace .badge{display:inline-flex;align-items:center;padding:3px 8px;border-radius:999px;border:1px solid var(--line);background:var(--chip-bg);color:var(--muted-strong);font-size:12px}.gitlab-files .btn{justify-content:stretch}
.gitlab-warnings { padding-left: 0; }
.gitlab-warnings summary, .gitlab-review summary { cursor: pointer; }
.gitlab-task-list { min-width: 0; padding: 16px 20px; }
.gitlab-task-list h3 { display: flex; align-items: center; gap: 8px; margin: 0; }
.gitlab-task-list > ul { margin: 10px 0 0; padding: 0; list-style: none; }
.gitlab-task-row {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 8px 16px;
  padding-block: 10px;
  border-top: 1px solid var(--line);
  overflow-wrap: anywhere;
}
.gitlab-task-row h4 { margin: 0; }
.gitlab-task-row p { margin: 3px 0 0; }
@media(max-width:1200px){.gitlab-review-layout{grid-template-columns:1fr}.gitlab-update-list{grid-template-columns:repeat(auto-fit,minmax(220px,1fr))}.gitlab-filters{grid-column:1/-1}.gitlab-binding{grid-template-columns:1fr 1fr}}
@media(max-width:650px){.gitlab-form-grid,.gitlab-binding,.gitlab-file-layout{grid-template-columns:1fr}.gitlab-heading{flex-direction:column}.gitlab-intro,.gitlab-settings,.gitlab-review,.gitlab-update-list,.gitlab-task-list{padding:15px}.gitlab-files{max-height:220px}.gitlab-shas code{word-break:break-all}.gitlab-actions .btn{white-space:normal}.gitlab-binding-head{flex-wrap:wrap}}
</style>
