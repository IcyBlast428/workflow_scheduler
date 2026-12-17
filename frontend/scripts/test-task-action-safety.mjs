import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createSSRApp} from 'vue';
import {renderToString} from 'vue/server-renderer';
import {compileScript, compileTemplate, parse} from 'vue/compiler-sfc';
import {api} from '../src/api.js';
import {cancelRequestPrompt, shortRequestId, useTaskActions} from '../src/composables/useTaskActions.js';

// Exercise the actual component methods without a browser, network, or build output.
async function component(name) {
  const file = new URL('../src/components/' + name + '.vue', import.meta.url);
  const {descriptor} = parse(await readFile(file, 'utf8'), {filename: file.pathname});
  const script = compileScript(descriptor, {id: name});
  const template = compileTemplate({source: descriptor.template.content, id: name,
    filename: file.pathname, compilerOptions: {bindingMetadata: script.bindings}});
  assert.deepEqual(template.errors, []);
  const source = script.content.replace(/from\s*['"]([^'"]+)['"]/g, (_, path) => {
    if (path.endsWith('.vue')) return 'from "data:text/javascript,export default {}"';
    const url = path.startsWith('.') ? new URL(path.endsWith('.js') ? path : path + '.js', file).href : import.meta.resolve(path);
    return 'from ' + JSON.stringify(url);
  });
  return (await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'))).default;
}

const prompts = [], submitted = [], cancelled = [];
let approve = true;
function confirm(prompt) { prompts.push(prompt); return approve; }
async function setup(component, props) {
  let state;
  await renderToString(createSSRApp({...component, setup(props, context) {
    state = component.setup(props, context);
    return () => null;
  }}, {confirm, ...props}));
  return state;
}

const Operations = await component('TaskOperations');
const Queue = await component('ExecutionQueue');
api.executionRequests = async () => [];
api.submitExecutionRequest = async (pid, body) => { submitted.push({pid, body}); return {id: 'saved-id'}; };
api.saveOperationalPolicy = async (_, policy) => policy;
api.cancelExecutionRequest = async id => cancelled.push(id);
api.dispatchStatus = async () => ({page: 1});
const pid = 'demo-job';
api.operationalPolicy = async () => { throw new Error('offline'); };
const failed = await setup(Operations, {pid});
await failed.submit('manual');
assert.equal(failed.loaded.value, false);
assert.equal(prompts.length, 0);

api.operationalPolicy = async () => ({parameters: {value: 'private-default'}, idempotent: false,
  declared_connections: [], test_connections: {}});
const task = await setup(Operations, {pid});
task.businessDate.value = '2025-01-02';
task.form.value.idempotent = true;
await task.submit('backfill');
assert.equal(prompts.length, 0, 'an unsaved idempotency flag must not authorize backfill');
await task.save();
await task.submit('backfill');
assert.match(prompts.at(-1).message, /demo-job/);
assert.match(prompts.at(-1).details.join(), /2025-01-02.*已保存的默认参数/);
task.parameters.value = '{"value":"private-override"}';
await task.submit('manual');
assert.match(prompts.at(-1).details.join(), /临时参数/);
assert.doesNotMatch(JSON.stringify(prompts), /private-/);
assert.deepEqual(submitted[1], {pid, body: {kind: 'manual',
  context: {business_date: '2025-01-02', parameters: {value: 'private-override'}}}});
for (const invalid of ['[]', 'null', 'private-broken', '{"bad key":1}', '{"n":1e999}']) {
  task.parameters.value = invalid;
  await task.submit('manual');
  assert.ok(task.error.value && !task.error.value.includes('private-'));
}
task.parameters.value = '{}';
task.businessDate.value = '2999-01-01';
await task.submit('backfill');
assert.equal(prompts.length, 2);
assert.equal(submitted.length, 2);

const item = {pid, kind: 'scheduled', status: 'pending', id: 'schedule_1234567890abcdef', expires_at: '2025-01-02 03:04:05'};
const queue = await setup(Queue, {active: false});
approve = false;
await queue.updateRequest({...item, status: 'accepted'});
assert.equal(prompts.length, 2, 'An already dispatched request cannot be cancelled');
await queue.updateRequest(item);
assert.deepEqual(prompts.at(-1), cancelRequestPrompt(item, '自动计划'));
assert.match(prompts.at(-1).details.join(), /自动计划.*567890abcdef.*2025-01-02 03:04:05/);
assert.equal(cancelled.length, 0);
approve = true;
await task.cancelRequest(item);
assert.deepEqual(cancelled, [item.id]);
assert.equal(shortRequestId('short'), 'short');
approve = false;
await useTaskActions({requestConfirm: confirm}).editTask({id: pid, running_instances: 37}, 'kill');
assert.match(prompts.at(-1).message, /暂停.*全部活动实例/);
assert.doesNotMatch(JSON.stringify(prompts.at(-1)), /37/);
console.log('Task submission, parameter source, cancellation and stop confirmation checks passed.');
