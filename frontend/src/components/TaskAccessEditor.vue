<template>
  <section ref="panel" class="surface-card task-access-editor" aria-label="任务维护员授权">
    <h3 ref="heading" tabindex="-1">任务维护员授权</h3>
    <p class="hint">维护员保留工作区的只读可见范围。下列操作适用于指定任务和分组的并集，不包含平台管理和连接凭据管理。</p>
    <p v-if="accounts.length && !maintainers.length" class="hint">当前没有任务维护员。请先在上方新建账户或编辑已有账户，选择“任务维护员”角色并保存。</p>
    <form v-else-if="accounts.length" class="account-picker" @submit.prevent="openFor(username)">
      <label>维护员账户
        <input v-model.trim="username" class="input" list="maintainers" maxlength="100" placeholder="搜索或输入维护员账户" :disabled="busy">
      </label>
      <datalist id="maintainers">
        <option v-for="row in maintainers" :key="row.username" :value="row.username">{{ row.enabled ? '' : '已禁用' }}</option>
      </datalist>
      <button class="btn" :disabled="busy || !selected">{{ loading ? '正在读取…' : '读取授权' }}</button>
    </form>
    <p v-if="username && maintainers.length && !selected" class="hint" role="status">请选择列表中的任务维护员，或在上方刷新账户列表。</p>
    <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
    <p v-if="message && !dirty" class="inline-alert success" role="status">{{ message }}</p>
    <template v-if="editing">
      <div class="scope">
        <strong>{{ editing }}</strong>
        <span class="tag info">{{ tasks.length }} 个任务 · {{ groups.length }} 个分组</span>
        <span v-if="dirty" class="tag warning">未保存</span>
        <span v-if="current && !current.enabled" class="tag warning">账户已禁用</span>
      </div>
      <p v-if="mismatch" class="inline-alert warning" role="status">账户选择或角色已变化。下方保留了 {{ editing }} 的授权，请先核对维护员账户。</p>
      <fieldset :disabled="busy || mismatch">
        <div class="options" role="group" aria-label="操作权限">
          <label v-for="(label,key) in labels" :key="key" class="checkbox-row">
            <input v-model="capabilities" type="checkbox" :value="key">{{ label }}
          </label>
        </div>
        <p v-if="empty" class="hint">缺少操作权限或授权范围，保存后此账户将没有任务操作及源码权限。</p>
        <TaskAccessPicker :key="editing" v-model:tasks="tasks" v-model:groups="groups" />
        <details class="disclosure">
          <summary>核对全部范围或手动编辑（含目录外的任务与分组）</summary>
          <div class="disclosure-body">
            <p class="hint">按完整编号或分组名称逐行填写，各最多 100 项。保存时去除首尾空白及重复项。</p>
            <label>允许的任务编号（每行一个）<textarea v-model="taskText" class="input" rows="4" /></label>
            <label>允许的任务分组（每行一个）<textarea v-model="groupText" class="input" rows="3" /></label>
          </div>
        </details>
        <p v-if="invalid" class="inline-alert danger" role="alert">任务与分组各最多 100 项，每项最多 200 个字符。</p>
        <div class="options">
          <button class="btn primary" :disabled="!dirty || invalid || conflict" @click="save">{{ saving ? '正在保存…' : '保存任务授权' }}</button>
          <button v-if="conflict" class="btn" @click="openFor(editing)">重新读取授权</button>
          <span class="hint">版本 {{ original.revision }} · {{ capabilities.length }} 项操作</span>
        </div>
      </fieldset>
    </template>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref } from 'vue';
import { api } from '../api';
import { useUnsavedChanges } from '../composables/useUnsavedChanges';
import TaskAccessPicker from './TaskAccessPicker.vue';

const props = defineProps({ confirm: { type: Function, required: true }, accounts: { type: Array, default: () => [] } });
const labels = { run: '手动执行', schedule: '修改调度及启停', publish: '审查与发布任务代码', view_code: '查看任务源码' };
const panel = ref(null), heading = ref(null), username = ref(''), editing = ref('');
const maintainers = computed(() => props.accounts.filter(item => item.role === 'maintainer'));
const selected = computed(() => maintainers.value.find(item => item.username === username.value));
const current = computed(() => maintainers.value.find(item => item.username === editing.value));
const mismatch = computed(() => editing.value !== username.value || !current.value);
const loading = ref(false), saving = ref(false), busy = computed(() => loading.value || saving.value);
const original = ref({}), taskText = ref(''), groupText = ref(''), capabilities = ref([]);
const error = ref(''), message = ref(''), conflict = ref(false);
let alive = true;
onBeforeUnmount(() => { alive = false; });

function list(text) {
  return computed({
    get: () => [...new Set(text.value.split(/\r?\n/).map(line => line.trim()).filter(Boolean))],
    set: rows => { text.value = rows.join('\n'); },
  });
}
const tasks = list(taskText), groups = list(groupText);
const invalid = computed(() => [tasks.value, groups.value].some(rows => rows.length > 100 || rows.some(row => row.length > 200)));
const empty = computed(() => !capabilities.value.length || (!tasks.value.length && !groups.value.length));
const scope = () => ({ tasks: tasks.value, groups: groups.value, capabilities: capabilities.value });
const { saved, dirty } = useUnsavedChanges(scope, () => Boolean(editing.value));
function accept(name, data) {
  if (!Number.isInteger(data?.revision) || ![data.tasks, data.groups, data.capabilities].every(Array.isArray)) {
    throw new Error('授权数据不完整，请重新读取。');
  }
  original.value = data;
  tasks.value = data.tasks;
  groups.value = data.groups;
  capabilities.value = [...data.capabilities];
  username.value = editing.value = name;
  conflict.value = false;
  saved();
}
async function openFor(name) {
  if (busy.value || !name) return;
  loading.value = true;
  try {
    if (dirty.value && !await props.confirm({
      title: '放弃未保存的任务授权？', message: '读取成功后将替换 ' + editing.value + ' 的授权草稿。',
      confirmText: '放弃修改并读取', cancelText: '继续编辑', danger: true,
    })) {
      username.value = editing.value;
      return;
    }
    if (!alive) return;
    message.value = error.value = '';
    if (!maintainers.value.some(item => item.username === name)) throw new Error('请选择任务维护员账户。');
    const data = await api.taskAccess(name);
    if (alive) accept(name, data);
  } catch (e) {
    error.value = '读取 ' + name + ' 的授权失败。' + e.message;
  } finally {
    loading.value = false;
    await nextTick();
    heading.value?.focus({ preventScroll: true });
    panel.value?.scrollIntoView({ block: 'start' });
  }
}
defineExpose({ openFor });

function changes(body) {
  const details = [];
  for (const [key, label] of Object.entries({ capabilities: '操作', groups: '分组', tasks: '任务' })) {
    const before = original.value[key], after = body[key];
    for (const [verb, items, other] of [['新增', after, before], ['移除', before, after]]) {
      const diff = items.filter(value => !other.includes(value)).map(value => key === 'capabilities' ? labels[value] : value);
      if (diff.length) details.push(verb + label + '（' + diff.length + '） ' + diff.join('、'));
    }
  }
  if (body.groups.length) details.push('分组授权也覆盖后续加入组内的任务，移除单个任务不会取消分组授权。');
  if (body.capabilities.includes('publish')) details.push('发布权限允许修改任务代码。');
  return details;
}
async function save() {
  if (busy.value || mismatch.value || !dirty.value || invalid.value || conflict.value) return;
  saving.value = true;
  message.value = error.value = '';
  const name = editing.value, body = { revision: original.value.revision, ...scope() };
  try {
    const summary = empty.value ? '将没有任务操作及源码权限' :
      '将对 ' + body.tasks.length + ' 个指定任务及 ' + body.groups.length + ' 个分组拥有以下权限 ' + body.capabilities.map(key => labels[key]).join('、');
    if (!await props.confirm({
      title: '确认修改任务授权？', message: name + ' ' + summary + '。', details: changes(body),
      danger: true, confirmText: '确认保存授权', cancelText: '继续编辑',
    }) || !alive || mismatch.value) return;
    const data = await api.saveTaskAccess(name, body);
    if (!alive) return;
    accept(name, data);
    message.value = '任务授权已保存，下一次请求生效。';
  } catch (e) {
    conflict.value = e.code === 'HTTP_409';
    error.value = '授权保存失败。' + e.message + (conflict.value ? ' 草稿已保留，请重新读取授权后核对。' : ' 草稿已保留。');
  } finally {
    saving.value = false;
    if (error.value || message.value) panel.value?.scrollIntoView({ block: 'start' });
  }
}
</script>

<style scoped>
.task-access-editor, fieldset { display: grid; gap: 14px; min-width: 0; grid-template-columns: minmax(0,1fr); }
.task-access-editor { scroll-margin-top: 78px; container: access / inline-size; overflow-wrap: anywhere; }
fieldset { border: 0; padding: 0; margin: 0; }
h3, p { margin: 0; }
.account-picker, .scope, .options { display: flex; align-items: center; gap: 10px 18px; flex-wrap: wrap; }
.account-picker { align-items: end; }
.account-picker label { flex: 1 1 200px; max-width: 360px; }
label { display: grid; gap: 6px; min-width: 0; }
.checkbox-row { display: flex; }
.scope { border-top: 1px solid var(--line); padding-top: 14px; }
.hint { color: var(--muted-strong); font-size: 13px; line-height: 1.6; }
</style>
