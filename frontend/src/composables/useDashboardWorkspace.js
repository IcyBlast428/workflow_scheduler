import { reactive, watch, onScopeDispose } from 'vue';
import { api } from '../api.js';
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
    error: '',
    summary: {},
    cpu_timeline: {},
    cluster: null,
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
      const data = await api.dashboard({compact: true, resource_history: true});
      if (current !== serial) return;
      dashboard.loaded = true;
      markBackendHealthy();
      dashboard.summary = data.summary || {};
      dashboard.cpu_timeline = data.cpu_timeline || {};
      dashboard.cluster = data.cluster || null;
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
