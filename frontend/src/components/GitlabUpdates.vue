<template>
  <div class="gitlab-workspace">
    <section class="surface-card gitlab-intro">
      <div class="gitlab-heading">
        <div class="project">
          <div class="project-name">
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
              <circle cx="6" cy="5" r="2.5"/><circle cx="6" cy="19" r="2.5"/><circle cx="18" cy="5" r="2.5"/>
              <path d="M6 7.5v9M18 7.5c0 8-12 1-12 9" />
            </svg>
            <h3>GitLab</h3>
            <span v-if="settings?.project">{{ settings.project }}</span>
            <code v-if="settings?.target && settings.project">{{ settings.target }}</code>
          </div>
          <div class="gitlab-status">
            <span v-if="!state && !taskChanges">{{ loading ? '正在读取更新…' : '等待检查' }}</span>
            <span v-else-if="!connected" class="badge">未连接</span>
            <span v-else-if="checkedAt">最近检查 {{ timeLabel(checkedAt) }}</span>
            <span v-if="state?.enabled && !state.count && !state.error && !state.scanning && !checking">
              {{ state.checked_at ? '暂无版本差异' : '等待首次检查' }}
            </span>
          </div>
        </div>
        <div class="gitlab-actions">
          <button v-if="state?.unread" class="btn" :disabled="marking" @click="acknowledge">标记本批已读</button>
          <button class="btn" :disabled="loading" @click="refresh()">刷新列表</button>
          <button v-if="canConfigure" class="btn primary" :disabled="!settings?.enabled || state?.scanning || checking || saving" @click="scan">
            {{ state?.scanning || checking ? '正在检查…' : '立即检查' }}
          </button>
        </div>
      </div>
      <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
      <p v-if="settingsError" class="inline-alert danger" role="alert">{{ settingsError }}</p>
      <p v-if="state?.error" class="inline-alert danger" role="alert">{{ state.error }}<span v-if="state.count">（保留上次结果）</span></p>
      <details v-if="state?.warnings?.length" class="gitlab-warnings">
        <summary>检查提示（{{ state.warnings.length }}）</summary>
        <ul><li v-for="warning in state.warnings" :key="warning">{{ warning }}</li></ul>
      </details>
    </section>
    <section v-if="directory" class="surface-card directory-result" aria-label="接入任务定位">
      <div>
        <strong>接入任务</strong>
        <code>{{ directory }}</code>
        <p v-if="!taskChanges && !taskError">正在读取待审查目录…</p>
        <p v-else-if="taskError || taskChanges?.error || state?.error">当前检查失败，请核对 GitLab 设置后重试。</p>
        <p v-else-if="!connected">请先在下方配置 GitLab 并启用检查。模板下载不会提交代码。</p>
        <p v-else-if="!taskChanges?.complete || checking || state?.scanning">等待本次目录检查完成后再审查。</p>
        <p v-else-if="!byDirectory.length">未找到此目录的待审查变更。请确认 main.py 已合并到目标分支，核对目录层级后点击“立即检查”。已发布且未修改的任务可在任务列表查看。</p>
        <p v-else-if="byDirectory.some(item => item.kind !== 'new')">此目录已有任务历史。请核对下方变更类型和任务编号，避免覆盖已有任务。</p>
        <p v-else>已找到此目录。请核对下方任务，选择“审查并发布”查看差异与试运行条件。</p>
      </div>
      <div class="gitlab-actions">
        <button type="button" class="btn" @click="emit('starter')">返回接入向导</button>
        <button type="button" class="btn" @click="clearDirectory">取消目录定位</button>
      </div>
    </section>
    <section class="surface-card connect-help" v-if="settings && !settings.enabled && !connected && !error && !state?.error">
        <div>
          <strong>{{ settings.project ? '自动检查已关闭' : '配置任务代码仓库' }}</strong>
          <p>填写项目地址、目标分支和任务目录，启用自动检查后即可在这里审查任务变更和代码差异。</p>
        </div>
        <button type="button" class="btn" @click="showSettings">配置 GitLab</button>
    </section>

    <section v-if="taskChanges?.enabled || pendingTasks.length || taskError || taskChanges?.error"
      class="surface-card gitlab-task-list" aria-label="待审查任务">
      <div class="gitlab-heading">
        <h3>待审查任务 <span class="badge">{{ byDirectory.length }}</span></h3>
        <button type="button" v-if="state?.count && pendingTasks.length" class="btn subtle jump" @click="jumpToReview"><ActionIcon name="code" />查看代码差异 · {{ state.count }}</button>
      </div>
      <p v-if="taskError || taskChanges?.error" class="inline-alert warning" role="alert">
        {{ taskError || taskChanges.error }}
        <span v-if="taskError && pendingTasks.length">保留上次结果，请刷新后再操作。</span>
      </p>
      <p v-else-if="!taskChanges?.complete" class="hint">任务检查尚未完成</p>
      <p v-else-if="!pendingTasks.length && !directory" class="hint">暂无待审查任务</p>
      <template v-if="byDirectory.length">
        <div class="task-controls">
          <input class="input" type="search" v-model="taskSearch" aria-label="搜索待审查任务" placeholder="任务名、编号或目录" />
          <div class="task-kinds" role="group" aria-label="变更类型">
            <button type="button" v-for="choice in kinds" :key="choice.kind"
              :aria-pressed="taskKind === choice.kind" @click="taskKind = choice.kind">
              {{ choice.label }} <span>{{ choice.count }}</span>
            </button>
          </div>
        </div>
        <div v-if="hasFilters || matching.length > pageSize" class="task-summary">
          <span>{{ hasFilters ? '匹配 ' + matching.length + ' 项' : '每页 ' + pageSize + ' 项' }}
            <button class="btn subtle jump" v-if="hasFilters" @click="clearTaskFilters"><ActionIcon name="close" />清空筛选</button>
          </span>
          <ReviewPager v-model="page" :total="matching.length" :size="pageSize" label="待审查任务分页" />
        </div>
        <p v-if="!matching.length" class="empty-state">没有符合条件的任务，请调整关键词或变更类型。</p>
        <ul v-else ref="taskList">
          <li v-for="item in visibleTasks" :key="item.id" class="gitlab-task-row">
            <div class="task-identity-block">
              <h4>{{ item.recovery?.task_name || item.task_name || item.pid }}</h4>
              <p class="task-path" :title="item.path">{{ item.path || [item.group_name, item.folder_name].filter(Boolean).join(' / ') }}</p>
              <p class="task-id">{{ item.recovery?.pid || item.pid }}</p>
              <p v-if="item.error" class="danger-text">{{ item.error }}</p>
              <p v-else-if="item.blocked" class="warning-text">检查尚未完成，暂不能操作</p>
              <p v-else-if="item.recovery_required" class="warning-text">本地版本不可用，需重新发布</p>
              <p v-else-if="item.configuration_required" class="warning-text">需选择 Python 入口</p>
            </div>
            <div class="task-meta">
              <span v-if="item.sha" :title="item.sha" class="mono">{{ item.sha.slice(0, 8) }}</span>
              <span v-if="item.file_count != null && item.kind !== 'delete'">{{ item.file_count }} 个文件</span>
            </div>
            <span class="tag" :class="changeTone[item.kind]">{{ changeLabels[item.kind] || '待审查' }}</span>
            <span v-if="item.kind === 'recover' && !canConfigure" class="hint">仅管理员可恢复</span>
            <button v-else class="btn review-task" type="button" :disabled="item.blocked || !!taskError" @click="emit('release', item.pid)">
              {{ item.kind === 'recover' ? '恢复原任务' : item.kind === 'delete' ? '查看删除变更' : '审查并发布' }}
            </button>
          </li>
        </ul>
      </template>
    </section>
    <GitlabCodeReview v-if="state?.count" ref="review" :state="state" />

    <details v-if="canConfigure && settings" class="gitlab-settings" ref="settingsPanel"
      @toggle="settingsOpen = $event.target.open" @keydown.esc="closeSettings">
      <summary>
        <svg class="settings-icon" viewBox="0 0 20 20" aria-hidden="true">
          <path d="M2 6h4m4 0h8M2 14h8m4 0h4" /><circle cx="8" cy="6" r="2" /><circle cx="12" cy="14" r="2" />
        </svg>
        <strong>GitLab 设置</strong>
        <span v-if="settingsDirty" class="settings-hint dirty">有未保存的修改</span>
        <span v-else-if="message && !settingsOpen" class="settings-hint" role="status">{{ message }}</span>
        <span v-else class="settings-hint">连接、目录与部署基线</span>
        <span class="settings-toggle">{{ settingsOpen ? '收起' : '展开' }}<ActionIcon :name="settingsOpen ? 'down' : 'up'" /></span>
      </summary>
      <form aria-label="GitLab 设置" @submit.prevent="save">
        <div class="settings-fields">
          <fieldset :disabled="saving">
            <div class="gitlab-form-grid">
              <label>GitLab 地址<input v-model.trim="form.url" class="input" type="url" required placeholder="https://gitlab.example.com" maxlength="1000"></label>
              <label>项目 ID 或路径<input v-model.trim="form.project" class="input" required placeholder="group/project" maxlength="300"></label>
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
            <div class="gitlab-baseline">
              <label for="gitlab-platform-commit">平台已部署提交</label>
              <div class="gitlab-actions"><input id="gitlab-platform-commit" v-model.trim="form.platform_commit" class="input" maxlength="64" placeholder="完整 SHA，可留空"><button v-if="settings.running_commit" class="btn" type="button" @click="form.platform_commit = settings.running_commit">使用当前程序提交</button></div>
              <small class="hint">留空仅跳过平台版本对比。</small>
            </div>
            <GitlabBindings v-if="settingsOpen" ref="bindings" v-model="form.tasks" :tasks="tasks" />
            <p class="hint">推送通知地址为 <code>/api/integrations/gitlab/webhook</code>。在服务配置和 GitLab 中设置同一个独立令牌。</p>
          </fieldset>
        </div>
        <div class="settings-save">
          <p v-if="saveError" class="inline-alert danger" role="alert">{{ saveError }}</p>
          <span v-else-if="!settingsDirty && message" role="status">{{ message }}</span>
          <button class="btn primary" type="submit" :disabled="saving">{{ saving ? '保存中…' : '保存 GitLab 设置' }}</button>
        </div>
      </form>
    </details>
  </div>
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
import { computed, nextTick, onMounted, onBeforeUnmount, reactive, ref, shallowRef, watch } from 'vue';
import { useRefreshLoop } from '../composables/useRefreshLoop.js';
import { api } from '../api';
import { useUnsavedChanges } from '../composables/useUnsavedChanges';
import { displayDateTime } from '../timebase.js';
import GitlabCodeReview from './GitlabCodeReview.vue';
import GitlabBindings from './GitlabBindings.vue';
import ReviewPager from './ReviewPager.vue';

const props = defineProps({ canConfigure: { type: Boolean, default: true } });
const emit = defineEmits(['state', 'release', 'starter']);
const taskChanges = shallowRef(null), state = shallowRef(null), tasks = shallowRef([]);
const connected = computed(() => state.value?.enabled ?? taskChanges.value?.enabled);
const checkedAt = computed(() => state.value?.checked_at || taskChanges.value?.checked_at);
const settings = ref(null), loading = ref(false), saving = ref(false), checking = ref(false), marking = ref(false);
const error = ref(''), taskError = ref(''), settingsError = ref(''), saveError = ref(''), message = ref('');
const settingsPanel = ref(null), settingsOpen = ref(false), bindings = ref(null), review = ref(null);
const form = reactive({ tasks: [] }), taskRoots = ref(''), sharedPaths = ref('');
const { saved: settingsSaved, dirty: settingsDirty } = useUnsavedChanges(
  () => ({ form, roots: taskRoots.value, paths: sharedPaths.value }), () => Boolean(settings.value));
let stateSequence = 0, alive = true, refreshInFlight = 0, visibleRefreshes = 0;

const pendingTasks = computed(() => taskChanges.value?.items || []);
// Review links only restrict the list. They never stage or publish a version.
const directory = ref('');
function readDirectory() {
  if (!props.canConfigure || location.hash.split('?')[0] !== '#gitlab') return;
  const path = new URLSearchParams(location.hash.slice(location.hash.indexOf('?') + 1)).get('directory') || '';
  const next = path.length <= 500 && !/[\x00-\x1f]/.test(path) ? path : '';
  if (directory.value !== next) clearTaskFilters();
  directory.value = next;
}
function clearDirectory() {
  const url = new URL(location.href);
  const params = new URLSearchParams(url.hash.split('?')[1]);
  params.delete('directory');
  url.hash = params.size ? 'gitlab?' + params : 'gitlab';
  history.replaceState(history.state, '', url);
  readDirectory();
}
const byDirectory = computed(() => directory.value
  ? pendingTasks.value.filter(item => item.path === directory.value) : pendingTasks.value);
const changeLabels = { new: '待发布', update: '待更新', delete: '待删除', recover: '待恢复' };
const changeTone = { new: 'success', update: 'info', delete: 'danger', recover: 'warning' };
const taskSearch = ref(''), taskKind = ref('all'), taskList = ref(null);
const page = ref(1), pageSize = 10;
const hasFilters = computed(() => Boolean(taskSearch.value || taskKind.value !== 'all'));
const searchResults = computed(() => {
  const term = taskSearch.value.trim().toLowerCase();
  if (!term) return byDirectory.value;
  return byDirectory.value.filter(item => [
    item.task_name, item.pid, item.path, item.group_name, item.folder_name, item.recovery?.task_name, item.recovery?.pid,
  ].some(value => value?.toLowerCase().includes(term)));
});
const matchesKind = (item, kind) => kind === 'all' || (kind === 'blocked' ? item.blocked : item.kind === kind);
const kinds = computed(() => Object.entries({ all: '全部', ...changeLabels, blocked: '受阻' })
  .map(([kind, label]) => ({ kind, label, count: searchResults.value.filter(item => matchesKind(item, kind)).length })));
const matching = computed(() => searchResults.value.filter(item => matchesKind(item, taskKind.value)));
const visibleTasks = computed(() => matching.value.slice((page.value - 1) * pageSize, page.value * pageSize));
function clearTaskFilters() {
  taskSearch.value = '';
  taskKind.value = 'all';
}
watch([taskSearch, taskKind], () => { page.value = 1; });
watch(matching, items => {
  page.value = Math.min(page.value, Math.max(1, Math.ceil(items.length / pageSize)));
});
watch([page, taskSearch, taskKind], () => taskList.value?.scrollTo(0, 0), { flush: 'post' });
function jumpToReview() {
  review.value?.$el.scrollIntoView({ block: 'start' });
}
async function showSettings() {
  settingsPanel.value.open = true;
  await nextTick();
  settingsPanel.value.querySelector('.settings-fields').scrollTop = 0;
  settingsPanel.value.querySelector('input')?.focus({ preventScroll: true });
}
function closeSettings(event) {
  if (!settingsPanel.value?.open || event.isComposing) return;
  event.preventDefault();
  event.stopPropagation();
  settingsPanel.value.open = false;
  settingsPanel.value.querySelector('summary').focus({ preventScroll: true });
}
watch(settingsOpen, (open, _, onCleanup) => {
  if (!open) return;
  function dismissOutside(event) {
    const panel = settingsPanel.value;
    if (panel && !panel.contains(event.target)) panel.open = false;
  }
  document.addEventListener('pointerdown', dismissOutside);
  document.addEventListener('focusin', dismissOutside);
  onCleanup(() => {
    document.removeEventListener('pointerdown', dismissOutside);
    document.removeEventListener('focusin', dismissOutside);
  });
});
function timeLabel(value) {
  if (!value) return '尚未检查';
  const instant = new Date(Number(value) * 1000);
  return displayDateTime(Number.isFinite(instant.getTime()) ? instant.toISOString() : value, '尚未检查');
}

function applySettings(value) {
  settings.value = value;
  Object.assign(form, JSON.parse(JSON.stringify(value)), { token: '', clear_token: false });
  taskRoots.value = value.task_roots.join('\n'); sharedPaths.value = value.shared_paths.join('\n');
  settingsSaved();
}

function applyState(value) {
  state.value = value;
  emit('state', value);
}
async function refresh(silent = false) {
  if (silent && refreshInFlight) return;
  const current = ++stateSequence;
  refreshInFlight++;
  if (!silent) { visibleRefreshes++; loading.value = true; }
  try {
    const [platform, changes] = await Promise.allSettled([
      props.canConfigure ? api.gitlabState() : Promise.resolve(null),
      api.gitlabTasks(),
    ]);
    if (!alive || current !== stateSequence) return;
    if (changes.status === 'fulfilled') {
      taskChanges.value = changes.value;
      taskError.value = '';
    } else {
      taskError.value = changes.reason.message;
      if (['HTTP_401', 'HTTP_403', 50008].includes(changes.reason.code)) taskChanges.value = null;
    }
    if (platform.status === 'rejected') {
      if (['HTTP_401', 'HTTP_403', 50008].includes(platform.reason.code)) state.value = null;
      throw platform.reason;
    }
    if (platform.value) applyState(platform.value);
    error.value = '';
  } catch (exc) {
    if (alive && current === stateSequence) error.value = exc.message;
    return false;
  } finally {
    refreshInFlight--;
    if (!silent) visibleRefreshes--;
    if (alive) loading.value = visibleRefreshes > 0;
  }
}
const lines = text => text.split('\n').map(v => v.trim()).filter(Boolean);
async function save() {
  if (saving.value || !bindings.value?.validate()) return;
  stateSequence++;
  saving.value = true;
  saveError.value = message.value = '';
  try {
    const value = await api.saveGitlabConfiguration({
      ...form, task_roots: lines(taskRoots.value), shared_paths: lines(sharedPaths.value),
    });
    if (!alive) return;
    applySettings(value);
    message.value = '设置已保存。';
    // A different project must not inherit the previous project's comparison or actions.
    state.value = taskChanges.value = null;
    clearTaskFilters();
    await refresh();
  } catch (exc) {
    if (alive) saveError.value = exc.message;
  } finally {
    if (alive) saving.value = false;
  }
}
async function scan() {
  const current = ++stateSequence;
  checking.value = true;
  error.value = message.value = '';
  try {
    const value = await api.scanGitlab();
    if (!alive || current !== stateSequence) return;
    if (Array.isArray(value.items)) applyState(value);
    if (!value.scanning) await refresh();
  } catch (exc) {
    if (alive && current === stateSequence) error.value = exc.message;
  } finally {
    if (alive) checking.value = false;
  }
}
async function acknowledge() {
  if (marking.value) return;
  marking.value = true;
  try {
    await api.acknowledgeGitlab(state.value.fingerprint);
    if (alive) await refresh();
  } catch (exc) {
    if (alive) error.value = exc.message;
  } finally {
    if (alive) marking.value = false;
  }
}
function refreshAfterRelease() { refresh(); }
onMounted(async () => {
  readDirectory();
  window.addEventListener('hashchange', readDirectory);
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
  stateSequence += 1;
  window.removeEventListener('hashchange', readDirectory);
  window.removeEventListener('wfs:task-releases-refresh', refreshAfterRelease);
});
</script>

<style scoped>
.gitlab-workspace {
  display: flex; flex-direction: column; gap: var(--page-gap);
  min-width: 0; min-height: 100%; overflow-wrap: anywhere;
}
.directory-result { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; border-left: 3px solid var(--brand); }
.directory-result > div:first-child { min-width: 0; flex: 1 1 340px; }
.directory-result code { display: inline-block; color: var(--brand-strong); margin-left: 8px; max-width: 100%; }
.directory-result p { font-size: 13px; margin: 6px 0 0; color: var(--muted-strong); }
.gitlab-workspace > * { min-width: 0; }
.gitlab-heading, .project-name, .gitlab-actions, .gitlab-status, .task-controls, .task-summary, .task-kinds, .connect-help {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px 12px;
}
.gitlab-heading, .task-summary, .connect-help { justify-content: space-between; gap: 12px; }
.gitlab-heading h3 { margin: 0; font-size: 16px; color: var(--ink-strong); }
.gitlab-workspace .btn:not(.subtle) { font-size: 13px; min-height: 36px; padding: 6px 12px; }
.project { min-width: 0; }
.project-name svg { color: var(--brand); }
.project-name span { color: var(--muted-strong); }
.project-name code { background: var(--panel-soft); padding: 2px 7px; border-radius: 5px; font-size: 12px; }
.gitlab-status { margin-top: 6px; min-height: 24px; font-size: 12px; color: var(--muted); }
.badge { display: inline-flex; font-weight: 500; font-size: 12px; padding: 2px 8px; background: var(--panel-soft); border: 1px solid var(--line); color: var(--muted-strong); border-radius: 8px; vertical-align: middle; }
.connect-help p, .gitlab-settings .hint { color: var(--muted); font-size: 13px; margin: 5px 0 0; }
.gitlab-workspace summary { cursor: pointer; }
.gitlab-warnings { margin-top: 12px; color: var(--warning-ink); font-size: 13px; }
.gitlab-warnings ul { padding-left: 20px; max-height: 200px; overflow: auto; }
/* Only the trigger occupies space. The form opens above it without moving the review. */
.gitlab-settings {
  --settings-edge: max(var(--page-padding), env(safe-area-inset-bottom));
  --settings-bar: 46px;
  position: sticky; bottom: var(--settings-edge); z-index: 30; margin-top: auto;
  margin-bottom: calc(var(--settings-edge) - var(--page-padding));
  border-radius: var(--panel-radius); box-shadow: var(--panel-shadow);
}
.gitlab-settings summary {
  position: relative; z-index: 1;
  display: flex; align-items: center; gap: 10px; height: var(--settings-bar);
  padding-inline: var(--panel-padding); list-style: none; user-select: none;
  border: 1px solid var(--line-strong); border-radius: var(--panel-radius); background: var(--panel);
}
.gitlab-settings summary::after {
  content: ''; position: absolute; inset-inline: -1px; top: calc(100% + 1px);
  height: var(--settings-edge); background: var(--bg);
}
.gitlab-settings summary::-webkit-details-marker { display: none; }
.gitlab-settings summary:hover, .gitlab-settings[open] summary { background: var(--panel-soft); }
.gitlab-settings summary:focus-visible { outline: 2px solid var(--brand); outline-offset: -3px; }
.gitlab-settings strong { font-weight: 600; color: var(--ink-strong); white-space: nowrap; }
.settings-icon { width: 18px; height: 18px; flex: none; fill: none; stroke: var(--brand); stroke-linecap: round; stroke-width: 1.6; }
.settings-hint { font-size: 12px; color: var(--muted); }
.settings-hint.dirty { color: var(--warning-ink); }
.settings-toggle { display: flex; align-items: center; gap: 5px; margin-left: auto; font-size: 13px; color: var(--brand-strong); }
.gitlab-settings[open] summary { border-radius: 0 0 var(--panel-radius) var(--panel-radius); }
.gitlab-settings form {
  position: absolute; inset-inline: 0; bottom: 100%;
  display: grid; grid-template-rows: minmax(0, 1fr) auto;
  max-height: min(76dvh, calc(100dvh - var(--topbar-height) - var(--settings-bar) - var(--settings-edge) - var(--page-padding)));
  background: var(--panel); border: 1px solid var(--line-strong); border-bottom: 0;
  border-radius: var(--panel-radius) var(--panel-radius) 0 0;
  box-shadow: var(--shadow), 0 0 0 100vmax color-mix(in srgb, var(--modal-backdrop) 40%, transparent);
  overflow: hidden;
}
.settings-fields {
  min-height: 0; overflow: auto; overscroll-behavior: contain; padding: var(--panel-padding);
  scroll-padding-block: var(--panel-padding); scrollbar-color: var(--line-strong) transparent;
}
.settings-save {
  display: flex; align-items: center; gap: 10px; padding: 9px var(--panel-padding);
  border-top: 1px solid var(--line); font-size: 13px;
}
.settings-save .btn { margin-left: auto; flex: none; }
.settings-save .inline-alert { padding: 6px 10px; margin: 0; max-height: 16dvh; overflow: auto; }
.gitlab-settings [role='status'] { color: var(--success); }
@media (prefers-reduced-motion: no-preference) {
  .gitlab-settings[open] form { animation: settings-up 180ms var(--ease-out); }
  @keyframes settings-up { from { opacity: .25; transform: translateY(12px); } }
}
@media (max-width: 420px) {
  .gitlab-settings summary { gap: 6px; }
  .settings-hint { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
  .settings-toggle { flex: none; }
}
.gitlab-settings fieldset { border: 0; padding: 0; margin: 0; min-width: 0; }
.gitlab-form-grid { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 16px; }
.gitlab-settings label { display: grid; gap: 7px; min-width: 0; font-size: 13px; }
.gitlab-settings .input { width: 100%; min-width: 0; }
.gitlab-options { margin: 18px 0; }
.gitlab-options label { display: flex; align-items: center; }
.gitlab-baseline { display: grid; gap: 8px; margin: 20px 0; }
.gitlab-baseline .input { flex: 1; min-width: 160px; }
.gitlab-task-list { container-type: inline-size; }
.task-controls { margin: 16px 0 8px; }
.task-controls .input { max-width: 270px; min-width: 0; font-size: 13px; }
.task-kinds { gap: 4px; }
.task-kinds button {
  background: transparent; border: 1px solid transparent; border-radius: 7px; color: var(--muted-strong);
  font-size: 13px; min-height: 34px; padding: 5px 9px; white-space: nowrap;
}
.task-kinds button:hover { background: var(--row-hover); }
.task-kinds button[aria-pressed=true] { color: var(--brand-strong); background: var(--brand-soft); }
.task-kinds span { margin-left: 3px; font-variant-numeric: tabular-nums; }
.task-summary { font-size: 12px; color: var(--muted); margin-bottom: 10px; }
.task-summary .jump { margin-left: 6px; }
.gitlab-task-list ul {
  list-style: none; padding: 0; margin: 0; max-height: min(55dvh, 624px); overflow-y: auto;
  border-top: 1px solid var(--line); scrollbar-color: var(--line-strong) transparent;
}
.gitlab-task-row {
  display: grid; grid-template-columns: minmax(0,1fr) 108px 72px 112px; align-items: center; gap: 10px 20px;
  padding: 12px 6px; border-bottom: 1px solid var(--line); font-size: 13px;
}
.gitlab-task-row:last-child { border-bottom: 0; }
.gitlab-task-row:hover, .gitlab-task-row:focus-within { background: var(--row-hover); }
.gitlab-task-row h4 { font-size: 14px; margin: 0; }
.gitlab-task-row p { margin: 3px 0 0; font-size: 12px; }
.task-meta, .task-path, .task-id { color: var(--muted); }
.task-id { font-family: var(--mono); }
.task-meta { display: grid; gap: 4px; font-size: 12px; }
.gitlab-task-row .tag { justify-self: start; }
.warning-text { color: var(--warning-ink); }
.danger-text { color: var(--danger); }
@container (max-width: 650px) {
  .task-controls .input { max-width: none; }
  .gitlab-task-row { grid-template-columns: minmax(0,1fr) auto; padding-inline: 3px; }
  .task-meta { display: flex; flex-wrap: wrap; gap: 8px; grid-row: 2; }
  .gitlab-task-row .tag { grid-area: 1 / 2; align-self: start; justify-self: end; }
  .gitlab-task-row .hint { font-size: 12px; }
}
@container (max-width: 430px) {
  .task-kinds { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); width: 100%; }
  .task-kinds button { padding-inline: 2px; }
  .gitlab-task-row { grid-template-columns: minmax(0,1fr) auto; gap: 6px; }
  .task-identity-block { grid-column: 1 / -1; }
  .gitlab-task-row .tag { grid-area: 2 / 1; justify-self: start; align-self: center; }
  .task-meta { grid-area: 2 / 1; margin-left: 66px; gap: 2px 6px; }
}
@media(max-width:650px) {
  .gitlab-form-grid { grid-template-columns: minmax(0,1fr); }
  .gitlab-actions { gap: 6px; }
  .gitlab-actions .btn { white-space: normal; }
  .gitlab-workspace .surface-card { padding: 14px; }
}
</style>
