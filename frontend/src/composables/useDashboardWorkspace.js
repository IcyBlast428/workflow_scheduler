import { reactive, watch, onScopeDispose } from 'vue';
import { api } from '../api.js';
import { displayDateTime } from '../timebase.js';
import {useRefreshLoop} from './useRefreshLoop.js';
export function useDashboardWorkspace({
  token,
  view,
  markBackendHealthy,
  handleRequestFailure,
}) {
  let serial = 0, pending = null;
  const initialState = () => ({
    loading: false,
    loaded: false,
    updatedAt: '',
    error: '',
    summary: {},
    insights: null,
    cpu_timeline: {},
  });
  const dashboard = reactive(initialState());
  function loadDashboard({silent = false} = {}) {
    if (!silent) dashboard.loading = true;
    if (pending) return pending;
    const request = fetchDashboard(silent);
    pending = request;
    function clear() {
      if (pending !== request) return;
      pending = null;
      dashboard.loading = false;
    }
    request.then(clear, clear);
    return request;
  }
  async function fetchDashboard(silent) {
    const current = ++serial;
    dashboard.error = '';
    try {
      const data = await api.dashboard({compact: true, resource_history: true, insights: true, overview: true});
      if (current !== serial) return;
      dashboard.loaded = true;
      dashboard.updatedAt = displayDateTime(data.insights?.as_of || new Date().toISOString());
      markBackendHealthy();
      dashboard.summary = data.summary || {};
      dashboard.insights = data.insights || null;
      dashboard.cpu_timeline = data.cpu_timeline || {};
      return true;
    } catch (error) {
      if (current !== serial) return;
      await handleRequestFailure(error, {
        state: dashboard,
        toastTitle: silent ? '' : '总览加载失败',
      });
      return false;
    }
  }

  useRefreshLoop({load:()=>loadDashboard({silent:dashboard.loaded}),
    enabled:()=>Boolean(token.value && view.value==='dashboard'),immediate:false});
  watch(token,()=>{serial++;pending=null;Object.assign(dashboard,initialState());});
  onScopeDispose(()=>{serial++;});
  return {dashboard,loadDashboard};
}
