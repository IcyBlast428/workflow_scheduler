import { watch, onScopeDispose } from 'vue';
import { useRefreshLoop } from './useRefreshLoop.js';
import { api } from '../api.js';
import { businessDate } from '../timebase.js';

// 任务可能在两次采样之间完成，日志变化也会影响最近结果、失败次数和筛选。
// 滚动升级期间，旧服务忽略 scope 并返回完整任务列表。
function eventMarker(scope, payload) {
  const logs = payload.logs ?? {};
  return scope === 'tasks'
    ? JSON.stringify([payload.task_revision ?? payload.tasks ?? [], logs])
    : JSON.stringify(logs);
}

export function useLiveUpdates({
  token,
  view,
  tasks,
  taskLogs,
  loadTasks,
  loadTaskLogs,
  markBackendHealthy,
  handleRequestFailure,
}) {
  let appliedMarker = null;
  let epoch = 0;
  let stopped = false;

  function scopeForView(includeFuture = false) {
    if (!token.value || stopped) return '';
    if (view.value === 'tasks') return 'tasks';
    if (view.value !== 'taskLogs') return '';
    const today = businessDate();
    const end = taskLogs.liveEndDate;
    return (includeFuture ? end >= today : end === today) ? 'logs' : '';
  }

  function invalidate() {
    epoch++;
    appliedMarker = null;
  }

  function available() {
    return !document.hidden && document.visibilityState !== 'hidden' && navigator.onLine !== false;
  }

  async function pollLiveEvents() {
    // 同一时刻只有一个读取。切页时若上次请求尚未结束，丢弃迟到结果并立即补读新页面。
    while (available()) {
      const scope = scopeForView();
      if (!scope) return;
      const generation = epoch;
      const identity = token.value;
      const current = () => generation === epoch && identity === token.value && scope === scopeForView();
      try {
        const payload = await api.events({ scope });
        if (!current()) continue;
        if (!available()) return;
        markBackendHealthy();
        const marker = eventMarker(scope, payload);
        if (marker === appliedMarker) return;

        // 只确认已成功消费的标记。前台加载中或后台失败时，下次即使版本不变也要重试。
        appliedMarker = null;
        if (scope === 'tasks') {
          if (tasks.loading) return;
          await loadTasks(false, { silent: tasks.loaded === true });
        } else {
          if (!taskLogs.loaded || taskLogs.loading) return;
          await loadTaskLogs(false, { silent: true, buffer: true });
        }
        if (!current()) continue;
        if (scope === 'tasks' ? tasks.error : taskLogs.refreshError) return false;
        appliedMarker = marker;
        return true;
      } catch (error) {
        if (!current()) continue;
        await handleRequestFailure(error);
        return false;
      }
    }
  }

  const polling = useRefreshLoop({
    load: pollLiveEvents,
    // 未来日期保留本地定时器，到当天才请求。
    enabled: () => Boolean(scopeForView(true)),
    key: () => `${token.value}:${view.value === 'taskLogs' ? taskLogs.liveEndDate : view.value}`,
    onResume: invalidate,
  });

  function stopLiveEvents() {
    invalidate();
    polling.stop();
  }
  watch(token, value => { if (!value) stopLiveEvents(); });
  onScopeDispose(() => {
    stopped = true;
    stopLiveEvents();
  });
  return { stopLiveEvents };
}
