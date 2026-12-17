import { computed, onScopeDispose, shallowRef, watch } from 'vue';
import { api } from '../api.js';

// Keep each encoded request within the Web server's request-line limit.
function batches(ids) {
  const result = [];
  let size = 0;
  for (const id of ids) {
    if (!id) continue;
    const bytes = new URLSearchParams({ 'ids[]': id }).toString().length + 1;
    if (bytes > 3500) continue;
    if (!size || size + bytes > 3500) {
      result.push([]);
      size = 0;
    }
    result.at(-1).push(id);
    size += bytes;
  }
  return result;
}

export function useTaskRecent(props) {
  const enabled = computed(() => props.view === 'list' && props.columns.includes('recent'));
  const results = shallowRef(new Map());
  const page = computed(() => enabled.value ? JSON.stringify(props.rows.map(row => row.id)) : '');
  let timer, request, lastRead = 0;
  function cancel() {
    clearTimeout(timer);
    request?.abort();
    request = null;
  }
  function schedule(rows) {
    if (!enabled.value || !rows.length || request) return;
    clearTimeout(timer);
    timer = setTimeout(async () => {
      if (document.hidden) return;
      const controller = new AbortController();
      request = controller;
      lastRead = Date.now();
      const next = new Map();
      for (const ids of batches(rows.map(row => row.id))) {
        try {
          const data = await api.taskRecentResults(ids, controller.signal);
          if (controller.signal.aborted) return;
          for (const task of data.tasks) {
            if (ids.includes(task.pid) && Array.isArray(task.records)) next.set(task.pid, task.records.slice(0, 10));
          }
        } catch {
          if (controller.signal.aborted) return;
          break;
        }
      }
      for (const row of rows) {
        if (!next.has(row.id)) next.set(row.id, null);
      }
      results.value = next;
      request = null;
      if (rows !== props.rows) schedule(props.rows);
    }, Math.max(100, lastRead + 10000 - Date.now()));
  }
  // Follow successful list reads only. Coalesce rapid updates and cancel obsolete pages.
  watch([page, () => props.rows], ([key, rows], [previous]) => {
    if (key !== previous) {
      cancel();
      results.value = new Map();
      lastRead = 0;
    }
    schedule(rows);
  }, { immediate: true });
  onScopeDispose(cancel);
  return { enabled, results };
}
