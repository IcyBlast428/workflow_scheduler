import assert from 'node:assert/strict';
import test from 'node:test';
import { effectScope, ref } from 'vue';
import { MAX_BATCH, batchBlockReason, useTaskBatch } from '../src/taskBatch.js';

function deferred() {
  let resolve, reject;
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}

const preview = ids => ({ preview: ids.map((pid, index) => ({
  pid, name: 'Task ' + pid, version: 10 + index, enabled: index === 0, active: index,
})) });

function fixture(t, ids = ['first', 'second']) {
  const scope = effectScope();
  t.after(() => scope.stop());
  const account = ref('maintainer'), selectedTasks = ref(ids);
  const calls = [], prompts = [], errors = [], toasts = [], reloads = [];
  const handlers = {
    preview: body => preview(body.ids),
    confirm: () => true,
    apply: body => ({ results: body.ids.map(pid => ({ pid, ok: true })) }),
  };
  const batch = scope.run(() => useTaskBatch({
    identity: () => account.value, selectedTasks,
    api: { batch(body) {
      calls.push(body);
      return body.preview ? handlers.preview(body) : handlers.apply(body);
    } },
    requestConfirm(prompt) { prompts.push(prompt); return handlers.confirm(); },
    handleRequestFailure(error, options) { errors.push({ error, ...options }); },
    pushToast(...toast) { toasts.push(toast); },
    loadTasks() { reloads.push(true); },
  }));
  return { ...batch, account, selectedTasks, handlers, calls, prompts, errors, toasts, reloads, scope };
}

test('selection follows scheduling permissions and valid, saved schedules', () => {
  const row = { state: 'pause', schedule_configured: true, permissions: ['run'] };
  assert.match(batchBlockReason(row, false), /权限/);
  assert.equal(batchBlockReason(row, true), '');
  assert.match(batchBlockReason({ ...row, schedule_configured: false }, true), /配置调度/);
  for (const problem of [{ state: 'invalid' }, { config_error: 'broken' }, { main_file_error: 'missing' }])
    assert.match(batchBlockReason({ ...row, ...problem }, true), /配置错误/);
  assert.equal(batchBlockReason({ ...row, permissions: ['schedule'], application: { status: 'failed' } }, false), '');
});

test('rejects invalid batches locally and applies 100 unique tasks with exact preview versions', async t => {
  const f = fixture(t);
  assert.equal(MAX_BATCH, 100);
  const ids = Array.from({ length: MAX_BATCH }, (_, i) => 'job-' + i);
  for (const selection of [[], ['x', 'x'], [...ids, 'extra']]) {
    f.selectedTasks.value = selection;
    await f.batchTaskAction('pause');
  }
  f.selectedTasks.value = ids;
  await f.batchTaskAction('kill');
  assert.equal(f.calls.length, 0);
  await f.batchTaskAction('start');
  assert.deepEqual(f.calls, [
    { ids, action: 'start', preview: true },
    { ids, action: 'start', versions: Object.fromEntries(ids.map((id, i) => [id, 10 + i])) },
  ]);
  assert.match(f.prompts[0].message, /1 个任务已是目标配置/);
  assert.match(f.prompts[0].details.join(), /正在执行的实例继续运行.*旧自动计划.*取消/);
  assert.match(f.prompts[0].details.join(), /Task job-1 .*暂停 → 启用.*活动 1/);
  assert.deepEqual(f.selectedTasks.value, []);
  assert.equal(f.reloads.length, 1);
});

test('invalid previews, cancellation and version conflicts cannot silently submit or retry', async t => {
  const f = fixture(t);
  for (const bad of [preview(['first']), preview(['first', 'first']),
    { preview: [{ pid: 'first', version: 1 }, { pid: 'second' }] },
    { ...preview(['first', 'second']), action: 'start' }]) {
    f.handlers.preview = () => bad;
    await f.batchTaskAction('pause');
  }
  assert.equal(f.errors.length, 4);
  assert.equal(f.prompts.length, 0);
  f.handlers.preview = body => preview(body.ids);
  f.handlers.confirm = () => false;
  await f.batchTaskAction('pause');
  assert.ok(f.calls.every(call => call.preview));
  f.handlers.confirm = () => true;
  f.handlers.apply = () => { throw Object.assign(new Error('stale'), { code: 'HTTP_409' }); };
  await f.batchTaskAction('pause');
  assert.equal(f.calls.filter(call => !call.preview).length, 1);
  assert.match(f.errors.at(-1).toastTitle, /重新预览/);
  assert.deepEqual(f.selectedTasks.value, ['first', 'second']);
  assert.equal(f.batchBusy.value, false);
});

test('partial failures retain names and remain selected until retried or cleared', async t => {
  const f = fixture(t);
  f.handlers.apply = () => ({ results: [
    { pid: 'second', ok: false, message: 'schedule changed' }, { pid: 'first', ok: true },
  ] });
  await f.batchTaskAction('pause');
  assert.deepEqual(f.selectedTasks.value, ['second']);
  assert.deepEqual(f.batchFailures.value, [{ pid: 'second', name: 'Task second', message: 'schedule changed' }]);
  assert.match(f.toasts[0][2], /成功 1 项，失败 1 项/);
  f.handlers.confirm = () => false;
  await f.batchTaskAction('pause');
  assert.equal(f.batchFailures.value.length, 1);
  f.selectedTasks.value = [];
  assert.deepEqual(f.batchFailures.value, []);
});

test('late preview cannot revive an old account or unlock a newer request', async t => {
  const f = fixture(t);
  const old = deferred(), next = deferred();
  f.handlers.preview = () => old.promise;
  const previous = f.batchTaskAction('pause');
  await f.batchTaskAction('start');
  assert.equal(f.calls.length, 1);
  f.account.value = 'other';
  f.account.value = 'maintainer';
  assert.equal(f.batchBusy.value, false);
  f.handlers.preview = () => next.promise;
  const current = f.batchTaskAction('start');
  old.resolve(preview(['first', 'second']));
  await previous;
  assert.equal(f.prompts.length, 0);
  assert.equal(f.batchBusy.value, true);
  next.resolve(preview(['first', 'second']));
  await current;
  assert.equal(f.calls.length, 3);
  assert.equal(f.calls[2].action, 'start');
});

test('selection changes during confirmation prevent a stale commit even after reselecting', async t => {
  const f = fixture(t);
  const answer = deferred();
  f.handlers.confirm = () => answer.promise;
  const pending = f.batchTaskAction('pause');
  await Promise.resolve();
  assert.equal(f.prompts.length, 1);
  f.selectedTasks.value = [];
  f.selectedTasks.value = ['first', 'second'];
  answer.resolve(true);
  await pending;
  assert.equal(f.calls.length, 1);
  assert.equal(f.batchBusy.value, false);
});

test('late results cannot replace a new selection, reload its table or show stale feedback', async t => {
  for (const outcome of ['failure', 'network', 'dispose']) {
    const f = fixture(t);
    const response = deferred(), sent = deferred();
    f.handlers.apply = () => { sent.resolve(); return response.promise; };
    const pending = f.batchTaskAction('start');
    await sent.promise;
    if (outcome === 'dispose') f.scope.stop();
    else f.selectedTasks.value = ['new'];
    if (outcome === 'network') response.reject(new Error('late'));
    else response.resolve({ results: [{ pid: 'first', ok: false }, { pid: 'second', ok: true }] });
    await pending;
    assert.deepEqual(f.selectedTasks.value, outcome === 'dispose' ? ['first', 'second'] : ['new']);
    assert.deepEqual(f.batchFailures.value, []);
    assert.equal(f.errors.length + f.reloads.length + f.toasts.length, 0);
  }
});
