import assert from 'node:assert/strict';
import { readFile, writeFile, unlink } from 'node:fs/promises';
import { parse, compileScript, compileTemplate } from '@vue/compiler-sfc';
import { createSSRApp, createRenderer, nextTick, reactive } from 'vue';
import { renderToString } from '@vue/server-renderer';

const temporary = [];
async function moduleFile(name, source) {
  const path = new URL(`.panels-${process.pid}-${name}.mjs`, import.meta.url);
  temporary.push(path);
  await writeFile(path, source);
  return path;
}
try {
  const mockPath = await moduleFile('api', `
    export const requests=[];
    const request=(kind)=>new Promise((resolve,reject)=>requests.push({kind,resolve,reject}));
    export const matrixRequests=[];
    export const api={operationalPolicy:request,notificationQueue:()=>request('notifications'),backupStatus:()=>request('backup'),recentExecutionMatrix:async limit=>{matrixRequests.push(limit);return {limit,tasks:[]};},gitlabState:()=>request('gitlab-state'),gitlabTasks:()=>request('gitlab-tasks')};
  `);
  async function component(name) {
    const { descriptor } = parse(await readFile(new URL(`../src/components/${name}.vue`, import.meta.url), 'utf8'));
    const script = compileScript(descriptor, { id: name });
    const source = script.content
      .replace("import AiAnalysis from './AiAnalysis.vue';", 'const AiAnalysis = {render:()=>null};')
      .replace("import MatrixTooltip from './MatrixTooltip.vue';", 'const MatrixTooltip = {render:()=>null};')
      .replace(/import (ActionIcon|GitlabCodeReview|GitlabBindings|ReviewPager|NotificationReview) from '\.\/\1\.vue';/g, 'const $1 = {render:()=>null};')
      .replace("'../recentMatrixData.js'", "'../src/recentMatrixData.js'")
      .replace("'../api'", JSON.stringify(mockPath.href))
      .replace("'../composables/useRefreshLoop.js'", "'../src/composables/useRefreshLoop.js'")
      .replace("'../workspacePreferences.js'", "'../src/workspacePreferences.js'")
      .replace("'../executionLabels'", "'../src/executionLabels.js'")
      .replace("'../timebase.js'", "'../src/timebase.js'")
      .replace("'../composables/useUnsavedChanges'", "'../src/composables/useUnsavedChanges.js'");
    const scriptPath = await moduleFile(name, source);
    const template = compileTemplate({ source: descriptor.template.content, filename: `${name}.vue`, id: name,
      compilerOptions: { bindingMetadata: script.bindings } });
    assert.deepEqual(template.errors, []);
    const templatePath = await moduleFile(`${name}-render`, template.code);
    const result = (await import(scriptPath.href)).default;
    result.render = (await import(templatePath.href)).render;
    return result;
  }
  const Workbench = await component('OperationalWorkbench');
  const { requests } = await import(mockPath.href);
  async function setup(section) {
    let state;
    const props = { section };
    await renderToString(createSSRApp({ setup() {
      state = Workbench.setup(props, { expose() {} });
      return () => null;
    } }));
    return { state, props };
  }
  const settle = async () => { await Promise.resolve(); await Promise.resolve(); };
  const runtime = await setup('runtime');
  assert.deepEqual(requests.map(r => r.kind), ['groups', 'notifications']);
  requests.shift().resolve({ revision: 1, quotas: { daily: 2 } });
  requests.shift().resolve([{ id: 1, status: 'unknown' }]);
  await settle();
  assert.equal(runtime.state.error.value, '');
  assert.equal(runtime.state.loaded.value, true);
  assert.deepEqual(runtime.state.quotas.value, [{ group: 'daily', limit: 2 }]);
  assert.deepEqual(runtime.state.notifications.items, [{ id: 1, status: 'unknown' }], 'Unknown delivery must not default to confirmed');

  const release = await setup('release');
  assert.deepEqual(requests.map(r => r.kind), ['release']);
  requests.shift().resolve({ revision: 1 }); // older/missing optional branch list
  await settle();
  assert.equal(release.state.error.value, '');
  assert.equal(release.state.branches.value, '*');
  assert.equal(release.state.loaded.value, true);
  const stale = release.state.load();
  const old = requests.shift();
  release.props.section = 'runtime';
  const current = release.state.load();
  requests.shift().resolve({ quotas: { current: 3 } });
  await current;
  old.reject(new Error('stale release failure'));
  await stale;
  assert.equal(release.state.error.value, '');
  assert.deepEqual(release.state.quotas.value, [{ group: 'current', limit: 3 }]);

  release.state.quotas.value[0].limit = 7;
  release.props.section = 'release';
  const readRelease = release.state.load();
  requests.shift().resolve({ revision: 2, branches: ['main'] });
  await readRelease;
  release.state.branches.value = 'production';
  release.props.section = 'runtime';
  await release.state.load();
  assert.equal(release.state.quotas.value[0].limit, 7, 'Retain an edited quota across sections');
  release.props.section = 'release';
  await release.state.load();
  assert.equal(release.state.branches.value, 'production', 'Retain the release draft independently');
  assert.equal(requests.length, 0);

  const storage = await setup('storage');
  assert.deepEqual(requests.map(r => r.kind), ['backup']);
  requests.shift().resolve({ backup: { path: 'archive.zip' } });
  await settle();
  assert.equal(storage.state.backup.value.backup.path, 'archive.zip');
  const Updates = await component('GitlabUpdates');
  const taskItems = [
    { id: 'new', pid: 'new', kind: 'new', task_name: '新任务' },
    { id: 'update', pid: 'update', kind: 'update', task_name: '已有任务' },
    { id: 'delete', pid: 'delete', kind: 'delete', task_name: '删除任务' },
    { id: 'recover', pid: 'recover', kind: 'recover', task_name: '恢复任务' },
  ];
  let updates;
  const updateHtml = await renderToString(createSSRApp({ ...Updates, async setup(props, context) {
    updates = Updates.setup(props, context);
    const refresh = updates.refresh();
    assert.deepEqual(requests.map(r => r.kind), ['gitlab-state', 'gitlab-tasks']);
    requests.shift().resolve({ enabled: true, pending_merge: 0, pending_release: 0, count: 0, items: [], warnings: ['未设置平台部署基线'], checked_at: 1.123456789 });
    requests.shift().resolve({ enabled: true, complete: true, items: taskItems });
    await refresh;
    return updates;
  } }));
  assert.ok(!updateHtml.includes('版本差异 0'));
  assert.ok(updateHtml.includes('待审查任务'));
  assert.ok(updateHtml.includes('暂无版本差异'));
  assert.match(updateHtml, /1970-01-01 08:00:01(?![.\d])/);
  assert.ok(!updateHtml.includes('前往任务列表'));
  for (const [name, label, action] of [
    ['新任务', '待发布', '审查并发布'],
    ['已有任务', '待更新', '审查并发布'],
    ['删除任务', '待删除', '查看删除变更'],
    ['恢复任务', '待恢复', '恢复原任务'],
  ]) {
    const row = updateHtml.split('class="gitlab-task-row"').find(item => item.includes(`<h4>${name}</h4>`));
    assert.ok(row.includes(label) && row.includes(action), name);
  }
  const failedTasks = updates.refresh();
  requests.shift().resolve({ ...updates.state.value, checked_at: 2 });
  requests.shift().reject(new Error('任务扫描读取失败'));
  await failedTasks;
  assert.equal(updates.state.value.checked_at, 2);
  assert.equal(updates.taskError.value, '任务扫描读取失败');
  const scopedHtml = await renderToString(createSSRApp({ ...Updates, async setup(props, context) {
    const scoped = Updates.setup(props, context);
    const refresh = scoped.refresh();
    assert.deepEqual(requests.map(r => r.kind), ['gitlab-tasks']);
    requests.shift().resolve({ enabled: true, complete: true, items: taskItems });
    await refresh;
    return scoped;
  } }, { canConfigure: false }));
  assert.ok(scopedHtml.includes('仅管理员可恢复'));
  assert.ok(!scopedHtml.includes('恢复原任务'));
  assert.ok(!scopedHtml.includes('立即检查'));
  const Recent = await component('RecentExecutionMatrix');
  const { matrixRequests } = await import(mockPath.href);
  const originalGlobals = Object.fromEntries(['window', 'document', 'localStorage'].map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  const apps = [];
  try {
    const saved = new Map();
    globalThis.window = new EventTarget();
    globalThis.document = Object.assign(new EventTarget(), { hidden: false, visibilityState: 'visible' });
    globalThis.localStorage = { getItem: key => saved.get(key), setItem: (key, value) => saved.set(key, value) };
    const renderer = createRenderer({ insert() {}, remove() {}, createComment: () => ({}), parentNode: () => null, nextSibling: () => null });
    function mount(userKey) {
      const props = reactive({ active: false, userKey });
      let state;
      const app = renderer.createApp({ setup() {
        state = Recent.setup(props, { expose() {}, emit() {} });
        return () => null;
      } });
      app.mount({});
      apps.push(app);
      return { state, props };
    }
    const first = mount('admin');
    assert.equal(first.state.limit.value, 10);
    first.state.limit.value = 25;
    await nextTick();
    assert.equal(matrixRequests.at(-1), 25);
    first.props.userKey = 'viewer';
    assert.equal(first.state.limit.value, 10);
    first.props.userKey = 'admin';
    assert.equal(first.state.limit.value, 25);
    apps.pop().unmount();
    const revisited = mount('admin');
    assert.equal(revisited.state.limit.value, 25, 'Reopening restores the saved count');
    revisited.state.limit.value = 10;
    await nextTick();
    assert.equal(matrixRequests.at(-1), 10);
    assert.equal(mount('admin').state.limit.value, 10);
    saved.set('wfs:recent-results:v1:corrupt', '{broken');
    assert.equal(mount('corrupt').state.limit.value, 10);
    saved.set('wfs:recent-results:v1:invalid', '{"limit":1000}');
    assert.equal(mount('invalid').state.limit.value, 10);
    globalThis.localStorage = { getItem() { throw new Error('blocked'); }, setItem() { throw new Error('blocked'); } };
    const unavailable = mount('blocked');
    assert.equal(unavailable.state.limit.value, 10);
    unavailable.state.limit.value = 25;
    await nextTick();
    assert.equal(unavailable.state.error.value, '');
  } finally {
    apps.forEach(app => app.unmount());
    for (const [key, descriptor] of Object.entries(originalGlobals)) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    }
  }
  console.log('Task Updates shows all task change kinds and respects scoped access; admin sections load independently.');
  console.log('Recent-result counts default to 10 and persist per account with safe storage fallback.');
} finally {
  await Promise.all(temporary.map(path => unlink(path)));
}
