import { api } from '../api.js';
import { reactive, ref, watch, onScopeDispose } from 'vue';
import { readPreference, writePreference } from '../workspacePreferences.js';
import { useTaskBatch, MAX_BATCH } from '../taskBatch.js';

const defaults = () => ({
  currentPage: 1,
  pagesize: 10,
  taskid: '',
  taskname: '',
  taskgroup: '',
  status: '',
  owner: '',
  tag: '',
});
const overviewFilters = new Map([
  ['all', ''],
  ['active', 'active'],
  ['enabled', 'enabled'],
  ['failed', 'failed'],
  ['streak', 'streak'],
  ['paused', 'paused'],
  ['invalid', 'invalid'],
]);

export function useTaskWorkspace(
  identity,
  { markBackendHealthy, handleRequestFailure, requestConfirm, pushToast },
) {
  let taskRequestSerial = 0;
  let groupRequestSerial = 0;
  let displayedQuery = '';
  let savedList = null;
  onScopeDispose(() => {
    taskRequestSerial++;
    groupRequestSerial++;
  });
  const tasks = reactive({
    loading: false,
    loaded: false,
    error: '',
    items: [],
    total: 0,
    groups: [],
    overview: '',
    params: defaults(),
    draft: {},
  });
  const favorites = ref([]),
    onlyFavorites = ref(false),
    selectedTasks = ref([]);
  const { batchTaskAction, batchBusy, batchFailures } = useTaskBatch({
    identity, selectedTasks, api, requestConfirm, pushToast, handleRequestFailure, loadTasks,
  });
  const filterKeys = ['taskid', 'taskname', 'taskgroup', 'status', 'owner', 'tag'];
  function syncDraft() {
    for (const key of filterKeys) tasks.draft[key] = tasks.params[key];
  }
  function clearResults() {
    displayedQuery = '';
    tasks.loaded = false;
    tasks.items = [];
    tasks.total = 0;
  }
  // 收藏、筛选与勾选状态按用户隔离；切换账号时也会使旧请求序号失效。
  const key = () => `wfs:tasks:${identity() || 'anonymous'}`;
  watch(
    identity,
    () => {
      taskRequestSerial++;
      groupRequestSerial++;
      tasks.overview = '';
      savedList = null;
      tasks.loading = false;
      tasks.error = '';
      tasks.groups = [];
      clearResults();
      const saved = readPreference(key(), {});
      Object.assign(tasks.params, defaults());
      for (const field of Object.keys(tasks.params))
        if (['string', 'number'].includes(typeof saved.filters?.[field]))
          tasks.params[field] = saved.filters[field];
      tasks.params.currentPage = 1;
      syncDraft();
      favorites.value = Array.isArray(saved.favorites)
        ? saved.favorites.filter((id) => typeof id === 'string')
        : [];
      onlyFavorites.value = Boolean(saved.onlyFavorites);
      selectedTasks.value = [];
    },
    { immediate: true, flush: 'sync' },
  );
  function saveFilters() {
    const list = savedList || { params: tasks.params, onlyFavorites: onlyFavorites.value };
    writePreference(key(), {
      filters: { ...list.params, currentPage: 1 },
      favorites: favorites.value,
      onlyFavorites: list.onlyFavorites,
    });
  }

  function setTaskOverview(value) {
    const next = overviewFilters.has(value) ? value : '';
    if (next === tasks.overview) return false;
    if (next) {
      savedList ??= { params: { ...tasks.params }, draft: { ...tasks.draft }, onlyFavorites: onlyFavorites.value };
      Object.assign(tasks.params, defaults(), {
        pagesize: savedList.params.pagesize,
        status: overviewFilters.get(next),
      });
      syncDraft();
      onlyFavorites.value = false;
    } else {
      Object.assign(tasks.params, savedList.params);
      Object.assign(tasks.draft, savedList.draft);
      onlyFavorites.value = savedList.onlyFavorites;
      savedList = null;
    }
    tasks.overview = next;
    taskRequestSerial++;
    tasks.loading = false;
    tasks.error = '';
    clearResults();
    selectedTasks.value = [];
    return true;
  }
  function toggleFavorite(id) {
    favorites.value = favorites.value.includes(id)
      ? favorites.value.filter((value) => value !== id)
      : [...favorites.value, id];
    if (onlyFavorites.value) {
      selectedTasks.value = [];
      const lastPossiblePage = Math.max(1, Math.ceil(favorites.value.length / tasks.params.pagesize));
      tasks.params.currentPage = Math.min(tasks.params.currentPage, lastPossiblePage);
      return loadTasks();
    }
    saveFilters();
  }
  function setSelectedTasks(ids = []) {
    if (batchBusy.value) return false;
    const unique = [...new Set(ids)];
    if (unique.length > MAX_BATCH) {
      pushToast('error', '选择任务过多', `一次最多选择 ${MAX_BATCH} 个任务。`);
      return false;
    }
    selectedTasks.value = unique;
    return true;
  }
  function toggleSelected(id) {
    return setSelectedTasks(selectedTasks.value.includes(id)
      ? selectedTasks.value.filter((value) => value !== id)
      : [...selectedTasks.value, id]);
  }
  async function loadGroups() {
    const serial = ++groupRequestSerial;
    try {
      const groups = await api.groups();
      if (serial !== groupRequestSerial) return;
      tasks.groups = groups;
      markBackendHealthy();
    } catch (error) {
      if (serial === groupRequestSerial)
        await handleRequestFailure(error, { toastTitle: '分组加载失败' });
    }
  }

  // 静默读取保留当前列表，不切换整页加载状态；序号保证旧响应不能覆盖新筛选。
  async function loadTasks(resetPage = false, options = {}) {
    const serial = ++taskRequestSerial;
    if (resetPage) {
      tasks.params.currentPage = 1;
    }
    if (!options.silent) {
      tasks.loading = true;
    }
    const params = { ...tasks.params, ids: onlyFavorites.value ? favorites.value : [] };
    const query = JSON.stringify(params);
    // 仅相同查询的刷新可保留上次结果，筛选或翻页失败时不能显示旧行。
    if (query !== displayedQuery) clearResults();
    tasks.error = '';
    try {
      saveFilters();
      if (onlyFavorites.value && !favorites.value.length) {
        clearResults();
        tasks.params.currentPage = 1;
        tasks.loaded = true;
        return;
      }
      const data = await api.taskState(params);
      if (serial !== taskRequestSerial) return;
      markBackendHealthy();
      // 收藏移除或实时状态变化后，原来的最后一页可能已经不存在。
      const lastPage = Math.max(1, Math.ceil(data.total / params.pagesize));
      if (params.currentPage > lastPage) {
        tasks.params.currentPage = lastPage;
        if (data.total) return loadTasks(false, options);
      }
      displayedQuery = query;
      tasks.loaded = true;
      tasks.items = data.items || [];
      tasks.total = data.total || 0;
    } catch (error) {
      if (serial === taskRequestSerial)
        await handleRequestFailure(error, { state: tasks });
    } finally {
      // The latest response also owns completion of a foreground load it superseded.
      if (serial === taskRequestSerial) {
        tasks.loading = false;
      }
    }
  }

  function refreshFilters(changed) {
    if (changed) {
      selectedTasks.value = [];
      if (tasks.overview) tasks.overview = tasks.params.status || 'all';
    }
    return loadTasks(true);
  }

  function applyTaskFilter(field, value) {
    if (field === 'onlyFavorites') return setFavoritesOnly(Boolean(value));
    if (!filterKeys.includes(field)) return;
    const previous = tasks.params[field];
    if (previous === value) return;
    // 点击标签或移除条件时，保留同一输入框内仍未提交的新文本。
    if (tasks.draft[field] === previous || field === 'status' || field === 'taskgroup') {
      tasks.draft[field] = value;
    }
    tasks.params[field] = value;
    return refreshFilters(true);
  }

  function searchTasks(favoritesOnly = onlyFavorites.value) {
    const changed = favoritesOnly !== onlyFavorites.value ||
      filterKeys.some(key => tasks.draft[key] !== tasks.params[key]);
    onlyFavorites.value = favoritesOnly;
    Object.assign(tasks.params, tasks.draft);
    return refreshFilters(changed);
  }

  function resetTaskFilters() {
    for (const key of filterKeys) tasks.draft[key] = '';
    return searchTasks(false);
  }

  function setFavoritesOnly(value) {
    const changed = value !== onlyFavorites.value;
    onlyFavorites.value = value;
    return refreshFilters(changed);
  }

  function setTaskPage(page) {
    tasks.params.currentPage = page;
    return loadTasks();
  }

  function setTaskPageSize(size) {
    tasks.params.pagesize = size;
    return loadTasks(true);
  }
  return {
    loadTasks,
    loadGroups,
    resetTaskFilters,
    searchTasks,
    applyTaskFilter,
    setFavoritesOnly,
    setTaskOverview,
    setTaskPage,
    setTaskPageSize,
    batchTaskAction,
    tasks,
    favorites,
    onlyFavorites,
    selectedTasks,
    setSelectedTasks,
    batchBusy,
    batchFailures,
    toggleFavorite,
    toggleSelected,
  };
}
