import assert from 'node:assert/strict';
import { readFile, writeFile, unlink } from 'node:fs/promises';
import { effectScope, ref, nextTick } from 'vue';
import { MAX_BATCH } from '../src/taskBatch.js';

const modulePath = new URL(`.task-refresh-${process.pid}.mjs`, import.meta.url);
const mockPath = new URL(
  `.task-refresh-api-${process.pid}.mjs`,
  import.meta.url,
);
await writeFile(
  mockPath,
  `export const requests=[], groups=[], batches=[];
const capture = queue => params => new Promise((resolve,reject) => queue.push({params,resolve,reject}));
export const api={taskState:capture(requests), groups:capture(groups), batch:capture(batches)};`,
);
await writeFile(
  modulePath,
  (
    await readFile(
      new URL('../src/composables/useTaskWorkspace.js', import.meta.url),
      'utf8',
    )
  )
    .replace("'../api.js'", JSON.stringify(mockPath.href))
    .replace("'../taskBatch.js'", "'../src/taskBatch.js'")
    .replace(
      "'../workspacePreferences.js'",
      "'../src/workspacePreferences.js'",
    ),
);
const storage = new Map();
globalThis.localStorage = { getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value) };
const scope = effectScope();
try {
  const { useTaskWorkspace } = await import(modulePath.href);
  const { requests, groups, batches } = await import(mockPath.href);
  const identity = ref('admin');
  const toasts = [];
  const workspace = scope.run(() =>
    useTaskWorkspace(() => identity.value, {
      markBackendHealthy() {},
      handleRequestFailure: async (error, { state }) => {
        state.error = error.message;
      },
      requestConfirm() { assert.fail('Stale batch preview must not open confirmation'); },
      pushToast(...args) { toasts.push(args); },
    }),
  );
  // The foreground result becomes stale while a live update is still in flight.
  const initial = workspace.loadTasks();
  const background = workspace.loadTasks(false, { silent: true });
  requests[0].resolve({ items: [{ id: 'old' }], total: 1 });
  await initial;
  assert.equal(workspace.tasks.loading, true);
  requests[1].resolve({ items: [{ id: 'new' }], total: 1 });
  await background;
  assert.equal(
    workspace.tasks.loading,
    false,
    'A silent refresh must complete the superseded foreground spinner',
  );
  assert.equal(workspace.tasks.items[0].id, 'new');
  assert.equal(workspace.tasks.loaded, true);

  const older = workspace.loadTasks();
  const newest = workspace.loadTasks(false, { silent: true });
  requests[3].reject(new Error('Refresh failed'));
  await newest;
  assert.equal(workspace.tasks.loading, false);
  requests[2].resolve({ items: [{ id: 'stale' }] });
  await older;
  assert.equal(
    workspace.tasks.items[0].id,
    'new',
    'A stale result must not replace retained rows',
  );
  assert.equal(workspace.tasks.error, 'Refresh failed');

  const outgoing = workspace.loadTasks();
  identity.value = 'viewer';
  await nextTick();
  assert.equal(workspace.tasks.loading, false);
  assert.equal(workspace.tasks.loaded, false, 'A different account must start with an unloaded workspace');
  requests[4].resolve({ items: [{ id: 'admin-only' }] });
  await outgoing;
  assert.deepEqual(workspace.tasks.items, []);
  workspace.toggleSelected('page-one');
  workspace.tasks.draft.taskname = 'draft';
  const backgroundSearch = workspace.loadTasks(false, {silent: true});
  assert.equal(workspace.tasks.params.taskname, '');
  requests[5].resolve({items: [], total: 0});
  await backgroundSearch;
  workspace.setTaskPage(2);
  requests[6].resolve({items: [], total: 0});
  await nextTick();
  assert.deepEqual(workspace.selectedTasks.value, ['page-one']);
  const applied = workspace.searchTasks();
  assert.equal(workspace.tasks.params.taskname, 'draft');
  assert.equal(workspace.tasks.params.currentPage, 1);
  assert.deepEqual(workspace.selectedTasks.value, []);
  requests[7].resolve({items: [], total: 0});
  await applied;
  const { tasks, selectedTasks } = workspace;
  async function complete(operation, id = 'match', total = 1) {
    requests.at(-1).resolve({ items: [{ id }], total });
    await operation;
  }

  // Quick filters apply just one field. Even a newer draft in a removed field survives.
  await complete(workspace.setTaskPage(2), 'second', 14);
  workspace.toggleSelected('second');
  tasks.draft.taskname = 'new draft';
  tasks.draft.owner = 'unsubmitted';
  const status = workspace.applyTaskFilter('status', 'failed');
  const query = requests.at(-1).params;
  assert.equal(query.currentPage, 1);
  assert.equal(query.taskname, 'draft');
  assert.equal(query.owner, '');
  assert.equal(query.status, 'failed');
  assert.equal(tasks.draft.status, 'failed');
  assert.deepEqual(selectedTasks.value, []);
  await complete(status);
  await complete(workspace.applyTaskFilter('taskgroup', 'reports'));
  assert.equal(requests.at(-1).params.taskgroup, 'reports');
  assert.equal(requests.at(-1).params.owner, '');
  await complete(workspace.applyTaskFilter('taskname', ''));
  assert.equal(tasks.params.taskname, '');
  assert.equal(tasks.draft.taskname, 'new draft');
  assert.equal(tasks.draft.owner, 'unsubmitted');
  tasks.draft.tag = 'typed tag';
  await complete(workspace.applyTaskFilter('tag', 'clicked tag'));
  assert.equal(requests.at(-1).params.tag, 'clicked tag');
  assert.equal(tasks.draft.tag, 'typed tag');
  tasks.draft.tag = '';
  const changed = workspace.applyTaskFilter('taskgroup', '');
  requests.at(-1).reject(new Error('Cannot load group'));
  await changed;
  assert.equal(tasks.error, 'Cannot load group');
  assert.deepEqual(tasks.items, []);
  assert.equal(tasks.total, 0);
  assert.equal(tasks.loaded, false);
  await complete(workspace.searchTasks());
  assert.equal(requests.at(-1).params.owner, 'unsubmitted');

  // Twelve favorites, eleven matching the current search, then only ten.
  const beforeFavorites = requests.length;
  for (let i = 0; i < 12; i++) workspace.toggleFavorite('fav-' + i);
  assert.equal(requests.length, beforeFavorites);
  await complete(workspace.setFavoritesOnly(true), 'fav-0', 11);
  await complete(workspace.setTaskPage(2), 'fav-10', 11);
  workspace.toggleSelected('fav-10');
  const removal = workspace.toggleFavorite('fav-10');
  assert.equal(requests.at(-1).params.ids.length, 11);
  assert.deepEqual(selectedTasks.value, []);
  requests.at(-1).resolve({ items: [], total: 10 });
  await nextTick();
  assert.equal(requests.at(-1).params.currentPage, 1);
  await complete(removal, 'fav-0', 10);
  assert.equal(tasks.items[0].id, 'fav-0');
  assert.equal(tasks.loading, false);
  // If there are only ten favorites left, skip the known-empty second page.
  await complete(workspace.setTaskPage(2), 'fav-11', 11);
  const last = workspace.toggleFavorite('fav-11');
  assert.equal(requests.at(-1).params.currentPage, 1);
  await complete(last, 'fav-0', 10);

  // Overview is transient, including quick status changes and reset.
  tasks.draft.tag = 'unsaved tag';
  assert.equal(workspace.setTaskOverview('invalid'), true);
  assert.equal(workspace.onlyFavorites.value, false);
  assert.equal(tasks.params.taskname, '');
  const quick = workspace.applyTaskFilter('status', 'active');
  assert.equal(tasks.overview, 'active');
  assert.equal(workspace.setTaskOverview('active'), false);
  await complete(quick);
  await complete(workspace.resetTaskFilters());
  assert.equal(tasks.overview, 'all');
  const saved = JSON.parse(storage.get('wfs:tasks:viewer'));
  assert.equal(saved.filters.status, 'failed');
  assert.equal(saved.filters.taskname, 'new draft');
  assert.equal(saved.onlyFavorites, true);
  workspace.setTaskOverview('');
  assert.equal(tasks.overview, '');
  assert.equal(tasks.params.status, 'failed');
  assert.equal(tasks.params.tag, '');
  assert.equal(tasks.draft.tag, 'unsaved tag');
  assert.equal(workspace.onlyFavorites.value, true);
  workspace.favorites.value = ['last'];
  const beforeEmpty = requests.length;
  await workspace.toggleFavorite('last');
  assert.equal(requests.length, beforeEmpty, 'An empty favorites list must never request all tasks');
  assert.equal(tasks.total, 0);
  assert.equal(tasks.loaded, true);
  await complete(workspace.applyTaskFilter('onlyFavorites', false));

  // All manual selection changes use one cap, while a filter change cancels a busy preview.
  const ids = Array.from({length: MAX_BATCH}, (_, i) => 'id-' + i);
  assert.equal(workspace.setSelectedTasks([...ids, ids[0]]), true);
  assert.deepEqual(selectedTasks.value, ids);
  assert.equal(workspace.toggleSelected('extra'), false);
  assert.equal(toasts.at(-1)[0], 'error');
  assert.deepEqual(selectedTasks.value, ids);
  workspace.setSelectedTasks(['match']);
  const preview = workspace.batchTaskAction('pause');
  assert.equal(workspace.batchBusy.value, true);
  assert.equal(workspace.setSelectedTasks([]), false);
  assert.equal(workspace.toggleSelected('extra'), false);
  assert.deepEqual(selectedTasks.value, ['match']);
  await complete(workspace.applyTaskFilter('status', ''));
  batches[0].resolve({preview: [{pid: 'match', version: 1}]});
  await preview;
  assert.equal(workspace.batchBusy.value, false);
  assert.deepEqual(selectedTasks.value, []);
  assert.deepEqual(workspace.batchFailures.value, []);

  const stale = workspace.loadGroups();
  const recent = workspace.loadGroups();
  groups[1].resolve(['new']);
  await recent;
  groups[0].resolve(['old']);
  await stale;
  assert.deepEqual(tasks.groups, ['new']);
  const outgoingGroups = workspace.loadGroups();
  identity.value = 'other';
  await nextTick();
  groups[2].resolve(['private']);
  await outgoingGroups;
  assert.deepEqual(tasks.groups, []);
  assert.equal(tasks.params.taskname, '');
  console.log('Task refresh, filter drafts, favorites, selection limits and account isolation passed.');
} finally {
  scope.stop();
  await Promise.all([unlink(modulePath), unlink(mockPath)]);
}
