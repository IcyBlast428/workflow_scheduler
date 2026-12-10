import { api } from '../api.js';
import { reactive, ref, watch, onScopeDispose } from 'vue';
import { readPreference, writePreference } from '../workspacePreferences.js';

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
  ['failed', 'failed'],
  ['invalid', 'invalid'],
]);

export function useTaskWorkspace(
  identity,
  { markBackendHealthy, handleRequestFailure, requestConfirm, pushToast },
) {
  let taskRequestSerial = 0;
  let overview = '';
  let savedList = null;
  onScopeDispose(() => {
    taskRequestSerial++;
  });
  const tasks = reactive({
    loading: false,
    loaded: false,
    error: '',
    items: [],
    placementNodes: null,
    placementEdits: Object.create(null),
    total: 0,
    groups: [],
    params: defaults(),
    draft: {},
  });
  const favorites = ref([]),
    onlyFavorites = ref(false),
    selectedTasks = ref([]),
    batchBusy = ref(false);
  const filterKeys = ['taskid', 'taskname', 'taskgroup', 'status', 'owner', 'tag'];
  function syncDraft() {
    for (const key of filterKeys) tasks.draft[key] = tasks.params[key];
  }
  // 收藏、筛选与勾选状态按用户隔离；切换账号时也会使旧请求序号失效。
  const key = () => `wfs:tasks:${identity() || 'anonymous'}`;
  watch(
    identity,
    () => {
      taskRequestSerial++;
      overview = '';
      savedList = null;
      tasks.loading = false;
      tasks.loaded = false;
      tasks.items = [];
      tasks.placementNodes = null;
      tasks.placementEdits = Object.create(null);
      tasks.total = 0;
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
    { immediate: true },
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
    if (next === overview) return false;
    if (next) {
      savedList ??= { params: { ...tasks.params }, onlyFavorites: onlyFavorites.value };
      Object.assign(tasks.params, defaults(), {
        pagesize: savedList.params.pagesize,
        status: overviewFilters.get(next),
      });
      onlyFavorites.value = false;
    } else {
      Object.assign(tasks.params, savedList.params);
      onlyFavorites.value = savedList.onlyFavorites;
      savedList = null;
    }
    overview = next;
    syncDraft();
    taskRequestSerial++;
    tasks.loading = false;
    tasks.loaded = false;
    tasks.error = '';
    tasks.items = [];
    tasks.total = 0;
    selectedTasks.value = [];
    return true;
  }
  function toggleFavorite(id) {
    favorites.value = favorites.value.includes(id)
      ? favorites.value.filter((value) => value !== id)
      : [...favorites.value, id];
    saveFilters();
  }
  function toggleSelected(id) {
    selectedTasks.value = selectedTasks.value.includes(id)
      ? selectedTasks.value.filter((value) => value !== id)
      : [...selectedTasks.value, id];
  }
  async function loadGroups() {
    try {
      tasks.groups = await api.groups();
      markBackendHealthy();
    } catch (error) {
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
    tasks.error = '';
    try {
      saveFilters();
      if (onlyFavorites.value && !favorites.value.length) {
        tasks.items = [];
        tasks.total = 0;
        tasks.loaded = true;
        return;
      }
      const data = await api.taskState({
        ...tasks.params,
        ids: onlyFavorites.value ? favorites.value : [],
      });
      if (serial !== taskRequestSerial) return;
      markBackendHealthy();
      tasks.loaded = true;
      tasks.items = data.items || [];
      tasks.placementNodes = data.placement_nodes ?? null;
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

  async function savePlacement(task, nodes) {
    const edits = tasks.placementEdits;
    const pid = task.id;
    if (edits[pid]) {
      edits[pid].nodes = nodes;
      return;
    }
    edits[pid] = { nodes };
    let revision = task.placement.revision;
    try {
      // Send one write per task at a time, including the latest choices made
      // while that write was in flight. The next write uses its confirmed revision.
      while (edits === tasks.placementEdits) {
        const sent = [...edits[pid].nodes];
        const placement = await api.setTaskPlacement(pid, sent, revision);
        if (edits !== tasks.placementEdits) return;
        revision = placement.revision;
        const row = tasks.items.find(item => item.id === pid);
        if (row && row.placement?.revision <= revision) row.placement = placement;
        const desired = edits[pid].nodes;
        if (sent.length === desired.length && sent.every(name => desired.includes(name))) break;
      }
    } catch (error) {
      if (edits === tasks.placementEdits)
        await handleRequestFailure(error, {toastTitle: '节点分配未保存'});
    } finally {
      delete edits[pid];
      if (edits === tasks.placementEdits) await loadTasks(false, {silent: true});
    }
  }

  function searchTasks(favoritesOnly = onlyFavorites.value) {
    if (favoritesOnly !== onlyFavorites.value ||
        filterKeys.some(key => tasks.draft[key] !== tasks.params[key])) {
      selectedTasks.value = [];
    }
    onlyFavorites.value = favoritesOnly;
    Object.assign(tasks.params, tasks.draft);
    return loadTasks(true);
  }

  function resetTaskFilters() {
    for (const key of filterKeys) tasks.draft[key] = '';
    return searchTasks(false);
  }

  function setFavoritesOnly(value) {
    if (value !== onlyFavorites.value) {
      selectedTasks.value = [];
      onlyFavorites.value = value;
    }
    return loadTasks(true);
  }

  function setTaskPage(page) {
    tasks.params.currentPage = page;
    loadTasks();
  }

  function setTaskPageSize(size) {
    tasks.params.pagesize = size;
    tasks.params.currentPage = 1;
    loadTasks();
  }

  async function batchTaskAction(action) {
    if (batchBusy.value) return;
    batchBusy.value = true;
    try {
      const ids = [...selectedTasks.value];
      const { preview } = await api.batch({ ids, action, preview: true });
      const label = action === 'pause' ? '暂停调度' : '启用调度';
      const confirmed = await requestConfirm({
        title: `批量${label}`,
        message: `将对 ${preview.length} 个任务${label}。`,
        details: [
          ...preview.map(
            (item) => `${item.name} (${item.pid}) · 活动 ${item.active}`,
          ),
          '正在执行的实例继续运行；本操作只改变后续调度。',
        ],
        confirmText: label,
        danger: true,
      });
      if (!confirmed) return;
      const data = await api.batch({
        ids,
        action,
        versions: Object.fromEntries(
          preview.map((item) => [item.pid, item.version]),
        ),
      });
      const failures = data.results.filter((item) => !item.ok);
      selectedTasks.value = failures.map((item) => item.pid);
      pushToast(
        failures.length ? 'error' : 'success',
        '批量操作结果',
        failures.length
          ? failures.map((item) => `${item.pid}：${item.message}`).join('；')
          : `${data.results.length} 个任务已${label}`,
      );
      await loadTasks();
    } catch (error) {
      await handleRequestFailure(error, { toastTitle: '批量操作失败' });
    } finally {
      batchBusy.value = false;
    }
  }
  return {
    loadTasks,
    loadGroups,
    resetTaskFilters,
    searchTasks,
    savePlacement,
    setFavoritesOnly,
    setTaskOverview,
    setTaskPage,
    setTaskPageSize,
    batchTaskAction,
    tasks,
    favorites,
    onlyFavorites,
    selectedTasks,
    batchBusy,
    toggleFavorite,
    toggleSelected,
  };
}
