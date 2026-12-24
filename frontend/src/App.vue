<template>
  <div v-if="assetFailure" class="asset-recovery" role="alert">
    <strong>页面资源加载失败，可能已发布新版本</strong>
    <p>请刷新以获取当前版本。若有未保存的修改，请先保存或复制；刷新前也会提醒确认。</p>
    <button class="btn primary" type="button" @click="refreshPageAssets">刷新页面资源</button>
  </div>
  <div v-if="!ready" class="boot-screen">
    <div class="boot-card">
      <BrandLogo class="boot-mark" />
      <div class="boot-copy">
        <strong>定时任务调度</strong>
        <span>{{ backendStatus.message }}</span>
        <button
          v-if="backendStatus.error"
          class="btn"
          type="button"
          @click="retryBootstrap"
        >
          重新检测
        </button>
      </div>
    </div>
  </div>

  <main
    v-else-if="!token || !workspaceReady"
    class="login-screen"
  >
    <section class="login-panel">
      <div class="login-brief">
        <div class="login-brand-row">
          <BrandLogo /><span>WORKFLOW SCHEDULER</span>
        </div>
        <h1>定时任务调度</h1>
        <p>使用已分配的账户登录，系统会根据账户权限进入相应工作区。</p>
      </div>
      <form class="login-form" :aria-busy="loginLoading" @submit.prevent="handleLogin" @input="loginError = ''">
        <div class="login-form-head">
          <div>
            <h2>登录工作区</h2>
            <p class="hint">管理员和普通用户使用同一个登录入口。</p>
          </div>
          <ThemeToggle :light="lightTheme" @toggle="toggleTheme" />
        </div>
        <div v-if="backendStatus.error" class="inline-alert danger">
          <strong>后端未连接</strong>
          <span>{{ backendStatus.error }}</span>
          <button class="btn" type="button" @click="checkBackend()">
            重试
          </button>
        </div>
        <div
          v-else
          class="inline-alert"
          :class="backendStatus.ready ? 'login-ready' : 'warning'"
        >
          <strong>{{
            backendStatus.ready ? '服务已就绪' : '接口已连接，服务尚未就绪'
          }}</strong>
          <span>{{ backendStatus.message }}</span>
        </div>
        <div class="form-row">
          <label for="username">用户名</label>
          <input
            id="username"
            v-model.trim="loginForm.username"
            class="input"
            autocomplete="username"
            :readonly="loginLoading"
            :aria-describedby="loginError ? 'login-error' : undefined"
            required
          />
        </div>
        <div class="form-row">
          <label for="password">密码</label>
          <input
            id="password"
            ref="passwordInput"
            v-model="loginForm.password"
            class="input"
            type="password"
            autocomplete="current-password"
            :readonly="loginLoading"
            :aria-describedby="loginError ? 'login-error' : undefined"
            required
          />
        </div>
        <div v-if="loginError" id="login-error" role="alert" class="inline-alert danger">
          <strong>登录失败</strong>
          <span>{{ loginError }}</span>
        </div>
        <button
          class="btn primary"
          type="submit"
          aria-label="登录"
          :disabled="loginLoading || !backendStatus.reachable"
        >
          <span class="btn-icon">></span>
          {{ loginLoading ? '登录中...' : '登录' }}
        </button>

      </form>
    </section>
  </main>

  <div v-else class="app-shell" :class="{ 'nav-expanded': navExpanded }">
    <button type="button" class="btn primary skip-navigation" @click="focusContent">跳过导航，进入主内容</button>
    <aside class="sidebar" :class="{ open: mobileNavOpen }" @keydown.esc="closeMobileNav">
      <div class="brand">
        <BrandLogo />
        <div class="brand-copy">
          <h1>{{ user.project || '定时任务调度' }}</h1>
          <span>Workflow Scheduler</span>
        </div>
      </div>
      <button
        ref="mobileToggle"
        class="btn icon-only mobile-menu"
        type="button"
        title="菜单"
        aria-label="菜单"
        :aria-expanded="mobileNavOpen"
        aria-controls="workspace-navigation"
        @click="mobileNavOpen = !mobileNavOpen"
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path :d="mobileNavOpen ? 'M6 6l12 12M6 18 18 6' : 'M4 6h16M4 12h16M4 18h16'" />
        </svg>
      </button>
      <nav id="workspace-navigation" class="nav" aria-label="工作区导航">
        <button
          v-for="item in visibleNavItems"
          :key="item.id"
          class="nav-button"
          :class="{ active: activeNav.id === item.id }"
          type="button"
          :title="item.label"
          :aria-label="item.label"
          :aria-describedby="item.id === 'gitlab' && unreadUpdates ? 'gitlab-unread' : undefined"
          :aria-current="activeNav.id === item.id ? 'page' : undefined"
          @mouseenter="showNavHint(item, $event)"
          @mouseleave="navHint = null"
          @focus="showNavHint(item, $event)"
          @blur="navHint = null"
          @click="
            navHint = null;
            switchView(item.id);
          "
        >
          <span class="nav-icon" aria-hidden="true">
            <svg class="nav-svg" viewBox="0 0 24 24" role="img">
              <path v-for="path in item.iconPaths" :key="path" :d="path" />
            </svg>
          </span>
          <span class="nav-label">{{ item.label }}</span>
          <span v-if="item.id === 'gitlab' && unreadUpdates" id="gitlab-unread" class="nav-unread" :aria-label="`${unreadUpdates} 项未读更新`">{{ unreadUpdates }}</span>
        </button>
      </nav>
      <div class="sidebar-account">
        <ServiceStatus :status="backendStatus" />
        <UserMenu
          placement="sidebar"
          :name="user.name || 'Admin'"
          :avatar="user.avatar"
          :admin="canManage"
          :current="view"
          @navigate="switchView"
          @logout="handleLogout"
        />
      </div>
    </aside>

    <div class="main" :class="{ 'dashboard-page': view === 'dashboard' }">
      <header class="topbar">
        <button
          class="btn icon-only sidebar-toggle"
          type="button"
          :aria-expanded="navExpanded"
          aria-controls="workspace-navigation"
          :aria-label="navExpanded ? '收起导航' : '展开导航'"
          :title="navExpanded ? '收起导航' : '展开导航'"
          @click="navExpanded = !navExpanded"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <rect x="2.5" y="4" width="19" height="16" rx="3" />
            <path d="M9 4v16" />
            <path :d="navExpanded ? 'm16.5 9-3 3 3 3' : 'm14 9 3 3-3 3'" />
          </svg>
        </button>
        <div class="page-title">
          <h2>{{ activeNav.label }}</h2>
          <DashboardHealth v-if="view === 'dashboard'" :status="backendStatus" :stale="Boolean(dashboard.error)" />
          <span v-if="!canManage">{{ user.roles.includes('maintainer') ? '任务维护工作区 · 按授权操作' : '用户工作区 · 只读查看任务' }}</span>
        </div>
        <div v-if="canManage && (view === 'tasks' || hasBackendWarning)" class="top-actions">
          <button v-if="hasBackendWarning" class="btn warning" @click="switchView('systemLogs')">查看平台事件</button>
          <MaintenanceControl v-if="view === 'tasks'" :confirm="requestConfirm" />
        </div>
        <div class="topbar-tools">
          <template v-if="view === 'dashboard'">
            <span v-if="dashboard.updatedAt" class="dashboard-updated" :title="dashboard.updatedAt">
              更新于 {{ dashboard.updatedAt.slice(11) }}
            </span>
            <button class="btn icon-only dashboard-refresh" type="button" :disabled="dashboard.loading"
              :aria-busy="dashboard.loading" aria-label="刷新总览" title="刷新总览" @click="loadDashboard()">
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M20 10a8 8 0 1 0-1.2 6M20 4v6h-6" />
              </svg>
            </button>
          </template>
          <RuntimeOverview
            v-if="view === 'dashboard'"
            :can-manage="canManage"
            @detail="detailPid = $event"
            @execution="openExecution"
            @admin="switchView('admin')"
            @investigate="investigate"
          />
          <ThemeToggle :light="lightTheme" @toggle="toggleTheme" />
        </div>
      </header>

      <main ref="content" class="content" tabindex="-1" :aria-label="activeNav.label">
        <div
          v-if="backendStatus.error"
          class="inline-alert danger content-alert"
        >
          <strong>当前后端连接异常</strong>
          <span>{{ backendStatus.error }}</span>
          <button class="btn" type="button" @click="refreshActiveView()">
            重新检测
          </button>
        </div>

        <template v-if="view === 'dashboard'">
          <DashboardView :dashboard="dashboard" @tasks="showFilteredTasks" @execution="openExecution"
            :can-manage="canManage" :pending-actions="pendingActions"
            @queue="openWaitingQueue" @rerun="rerunFromDashboard"
            @record="openHistoryRecord" @detail="detailPid = $event" @logs="openDashboardLogs" />
        </template>

        <template v-else-if="['matrix','taskLogs','queue'].includes(view)">
          <ExecutionMatrixWorkspace
            :user-key="user.name"
            :can-manage="canManage"
            :confirm="requestConfirm"
            :selected-tab="view==='taskLogs'?'logs':view==='queue'?'queue':matrixTab"
            :queue-filter="queueFilter"
            @queue-filter-change="saveQueueFilter"
            @investigate="investigate"
            @select="selectExecutionTab"
            @record="openHistoryRecord"
            @history="openTaskHistory"
            @task="detailPid = $event"
            @execution="openExecution"
            @logs="openMatrixLogs"
          >
            <template #logs>
              <ExecutionLogsView
                :task-logs="taskLogs" :matrix-log-range="matrixLogRange"
                @search="searchTaskLogs" @reset="resetTaskLogFilters"
                @open="openTaskLog" @page="setTaskLogPage" @page-size="setTaskLogPageSize"
                @updates="loadTaskLogs(true)"
              />
            </template>
          </ExecutionMatrixWorkspace>
        </template>

        <template v-else-if="view === 'tasks'">
          <TaskWorkspaceView
            :tasks="tasks" :user-key="user.name"
            :selected-tasks="selectedTasks"
            :favorites="favorites"
            :only-favorites="onlyFavorites"
            :batch-busy="batchBusy"
            :batch-failures="batchFailures"
            :pending-actions="pendingActions"
            :can-manage="canManage"
            :can-operate="canOperate"
            @starter="switchView('packages')"
            @search="searchTasks()"
            @preset="searchTasks($event)"
            @record="openHistoryRecord"
            @filter="applyTaskFilter"
            @reset="resetTaskFilters"
            @restore-list="switchView('tasks')"
            @retry="loadTasks()"
            @page="setTaskPage"
            @page-size="setTaskPageSize"
            @batch="batchTaskAction"
            @selection="setSelectedTasks"
            @favorite="toggleFavorite"
            @select="toggleSelected"
            @detail="detailPid = $event"
            @execution="openActiveExecution"
            @action="editTask"
            @pause="pauseTask"
            @call="handleCallTask"
            @schedule="openScheduleDialog"
            @favorites-only="setFavoritesOnly"
          />
        </template>

        <template v-else-if="view === 'packages' && canManage"
          ><TaskExamples v-model:draft="starterDraft" :confirm="requestConfirm"
            @review="directory => switchView('gitlab', { directory })" /></template>
        <template v-else-if="view === 'gitlab' && canPublish">
          <GitlabUpdates :can-configure="canManage" @starter="switchView('packages')" @state="acceptGitlabState" @release="openPackages" />
        </template>
        <template v-else-if="['admin','connections','repository'].includes(view) && canManage"
          ><AdminPanel :current-user="user.name" :confirm="requestConfirm" @investigate="investigate"
        /></template>
        <template v-else-if="canManage">
          <SystemEventsView
            :system-logs="systemLogs"
            @search="searchSystemLogs"
            @revert="revertSystemDraft"
            @refresh="loadSystemLogs"
            @investigate="investigate"
            @detail="detailPid = $event"
            @reset="resetSystemLogFilters"
            @open="
              (row) => showModal('平台事件：' + row.id, row.systeminfo || ' ')
            "
            @page="setSystemLogPage"
            @page-size="setSystemLogPageSize"
          />
        </template>
      </main>
    </div>
  </div>

  <ModalShell :open="modal.open" :label="modal.title" @close="closeModal">
    <header class="modal-head">
      <h3>{{ modal.title }}</h3>
      <div class="modal-actions">
        <button class="btn" type="button" @click="toggleWrap">
          {{ modal.wrap ? '单行滚动' : '自动换行' }}
        </button>
        <button class="btn" type="button" @click="copyModalContent">
          复制内容
        </button>
        <button
          class="btn icon-only"
          type="button"
          title="关闭"
          @click="closeModal"
        >
          ×
        </button>
      </div>
    </header>
    <div class="modal-body">
      <pre class="log-pre" :class="{ nowrap: !modal.wrap }">{{
        modal.content
      }}</pre>
    </div>
  </ModalShell>

  <Teleport to="body"
    ><div
      v-if="navHint"
      class="nav-tooltip"
      :style="{ left: `${navHint.left}px`, top: `${navHint.top}px` }"
      aria-hidden="true"
    >
      {{ navHint.label }}
    </div></Teleport
  >
  <ToastStack ref="toastStack" />

  <ConfirmDialog :model-value="confirmState" @resolve="resolveConfirm" />
  <TaskReleaseDialog v-if="packageDialog && canPublish" :pid="packageDialog.pid" :reinstall="packageDialog.reinstall"
    :allow-operations="canManage" :confirm="requestConfirm" @execution="openExecution"
    @close="packageDialog = null" @changed="refreshPackageTasks" />
  <TaskDetailDialog
    v-if="detailPid"
    ref="taskDetail"
    :pid="detailPid"
    @schedule="openScheduleDialog"
    :confirm="requestConfirm"
    :can-manage="canManage"
    @close="detailPid = ''"
    @reinstall="openReinstall"
    @confirm-restore="confirmRestore"
  />
  <ExecutionDialog
    :run-id="drawerRunId"
    :history-record="executionHistory"
    @close="closeExecution"
    @run-loaded="linkExecutionHistory"
    @history-loaded="markBackendHealthy"
    @history-error="handleRequestFailure($event, { toastTitle: '日志读取失败' })"
  />
  <ScheduleDialog
    :open="scheduleDialog.open"
    :loading="scheduleDialog.loading"
    :saving="scheduleDialog.saving"
    :error="scheduleDialog.error"
    :error-stage="scheduleDialog.errorStage"
    :preview="scheduleDialog.preview"
    :preview-loading="scheduleDialog.previewLoading"
    :preview-error="scheduleDialog.previewError"
    :task="scheduleDialog.task"
    :schedule="scheduleDialog.data"
    @close="closeScheduleDialog"
    @save="saveSchedule"
    @reload="reloadSchedule"
    @preview="previewSchedule"
  />
</template>

<script setup>
import ServiceStatus from './components/ServiceStatus.vue';
import ThemeToggle from './components/ThemeToggle.vue';
import ToastStack from './components/ToastStack.vue';
import DashboardView from './views/DashboardView.vue';
import DashboardHealth from './components/DashboardHealth.vue';
import RuntimeOverview from './components/RuntimeOverview.vue';
import TaskWorkspaceView from './views/TaskWorkspaceView.vue';
import ExecutionLogsView from './views/ExecutionLogsView.vue';
import SystemEventsView from './views/SystemEventsView.vue';
import { assetFailure, isAssetFailure } from './assetRecovery';
import { useBackendStatus } from './composables/useBackendStatus';
import { useLiveUpdates } from './composables/useLiveUpdates';
import { useWorkspaceRefresh } from './composables/useWorkspaceRefresh.js';

import {
  defineAsyncComponent,
  onErrorCaptured,
  computed,
  nextTick,
  onMounted,
  onUnmounted,
  reactive,
  ref,
  watch,
} from 'vue';
import ModalShell from './components/ModalShell.vue';
import { readPreference, writePreference } from './workspacePreferences';
import { readRoute, routeHash } from './routeLocation';
import { eventValues, filterValues, investigationHash, readFilter } from './investigationRoutes.js';
import { useSystemEvents } from './composables/useSystemEvents.js';
import BrandLogo from './components/BrandLogo.vue';
import { useGitlabUpdates } from './composables/useGitlabUpdates';
import UserMenu from './components/UserMenu.vue';
import { api, clearToken, getToken, setToken } from './api';
import { copyText } from './clipboard';
import { navItems } from './workspaceNavigation.js';
import { useScheduleWorkspace } from './composables/useScheduleWorkspace.js';
import { useTaskActions } from './composables/useTaskActions.js';
import ConfirmDialog from './components/ConfirmDialog.vue';
import ScheduleDialog from './components/ScheduleDialog.vue';
import { useTaskWorkspace } from './composables/useTaskWorkspace';
import { useLogWorkspace } from './composables/useLogWorkspace';
import { recentDates } from './timebase';
import { useDashboardWorkspace } from './composables/useDashboardWorkspace';
import MaintenanceControl from './components/MaintenanceControl.vue';
import ExecutionDialog from './components/ExecutionDialog.vue';
const AdminPanel = defineAsyncComponent(
  () => import('./components/AdminPanel.vue'),
);
const GitlabUpdates = defineAsyncComponent(() => import('./components/GitlabUpdates.vue'));
const TaskExamples = defineAsyncComponent(() => import('./components/TaskExamples.vue'));
const TaskDetailDialog = defineAsyncComponent(() => import('./components/TaskDetailDialog.vue'));
const TaskReleaseDialog = defineAsyncComponent(() => import('./components/TaskReleaseDialog.vue'));
const ExecutionMatrixWorkspace = defineAsyncComponent(
  () => import('./components/ExecutionMatrixWorkspace.vue'),
);
import { confirmUnsaved } from './composables/useUnsavedChanges';
import { useConfirm } from './composables/useConfirm';
onErrorCaptured(error => { if (isAssetFailure(error)) { assetFailure.value = true; return false; } });
async function refreshPageAssets() {
  if (!await confirmUnsaved(requestConfirm)) return;
  const target = new URL(window.location.href);
  target.searchParams.set('_wfs_reload', String(Date.now()));
  window.location.replace(target.href);
}

const lightTheme = ref(document.documentElement.dataset.theme === 'light');

function toggleTheme() {
  lightTheme.value = !lightTheme.value;
  const theme = lightTheme.value ? 'light' : 'dark';
  document.documentElement.dataset.theme = theme;
  document.documentElement.style.colorScheme = theme;
  try { localStorage.setItem('workflow_scheduler_theme', theme); } catch { /* Storage is optional. */ }
}

const navHint = ref(null);
const navExpanded = ref(Boolean(readPreference('wfs:nav-expanded', true)));
watch(navExpanded, (value) => writePreference('wfs:nav-expanded', value));
function showNavHint(item, event) {
  if (navExpanded.value || mobileNavOpen.value) return;
  const rect = event.currentTarget.getBoundingClientRect();
  navHint.value = {
    label: item.label,
    top: rect.top + rect.height / 2,
    left: rect.right + 10,
  };
}

const ready = ref(false);
const token = ref(getToken());
const workspaceReady = ref(false);
const refreshToken = computed(() => workspaceReady.value ? token.value : '');
let acceptedHash = window.location.hash;
const initialRoute = readRoute(acceptedHash);
const view = ref(initialRoute.view);
const matrixTab = ref(initialRoute.params.get('tab') || 'logs');
const queueFilter = ref(null);
let queueValues = {};
const packageDialog = ref(null);
// Keep the directory draft when returning from code review, never across sessions.
const starterDraft = ref({});
watch(token, () => { starterDraft.value = {}; });
const mobileNavOpen = ref(false);
const mobileToggle = ref(null);
function closeMobileNav() {
  if (!mobileNavOpen.value) return;
  mobileNavOpen.value = false;
  mobileToggle.value?.focus();
}
const loginLoading = ref(false);
const detailPid = ref('');
const taskDetail = ref(null);
const executionRunId = ref('');
const executionHistory = ref(null);
const drawerRunId = computed(() => {
  const id = executionHistory.value?.logid;
  return executionRunId.value || (/^[a-f0-9]{32}$/.test(id) ? id : '');
});
const toastStack = ref(null);
const content = ref(null);
function focusContent() {
  content.value?.focus({ preventScroll: true });
  content.value?.scrollIntoView({ block: 'start' });
}
const { confirmState, requestConfirm, resolveConfirm } = useConfirm();


const {
  backendStatus,
  markBackendHealthy,
  checkBackend: probeBackend,
} = useBackendStatus();
const hasBackendWarning = computed(() => !backendStatus.reachable ||
  Object.values(backendStatus.components || {}).some(item => item.status === 'unavailable'));

const loginForm = reactive({
  username: '',
  password: '',
});
const passwordInput = ref(null), loginError = ref('');


const user = reactive({
  project: '',
  name: '',
  avatar: '',
  roles: [],
  taskAccess:{capabilities:[]},
});
const canManage = computed(() => user.roles.includes('admin'));
const canPublish = computed(() => canManage.value ||
  (user.roles.includes('maintainer') && user.taskAccess.capabilities.includes('publish')));
const gitlabEnabled = computed(() => Boolean(token.value) && canManage.value);
const { unreadCount: unreadUpdates, accept: acceptGitlabState } = useGitlabUpdates(gitlabEnabled);
const canOperate = computed(() => canManage.value || user.roles.includes('maintainer'));
const visibleNavItems = computed(() =>
  navItems.filter(item => ['tasks', 'matrix'].includes(item.id) ||
    (item.id === 'dashboard' && canManage.value) || (item.id === 'gitlab' && canPublish.value)),
);

function canOpenView(target) {
  return canManage.value || ['tasks', 'matrix', 'taskLogs'].includes(target) ||
    (target === 'gitlab' && canPublish.value);
}

const {
  tasks,
  favorites,
  onlyFavorites,
  selectedTasks,
  batchBusy,
  batchFailures,
  toggleFavorite,
  toggleSelected,
  setSelectedTasks,
  loadTasks,
  loadGroups,
  resetTaskFilters,
  applyTaskFilter,
  searchTasks,
  setFavoritesOnly,
  setTaskOverview,
  setTaskPage,
  setTaskPageSize,
  batchTaskAction,
} = useTaskWorkspace(() => token.value ? user.name : '', {
  markBackendHealthy,
  handleRequestFailure,
  requestConfirm,
  pushToast,
});

const { dashboard, loadDashboard } =
  useDashboardWorkspace({
    token: refreshToken,
    view,
    markBackendHealthy,
    handleRequestFailure,
  });
const {
  taskLogs,
  applyTaskLogRoute,
  matrixLogRange,
  loadTaskLogs,
  resetTaskLogFilters,
  searchTaskLogs,
  setTaskLogPage,
  setTaskLogPageSize,
} = useLogWorkspace({ markBackendHealthy, handleRequestFailure, syncRoute });
const {
  systemLogs,
  applySystemLogRoute,
  searchSystemLogs,
  revertSystemDraft,
  loadSystemLogs,
  loadSystemIds,
  resetSystemLogFilters,
  setSystemLogPage,
  setSystemLogPageSize,
} = useSystemEvents({
  markBackendHealthy, handleRequestFailure,
  saveFilter: params => replaceFilter('systemLogs', eventValues(params)),
});
const { stopLiveEvents } = useLiveUpdates({
  token: refreshToken,
  view,
  tasks,
  taskLogs,
  loadTasks,
  loadTaskLogs,
  markBackendHealthy,
  handleRequestFailure,
});
const {refreshActiveView} = useWorkspaceRefresh({token: refreshToken, view, loadDashboard, loadTasks, loadGroups,
  loadTaskLogs, loadSystemLogs, loadSystemIds, checkBackend, backendStatus, pushToast});
const modal = reactive({
  open: false,
  title: '',
  content: '',
  wrap: true,
});

const {
  scheduleDialog, openScheduleDialog, closeScheduleDialog, reloadSchedule, previewSchedule, saveSchedule,
} = useScheduleWorkspace({
  view, markBackendHealthy, handleRequestFailure, requestConfirm, pushToast, loadTasks, loadDashboard,
  onSaved(taskId) {
    if (detailPid.value === taskId) return taskDetail.value?.refresh();
  },
});
const {pendingActions,editTask,handleCallTask,pauseTask,confirmRestore}=useTaskActions({view,taskLogs,loadTasks,loadTaskLogs,markBackendHealthy,handleRequestFailure,requestConfirm,pushToast,openExecution});

const activeNav = computed(
  () => navItems.find((item) => item.id === (['queue','taskLogs'].includes(view.value)?'matrix':['connections','repository'].includes(view.value)?'admin':view.value)) || navItems[0],
);

function pushToast(type, title, message) {
  toastStack.value?.show(type, title, message);
}
watch(token, () => toastStack.value?.clear(), { flush: 'sync' });

function isAuthError(error) {
  return String(error?.code) === '50008';
}

async function handleRequestFailure(error, options = {}) {
  if (isAuthError(error)) {
    clearToken();
    token.value = '';
    pushToast('error', '会话已失效', '登录状态已过期，请重新登录。');
    return true;
  }

  if (
    error?.code === 'NETWORK_ERROR' ||
    error?.code === 'INVALID_JSON_RESPONSE'
  ) {
    backendStatus.reachable = false;
    backendStatus.error = error.message;
    backendStatus.message = error.message;
  } else if (String(error?.code || '').startsWith('HTTP_5')) {
    probeBackend();
  }

  if (options.state) {
    options.state.error = error.message;
  }
  if (options.toastTitle) {
    pushToast('error', options.toastTitle, error.message);
  }
  return false;
}

async function checkBackend(options = {}) {
  const reachable = await probeBackend();
  if (!reachable && !options.silent)
    pushToast('error', '后端不可达', backendStatus.error);
  return reachable;
}

async function retryBootstrap() {
  const reachable = await checkBackend();
  if (reachable) {
    ready.value = true;
  }
}

function showModal(title, content) {
  modal.title = title;
  modal.content = formatModalContent(content);
  modal.wrap = true;
  modal.open = true;
}

function formatModalContent(content) {
  if (content === undefined || content === null || content === '') {
    return ' ';
  }
  if (typeof content === 'string') {
    return content;
  }
  try {
    return JSON.stringify(content, null, 2);
  } catch (error) {
    return String(content);
  }
}

function closeModal() {
  modal.open = false;
}

function toggleWrap() {
  modal.wrap = !modal.wrap;
}

async function copyModalContent() {
  if (await copyText(modal.content || '')) {
    pushToast('success', '复制成功', '日志内容已复制到剪贴板。');
  } else {
    pushToast('error', '复制失败', '请选中日志文字，再用系统的复制命令。');
  }
}

async function loadUser() {
  const data = await api.userInfo();
  markBackendHealthy();
  user.project = data.project || '定时任务调度';
  user.name = data.name || 'Admin';
  user.avatar = data.avatar || '/static/img/head.gif';
  user.roles = data.roles || [];
  user.taskAccess=data.task_access || {capabilities:[]};

  if (data.csrf_token) {
    setToken(data.csrf_token);
    token.value = data.csrf_token;
  }
  if (!canOpenView(view.value)) await switchView('tasks');
  const prefix = canManage.value ? '/admin/' : '/viewer/';
  window.history.replaceState(null, '', prefix + window.location.hash);
}

async function handleLogin() {
  if (loginLoading.value) return;
  loginError.value = '';
  loginLoading.value = true;
  workspaceReady.value = false;
  try {
    const data = await api.login({ ...loginForm });
    loginForm.password = '';
    user.roles = data.role ? [data.role] : [];
    markBackendHealthy();
    setToken(data.csrf_token);
    token.value = data.csrf_token;
    await loadUser();
    await applyRoute();
    workspaceReady.value = true;
  } catch (error) {
    const expired = await handleRequestFailure(error);
    if (!expired && !backendStatus.error) {
      loginError.value = error.message;
      if (error.code === 'HTTP_401') {
        loginForm.password = '';
        await nextTick();
        passwordInput.value?.focus();
      }
    }
  } finally {
    loginLoading.value = false;
  }
}

async function handleLogout() {
  if(!await confirmUnsaved(requestConfirm))return;

  try {
    await api.logout();
  } catch (error) {
    await handleRequestFailure(error);
  }
  clearToken();
  token.value = '';
  workspaceReady.value = false;
  user.roles = [];
  packageDialog.value = null;
  detailPid.value = '';
  closeExecution();
  scheduleDialog.open = false;
  scheduleDialog.data = null;
  closeModal();
  stopLiveEvents();
}

async function switchView(nextView, params = {}) {
  if (token.value && !canOpenView(nextView === 'queue' ? 'matrix' : nextView)) nextView = 'tasks';
  const hash = nextView === 'queue' ? routeHash('matrix', { tab: 'queue' }) : routeHash(nextView, nextView === 'gitlab' ? params : {});
  const route = readRoute(hash);
  if (route.view !== view.value && !await confirmUnsaved(requestConfirm)) return;
  const changedTaskScope = setTaskOverview('');
  if (route.view === 'systemLogs' && view.value !== 'systemLogs') applySystemLogRoute(route.params);
  view.value = route.view;
  matrixTab.value = route.params.get('tab') || 'logs';
  acceptedHash = hash;
  window.location.hash = acceptedHash;
  const fromMenu = mobileNavOpen.value;
  mobileNavOpen.value = false;
  if (changedTaskScope && route.view === 'tasks') loadTasks();
  if (fromMenu) await nextTick(focusContent);
}

function openPackages(pid) {
  detailPid.value = '';
  if (pid) packageDialog.value = { pid };
  else switchView('packages');
}
async function openReinstall(pid) {
  if (!pid || !canPublish.value || packageDialog.value) return;
  const session = token.value;
  if (!await confirmUnsaved(requestConfirm) || session !== token.value || !canPublish.value) return;
  detailPid.value = '';
  packageDialog.value = { pid, reinstall: true };
}
async function refreshPackageTasks() {
  await Promise.all([loadTasks(), loadGroups()]);
}

function openTaskLog(row) {
  openExecution('', row);
}

async function applyRoute(event) {
  const hash = window.location.hash;
  const route = readRoute(hash);
  if (token.value && user.roles.length && !canOpenView(route.view)) {
    switchView('tasks');
    return;
  }
  if ((route.view !== view.value || route.pid !== detailPid.value) && !await confirmUnsaved(requestConfirm)) {
    const previousHash = event?.oldURL ? new URL(event.oldURL).hash : acceptedHash;
    window.history.replaceState(null, '', previousHash || routeHash(view.value));
    return;
  }
  if (hash !== window.location.hash) return;
  const previous = view.value;
  acceptedHash = hash;
  view.value = route.view;
  matrixTab.value = route.params.get('tab') || 'logs';
  if (!token.value) return;
  detailPid.value = route.run ? '' : route.pid;
  if (executionHistory.value?.logid !== route.run) executionHistory.value = null;
  executionRunId.value = route.run;
  const changedTaskScope = setTaskOverview(route.view === 'tasks' ? route.params.get('overview') : '');
  if (changedTaskScope && route.view === 'tasks') loadTasks();
  if (route.view === 'taskLogs') applyTaskLogRoute(route.params);
  if (route.view === 'systemLogs' && applySystemLogRoute(route.params) &&
      previous === 'systemLogs' && workspaceReady.value) loadSystemLogs();
  applyQueueRoute(route);
}
function investigate(payload) {
  if (!canManage.value) return;
  const hash = investigationHash(payload);
  if (hash && hash !== location.hash) location.hash = hash;
}
function replaceFilter(target, values) {
  const current = readRoute(location.hash);
  if (current.view !== target || view.value !== target) return;
  acceptedHash = routeHash(target, { ...Object.fromEntries(current.params), ...values });
  history.replaceState(history.state, '', acceptedHash);
}
function applyQueueRoute(route) {
  if (!['matrix', 'queue', 'taskLogs'].includes(route.view) || !canManage.value) {
    queueValues = {};
    queueFilter.value = null;
    return;
  }
  if (route.view !== 'queue' && route.params.get('tab') !== 'queue') return;
  const filter = readFilter(route.params, 'queue');
  const next = filterValues(filter);
  // A drawer open/close on the same page must not erase unsent search text.
  if (Object.keys(next).some(key => next[key] !== queueValues[key])) queueFilter.value = filter;
  queueValues = next;
}
function saveQueueFilter(filter) {
  const route = readRoute(location.hash);
  if (!(route.view === 'queue' || (route.view === 'matrix' && route.params.get('tab') === 'queue'))) return;
  queueValues = filterValues(filter);
  replaceFilter(route.view, queueValues);
}
function syncRoute() {
  const current = readRoute(window.location.hash);
  const values = Object.fromEntries(current.params);
  if(!detailPid.value || current.pid!==detailPid.value){delete values.detail;delete values.detailRun;}
  values.pid = detailPid.value;
  values.run = executionRunId.value;
  if (view.value === 'taskLogs') Object.assign(values, logRouteValues());
  const hash = routeHash(view.value, values);
  if (hash !== window.location.hash) {
    const dashboard = current.view === 'dashboard' && view.value === 'dashboard';
    if (dashboard && (current.pid || current.run) && !values.pid && !values.run) {
      // Closing an overlay must not put the just-closed run behind the Back button.
      // A direct link has no known return entry, so keep the user on this page.
      if (window.history.state?.dashboardReturn === hash) window.history.back();
      else window.history.replaceState(null, '', hash);
    } else {
      const origin = dashboard && !current.pid && !current.run ? { dashboardReturn: window.location.hash } : null;
      window.history.pushState(origin, '', hash);
    }
  }
  acceptedHash = hash;
}
function logRouteValues() {
  return {
      taskid: taskLogs.params.taskid,
      taskname: taskLogs.params.taskname,
      state: taskLogs.params.taskstate,
      start: taskLogs.params.startDate,
      end: taskLogs.params.endDate,
      scope: taskLogs.params.scope,
      from: matrixLogRange.value[0] || '',
      to: matrixLogRange.value[1] || '',
  };
}
window.addEventListener('hashchange', applyRoute);
watch([detailPid, executionRunId], syncRoute);

function openExecution(runId, history = null) {
  detailPid.value = '';
  executionHistory.value = history;
  executionRunId.value = runId;
}
function linkExecutionHistory(runId) {
  if (executionHistory.value?.logid === runId) executionRunId.value = runId;
}
function closeExecution() {
  executionRunId.value = '';
  executionHistory.value = null;
}
async function openActiveExecution(row) {
  try {
    const runs = await api.runs(row.id);
    const active = runs.find((run) =>
      ['running', 'queued'].includes(run.status),
    );
    if (active) openExecution(active.run_id);
    else detailPid.value = row.id;
  } catch (error) {
    await handleRequestFailure(error, { toastTitle: '执行记录读取失败' });
  }
}
function selectExecutionTab(tab) {
  const hash=tab==='logs'?routeHash('taskLogs',logRouteValues()):routeHash('matrix',{tab,...(tab==='queue'?queueValues:{})});
  if(hash!==window.location.hash)window.location.hash=hash;
}
function openHistoryRecord(record) {
  openTaskLog({id:record.pid,name:record.name,logid:record.run_id,datetime:record.query_end || record.end_time});
}
function openWaitingQueue() {
  if (canManage.value) window.location.hash = routeHash('matrix', { tab: 'queue', status: 'pending' });
}
async function rerunFromDashboard(task) {
  const session = token.value;
  if (!canManage.value || pendingActions[task.pid]) return;
  const confirmed = await requestConfirm({
    title: '重新执行任务？', message: task.name, eyebrow: '手动执行',
    details: [task.pid, '将按当前配置手动执行一次，可能重复处理业务数据。不会重放历史参数。'],
    confirmText: '确认执行',
  });
  if (!confirmed || session !== token.value || view.value !== 'dashboard' || pendingActions[task.pid]) return;
  pendingActions[task.pid] = true;
  let row;
  try {
    const data = await api.taskState({ ids: [task.pid], pagesize: 1 });
    if (session !== token.value || !canManage.value || view.value !== 'dashboard') return;
    row = data.items?.find(item => item.id === task.pid);
    if (!row || row.last_status !== task.last_status || row.pending) {
      pushToast('error', '未提交执行', '任务状态已变化或已有活动实例，请刷新总览后查看。');
      return;
    }
  } catch (error) {
    await handleRequestFailure(error, { toastTitle: '无法核对任务状态' });
    return;
  } finally {
    delete pendingActions[task.pid];
  }
  await handleCallTask(row);
}
function openDashboardLogs(hour) {
  if (!hour) {
    window.location.hash = routeHash('taskLogs', { ...recentDates(), scope: 'all' });
    return;
  }
  const day = hour.slice(0, 10);
  if (hour.length === 10) {
    window.location.hash = routeHash('taskLogs', {
      scope: 'all', start: day, end: day, from: day + ' 00:00:00', to: day + ' 23:59:59.999999',
    });
    return;
  }
  // The history endpoint accepts inclusive end times, down to microseconds.
  window.location.hash = routeHash('taskLogs', {
    scope: 'all', start: day, end: day, from: hour, to: hour.slice(0, 13) + ':59:59.999999',
  });
}
function openTaskHistory(record) {
  const dates=recentDates();
  const end=record.end_time?.slice(0,10) || dates.end;
  window.location.hash=routeHash('taskLogs',{taskid:record.pid,scope:'all',start:end<dates.start?end:dates.start,end:end<dates.start?end:dates.end});
}
function openMatrixLogs(record) {
  // A bucket can end at midnight, while its inclusive query ends on the previous day.
  const { query_start: from, query_end: to } = record;
  window.location.hash = routeHash('taskLogs', {
    taskid: record.pid, scope: record.scope || 'online', from, to,
    start: (from || record.start_time).slice(0, 10), end: (to || record.end_time).slice(0, 10),
  });
}
function showFilteredTasks(status) {
  window.location.hash = routeHash('tasks', { overview: status || 'all' });
}
// Keep a dashboard link reloadable without overwriting the user's saved list.
watch(() => tasks.overview, overview => {
  if (!overview || view.value !== 'tasks') return;
  const current = readRoute(window.location.hash);
  if (current.view !== 'tasks' || current.params.get('overview') === overview) return;
  current.params.set('overview', overview);
  acceptedHash = routeHash('tasks', Object.fromEntries(current.params));
  window.history.replaceState(window.history.state, '', acceptedHash);
});
onMounted(async () => {
  if (!navItems.some((item) => item.id === view.value)) {
    view.value = 'dashboard';
  }

  const reachable = await checkBackend({ silent: true });
  ready.value = true;

  if (!reachable) {
    return;
  }
  const hadToken = Boolean(token.value);
  try {
    await loadUser();
    await applyRoute();
    workspaceReady.value = true;
  } catch (error) {
    if (isAuthError(error)) {
      clearToken();
      token.value = '';
    }
    if (hadToken || !isAuthError(error))
      pushToast('error', '登录状态检查失败', error.message);
  }
});

onUnmounted(() => {
  window.removeEventListener('hashchange', applyRoute);
  stopLiveEvents();
});
</script>

<style scoped>
.skip-navigation { position: fixed; inset: 10px auto auto 12px; z-index: 99; transform: translateY(-180%); }
.skip-navigation:focus { transform: none; }
.content { scroll-margin-top: var(--topbar-height); }
.content:focus { outline: none; }
.content:focus-visible { outline: 2px solid var(--brand); outline-offset: -3px; }
#login-error { overflow-wrap: anywhere; }
@media (max-width: 980px) { .content { scroll-margin-top: 0; } }
.nav-unread { position: absolute; inset-block-start: 3px; inset-inline-end: 4px; padding: 1px 5px; border-radius: 10px; background: var(--brand-fill); color: var(--on-brand); font-size: 11px; }
.topbar > .page-title { margin-inline-end: auto; }
.dashboard-page .page-title { display: flex; align-items: center; gap: 18px; }
.dashboard-page .page-title h2 { font-size: 23px; white-space: nowrap; }
.dashboard-page .topbar-tools :deep(.theme-toggle) {
  background: transparent; border-color: transparent; width: 36px; padding: 6px;
}
.dashboard-page .topbar-tools :deep(.theme-toggle span) { display: none; }
.dashboard-page .topbar-tools :deep(.theme-toggle:hover) { background: var(--panel-soft); }
@media (max-width: 760px) {
  .dashboard-page .page-title { gap: 10px; flex-wrap: wrap; row-gap: 0; }
  .dashboard-page .page-title h2 { font-size: 20px; }
  .dashboard-page .topbar-tools { gap: 3px; }
}
.dashboard-updated { color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.dashboard-refresh, .sidebar-toggle { background: transparent; border-color: transparent; color: var(--muted-strong); }
.dashboard-refresh:hover, .sidebar-toggle:hover { background: var(--panel-soft); }
.dashboard-refresh svg, .sidebar-toggle svg, .mobile-menu svg {
  width: 20px; height: 20px; stroke: currentColor; fill: none;
  stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round;
}
@media (prefers-reduced-motion: no-preference) {
  .dashboard-refresh[aria-busy="true"] svg { animation: spin .9s linear infinite; }
}
@keyframes spin { to { transform: rotate(360deg); } }
@media (max-width: 760px) {
  .dashboard-updated { display: none; }
}
.topbar-tools { display: flex; align-items: center; justify-content: flex-end; gap: 8px; min-height: var(--control-height); }
@media (min-width: 601px) and (max-width: 980px) {
  .topbar { flex-direction: row; align-items: center; }
  .topbar > .top-actions { justify-content: flex-end; }
}
@media (max-width: 600px) {
  .topbar { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; }
  .topbar > .topbar-tools { grid-column: 2; grid-row: 1; }
  .topbar > .top-actions { grid-column: 1 / -1; grid-row: 2; justify-content: flex-end; }
  .topbar:has(> .top-actions > .maintenance-control:only-child):not(:has(.maintenance-notice)) {
    display: flex;
    flex-direction: row;
  }
}
.asset-recovery{position:fixed;top:16px;left:50%;transform:translateX(-50%);z-index:1200;width:min(560px,calc(100vw - 32px));box-sizing:border-box;padding:20px;border:1px solid var(--warning,#d4af65);border-radius:12px;background:var(--panel,#171717);color:var(--ink,#fff);box-shadow:var(--shadow);display:grid;gap:12px}.asset-recovery p{margin:0;line-height:1.6}.asset-recovery .btn{justify-self:start}
</style>
