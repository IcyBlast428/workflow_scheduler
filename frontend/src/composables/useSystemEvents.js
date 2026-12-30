import { onScopeDispose, reactive } from 'vue';
import { api } from '../api.js';
import { readEventFilter, validDay } from '../investigationRoutes.js';
import { recentDates } from '../timebase.js';

const empty = () => ({ systemids: '', kind: '', startDate: '', endDate: '' });

function validateDates({ startDate, endDate }) {
  if (!startDate && !endDate) return '';
  if (!validDay(startDate) || !validDay(endDate)) return '请同时填写有效的开始和结束日期。';
  return startDate > endDate ? '开始日期不能晚于结束日期。' : '';
}

export function useSystemEvents({ markBackendHealthy, handleRequestFailure, saveFilter, preferredPeriod, preferredSize }) {
  const state = reactive({
    ids: [], rows: [], total: 0, loading: false, hasMore: false, error: '', validation: '',
    draft: empty(), params: { ...empty(), currentPage: 1, pagesize: 10, period: null },
    get hasDraft() {
      return Object.keys(this.draft).some(key => this.draft[key] !== this.params[key]);
    },
  });
  let serial = 0, idSerial = 0, displayedQuery = '';
  onScopeDispose(() => { serial++; idSerial++; });

  function revert() {
    for (const key of Object.keys(state.draft)) state.draft[key] = state.params[key];
    state.validation = '';
  }
  function applySystemLogRoute(params) {
    const next = readEventFilter(params);
    if (!params.has('size')) next.pagesize = preferredSize.value;
    next.period = null;
    if (!params.has('start') && !params.has('end')) {
      const days = params.has('period') ? Number(params.get('period')) : preferredPeriod.value;
      if ([0, 1, 7, 30].includes(days)) {
        next.period = days;
        if (days) {
          const { start, end } = recentDates(days);
          next.startDate = start;
          next.endDate = end;
        }
      }
    }
    if (Object.keys(next).every(key => state.params[key] === next[key])) return false;
    Object.assign(state.params, next);
    revert();
    return true;
  }

  async function loadSystemLogs() {
    const request = ++serial;
    const { systemids, kind, startDate, endDate, currentPage, pagesize } = state.params;
    const query = {
      systemids, kind, currentPage, pagesize, include_manual: systemids ? 1 : undefined,
      datetimeval: startDate && endDate ? [startDate + ' 00:00:00', endDate + ' 23:59:59.999999'] : [],
    };
    // Never show another task's rows, or a previous page, under new filters.
    const key = JSON.stringify(query);
    if (displayedQuery !== key) {
      state.rows = [];
      state.hasMore = false;
      state.total = 0;
    }
    state.error = validateDates(state.params);
    state.loading = !state.error;
    if (!state.loading) return;
    try {
      const data = await api.systemLogs(query);
      if (request !== serial) return;
      markBackendHealthy();
      displayedQuery = key;
      state.rows = data.data || [];
      state.total = data.total || 0;
      state.hasMore = Boolean(data.has_more);
    } catch (error) {
      if (request !== serial) return;
      if (['HTTP_401', 'HTTP_403', 50008].includes(error.code)) state.rows = [];
      await handleRequestFailure(error, { state });
    } finally {
      if (request === serial) state.loading = false;
    }
  }

  async function loadSystemIds() {
    const request = ++idSerial;
    try {
      const ids = await api.systemIds();
      if (request !== idSerial) return;
      state.ids = ids;
      markBackendHealthy();
    } catch (error) {
      if (request !== idSerial) return;
      state.ids = [];
      await handleRequestFailure(error, { toastTitle: '任务列表暂不可用，可手工填写任务 ID' });
    }
  }

  function changePage(page, size = state.params.pagesize) {
    state.params.currentPage = page;
    state.params.pagesize = size;
    saveFilter(state.params);
    return loadSystemLogs();
  }
  function search(days) {
    state.validation = validateDates(state.draft);
    if (state.validation) return;
    if (days !== undefined) {
      preferredPeriod.value = days;
      state.params.period = days;
    } else if (state.draft.startDate !== state.params.startDate || state.draft.endDate !== state.params.endDate) {
      state.params.period = state.draft.startDate || state.draft.endDate ? null : 0;
    }
    Object.assign(state.params, state.draft);
    return changePage(1);
  }
  function reset() {
    Object.assign(state.draft, empty());
    return search(0);
  }
  function setSystemLogPageSize(size) {
    preferredSize.value = size;
    return changePage(1, size);
  }

  return {
    systemLogs: state, applySystemLogRoute, loadSystemLogs, loadSystemIds,
    searchSystemLogs: search, resetSystemLogFilters: reset, revertSystemDraft: revert,
    setSystemLogPage: changePage, setSystemLogPageSize,
  };
}
