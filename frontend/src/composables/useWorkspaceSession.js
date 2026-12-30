import { computed, nextTick, reactive, ref } from 'vue';
import { api, clearToken, getToken, setToken } from '../api.js';
import { useBackendStatus } from './useBackendStatus.js';
import { confirmUnsaved } from './useUnsavedChanges.js';

// Routing and open dialogs belong to the workspace. Keep the login state local here.
export function useWorkspaceSession({ view, pushToast, requestConfirm, switchView, applyRoute, closeWorkspace }) {
  const ready = ref(false);
  const token = ref(getToken());
  const workspaceReady = ref(false);
  const refreshToken = computed(() => workspaceReady.value ? token.value : '');
  const loginLoading = ref(false);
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
  const canOperate = computed(() => canManage.value || user.roles.includes('maintainer'));
  function canOpenView(target) {
    return canManage.value || ['tasks', 'matrix', 'taskLogs'].includes(target) ||
      (target === 'gitlab' && canPublish.value);
  }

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
    closeWorkspace();
  }

  async function bootstrap() {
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
  }

  return {
    ready, token, workspaceReady, refreshToken, backendStatus, hasBackendWarning, markBackendHealthy,
    loginLoading, loginForm, loginError, passwordInput, user, canManage, canPublish, canOperate, canOpenView,
    bootstrap, checkBackend, retryBootstrap, handleLogin, handleLogout, handleRequestFailure,
  };
}
