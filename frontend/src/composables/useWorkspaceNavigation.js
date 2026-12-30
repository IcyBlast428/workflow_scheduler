import { computed, nextTick, onUnmounted, ref, watch } from 'vue';
import { readRoute, routeHash } from '../routeLocation.js';
import { filterValues, investigationHash, readFilter } from '../investigationRoutes.js';
import { recentDates } from '../timebase.js';
import { navItems } from '../workspaceNavigation.js';
import { confirmUnsaved } from './useUnsavedChanges.js';

export function useWorkspaceNavigation({
  view, token, user, canManage, canPublish, canOpenView, workspaceReady, requestConfirm, preferredTab,
  tasks, setTaskOverview, loadTasks, taskLogs, applyTaskLogRoute, matrixLogRange,
  applySystemLogRoute, loadSystemLogs, detailPid, executionRunId, executionHistory,
}) {
  let acceptedHash = window.location.hash;
  const initialRoute = readRoute(acceptedHash);
  const matrixTab = ref(initialRoute.params.get('tab') || 'logs');
  const queueFilter = ref(null);
  let queueValues = {};
  const mobileNavOpen = ref(false);
  const mobileToggle = ref(null);
  function closeMobileNav() {
    if (!mobileNavOpen.value) return;
    mobileNavOpen.value = false;
    mobileToggle.value?.focus();
  }
  const content = ref(null);
  function focusContent() {
    content.value?.focus({ preventScroll: true });
    content.value?.scrollIntoView({ block: 'start' });
  }
  const visibleNavItems = computed(() =>
    navItems.filter(item => ['tasks', 'matrix'].includes(item.id) ||
      (item.id === 'dashboard' && canManage.value) || (item.id === 'gitlab' && canPublish.value)),
  );
  const activeNav = computed(
    () => navItems.find((item) => item.id === (['queue','taskLogs'].includes(view.value)?'matrix':['connections','repository'].includes(view.value)?'admin':view.value)) || navItems[0],
  );

  function executionEntry(hash) {
    // Only a plain menu entry uses the preference. Links to a time, task or
    // queue always keep their own destination and never update this choice.
    if (hash !== '#matrix' || !user.roles.length) return hash;
    const tab = preferredTab.value;
    if (tab === 'logs' || (tab === 'queue' && !canManage.value)) return hash;
    return routeHash('matrix', { tab });
  }
  async function switchView(nextView, params = {}) {
    if (token.value && !canOpenView(nextView === 'queue' ? 'matrix' : nextView)) nextView = 'tasks';
    const hash = nextView === 'queue' ? routeHash('matrix', { tab: 'queue' })
      : executionEntry(routeHash(nextView, params));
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

  async function applyRoute(event) {
    const incoming = window.location.hash;
    const hash = executionEntry(incoming);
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
    if (incoming !== window.location.hash) return;
    if (hash !== incoming) window.history.replaceState(window.history.state, '', hash);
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
  onUnmounted(() => window.removeEventListener('hashchange', applyRoute));
  watch([detailPid, executionRunId], syncRoute);
  function selectExecutionTab(tab) {
    preferredTab.value = tab;
    const hash=tab==='logs'?routeHash('taskLogs',logRouteValues()):routeHash('matrix',{tab,...(tab==='queue'?queueValues:{})});
    if(hash!==window.location.hash)window.location.hash=hash;
  }
  function openWaitingQueue() {
    if (canManage.value) window.location.hash = routeHash('matrix', { tab: 'queue', status: 'pending' });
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

  return {
    visibleNavItems, activeNav, mobileNavOpen, mobileToggle, closeMobileNav, content, focusContent,
    matrixTab, queueFilter, applyRoute, switchView, replaceFilter, saveQueueFilter, syncRoute, investigate,
    selectExecutionTab, openWaitingQueue, openDashboardLogs, openTaskHistory, openMatrixLogs, showFilteredTasks,
  };
}
