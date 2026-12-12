<template>
  <section class="admin-section directory" aria-labelledby="accounts-heading">
    <div class="section-heading">
      <h3 id="accounts-heading">账户管理</h3>
      <span v-if="accounts.length" class="summary">{{ accounts.length }} 个账户 · {{ enabledCount }} 个允许登录</span>
      <button v-if="!original && !dirty" class="btn mobile-create" type="button"
        aria-controls="account-editor" :aria-expanded="expanded" @click="expanded=!expanded">{{ expanded ? '收起表单' : '新建账户' }}</button>
    </div>
    <form id="account-editor" class="surface-card account-form" :class="{ expanded: expanded || dirty || original }" @submit.prevent="save">
      <div class="editor-title">
        <strong>{{ original ? '编辑账户' : '新建账户' }}</strong>
        <span v-if="dirty" class="tag warning">未保存</span>
        <button v-if="original || dirty" type="button" class="btn" :disabled="saving" @click="replace()">{{ original ? '返回新建' : '清空表单' }}</button>
      </div>
      <div class="fields">
        <label for="account-name">用户名
          <input ref="nameField" id="account-name" v-model.trim="form.username" class="input" maxlength="100"
            autocomplete="off" required :disabled="saving" :aria-invalid="!!nameError" placeholder="输入用户名">
        </label>
        <label for="account-role">角色
          <select id="account-role" v-model="form.role" class="select" :disabled="saving">
            <option v-for="(label,role) in roles" :key="role" :value="role" :disabled="role === 'operator' && original?.role !== role">{{ label }}</option>
          </select>
        </label>
        <label for="account-password">{{ original ? '重置密码' : '设置密码' }}
          <input id="account-password" v-model="form.password" class="input" type="password" autocomplete="new-password"
            minlength="12" maxlength="1024" :required="!original" :disabled="saving" :placeholder="original ? '留空则保留原密码' : '至少 12 个字符'">
        </label>
        <div class="actions">
          <label class="checkbox-row"><input v-model="form.enabled" type="checkbox" :disabled="saving">允许登录</label>
          <button class="btn primary" :disabled="!canSave">{{ saving ? '正在核对…' : original ? '保存修改' : '创建账户' }}</button>
        </div>
      </div>
      <p class="hint">{{ descriptions[form.role] }}</p>
      <div v-if="nameError" class="inline-alert warning" role="alert">
        {{ nameError }}
        <button v-if="original" type="button" class="btn" :disabled="saving" @click="form.username=original.username">还原用户名</button>
        <button v-else-if="duplicate && !locked(duplicate)" type="button" class="btn" :disabled="saving" @click="replace(duplicate)">编辑已有账户</button>
      </div>
      <div v-else-if="changed && !error && !loading" class="inline-alert warning" role="alert">
        账户信息已变化，草稿仍保留。请先核对最新信息。
        <button v-if="latest && !locked(latest)" type="button" class="btn" @click="replace(latest)">读取最新账户</button>
      </div>
      <p v-if="failure" class="inline-alert danger" role="alert">{{ failure }}</p>
      <p v-if="message && !dirty" class="inline-alert success" role="status">{{ message }}</p>
      <p v-if="error" class="hint">账户列表未更新，暂时无法保存。请使用上方刷新按钮重试。</p>
    </form>
    <div class="directory-list">
      <div class="filters">
        <input v-model.trim="query" class="input" aria-label="搜索用户名" type="search" placeholder="搜索用户名">
        <select v-model="roleFilter" class="select" aria-label="筛选账户角色">
          <option value="">全部角色</option>
          <option v-for="(label,role) in roles" :key="role" :value="role">{{ label }}</option>
        </select>
        <select v-model="status" class="select" aria-label="筛选登录状态">
          <option value="">全部状态</option><option value="enabled">启用</option><option value="disabled">禁用</option>
        </select>
        <span class="summary" role="status">{{ loading && !accounts.length ? '读取中…' : '匹配 ' + matches.length + ' 个' }}</span>
        <button v-if="filtered" class="btn" type="button" @click="clearFilters">清除筛选</button>
      </div>
      <div v-if="matches.length" class="table-wrap">
        <table aria-label="账户列表">
          <colgroup><col><col class="role-col"><col class="status-col"><col class="action-col"></colgroup>
          <thead><tr><th>用户名</th><th>角色</th><th>状态</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="item in rows" :key="item.username" :class="{selected: original?.username===item.username}">
              <td><strong>{{ item.username }}</strong> <small v-if="item.username===currentUser" class="tag info">当前账户</small></td>
              <td>{{ roles[item.role] || item.role }}</td>
              <td><span class="tag" :class="item.enabled ? 'success' : 'muted'">{{ item.enabled ? '启用' : '禁用' }}</span></td>
              <td>
                <span v-if="item.managed_by" class="summary">通过服务配置管理</span>
                <span v-else-if="item.username===currentUser" class="summary">需由其他管理员修改</span>
                <div v-else class="actions">
                  <button class="btn" type="button" :disabled="saving" @click="replace(item)">编辑</button>
                  <button v-if="item.role==='maintainer'" class="btn" type="button"
                    :disabled="saving" @click="emit('authorize',item.username)">任务授权</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else-if="!loading && !error" class="table-empty-note">{{ filtered ? '没有匹配的账户，请调整筛选条件。' : '暂无账户。' }}</p>
      <ReviewPager v-model="page" :total="matches.length" :size="size" label="账户分页" />
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue';
import { api } from '../api';
import { useUnsavedChanges } from '../composables/useUnsavedChanges';
import ReviewPager from './ReviewPager.vue';

const props = defineProps({
  accounts: { type: Array, required: true },
  confirm: { type: Function, required: true },
  refresh: { type: Function, required: true },
  currentUser: String,
  loading: Boolean,
  error: String,
});
const emit = defineEmits(['authorize']);
const labels = { viewer: '普通用户', maintainer: '任务维护员', admin: '管理员', operator: '普通用户（原操作员）' };
const descriptions = {
  viewer: '普通用户只能查看工作区。', operator: '原操作员现在只有查看权限。',
  maintainer: '维护员只能操作已授权的任务。保存后可在列表中选择“任务授权”。',
  admin: '管理员可以管理任务、平台设置和其他账户。',
};
const roles = computed(() => props.accounts.some(item => item.role === 'operator')
  ? labels : { viewer: labels.viewer, maintainer: labels.maintainer, admin: labels.admin });
const size = 10;
const query = ref(''), roleFilter = ref(''), status = ref(''), page = ref(1);
const filtered = computed(() => !!(query.value || roleFilter.value || status.value));
const enabledCount = computed(() => props.accounts.filter(item => item.enabled).length);
const matches = computed(() => props.accounts.filter(item =>
  (!query.value || item.username.toLowerCase().includes(query.value.toLowerCase()))
  && (!roleFilter.value || item.role === roleFilter.value)
  && (!status.value || Boolean(item.enabled) === (status.value === 'enabled'))));
const rows = computed(() => matches.value.slice((page.value - 1) * size, page.value * size));
watch([query, roleFilter, status], () => { page.value = 1; });
watch(matches, entries => { page.value = Math.max(1, Math.min(page.value, Math.ceil(entries.length / size))); });
function clearFilters() {
  query.value = roleFilter.value = status.value = '';
}

const blank = () => ({ username: '', role: 'viewer', enabled: true, password: '' });
const form = reactive(blank());
const expanded = ref(false);
const original = ref(null), saving = ref(false), failure = ref(''), message = ref(''), nameField = ref(null);
const { dirty, saved } = useUnsavedChanges(() => ({ ...form }));
const locked = item => Boolean(item.managed_by || item.username === props.currentUser);
const lookup = name => props.accounts.find(item => item.username === name);
const latest = computed(() => original.value && lookup(original.value.username));
const duplicate = computed(() => !original.value && lookup(form.username));
const nameError = computed(() => {
  if (original.value && form.username !== original.value.username) return '编辑时不能更改用户名。如需另建账户，请返回新建。';
  if (duplicate.value) return locked(duplicate.value) ? '此账户不能在这里修改。' : '用户名已存在，请选择编辑已有账户。';
  return '';
});
const changed = computed(() => original.value && (!latest.value || locked(latest.value)
  || latest.value.role !== original.value.role || Boolean(latest.value.enabled) !== original.value.enabled));
const canSave = computed(() => dirty.value && !saving.value && !props.loading && !props.error && !nameError.value
  && !changed.value && Boolean(form.username && (original.value || form.password)));
function setBaseline(item) {
  original.value = item ? { username: item.username, role: item.role, enabled: Boolean(item.enabled) } : null;
  Object.assign(form, blank(), original.value);
  saved();
  failure.value = message.value = '';
}
async function replace(item) {
  if (saving.value || (item && locked(item))) return;
  if (dirty.value && !await props.confirm({
    title: '放弃未保存的账户修改？', message: '继续会清空当前账户草稿，包括已填写的密码。',
    confirmText: '放弃修改', cancelText: '继续编辑', danger: true,
  })) return;
  setBaseline(item);
  expanded.value = Boolean(item);
  await nextTick();
  nameField.value.focus();
}
function changes() {
  const previous = original.value, details = [];
  if (!previous || previous.role !== form.role) {
    details.push('角色　' + (previous ? labels[previous.role] + ' → ' : '') + labels[form.role]);
    details.push(descriptions[form.role]);
    if (previous && form.role === 'maintainer') details.push('曾授予此账户的任务权限可能重新生效，请核对授权范围。');
  }
  if (!previous || previous.enabled !== form.enabled) details.push(form.enabled ? '允许该账户登录' : '禁止该账户登录，保存后立即生效');
  if (previous && form.password) details.push('重置登录密码，原密码将失效');
  return details;
}
async function save() {
  if (!canSave.value) return;
  saving.value = true;
  failure.value = message.value = '';
  try {
    if (!await props.confirm({
      eyebrow: '账户管理', title: original.value ? '确认修改账户？' : '确认创建账户？',
      message: '请核对账户“' + form.username + '”的设置。', details: changes(),
      confirmText: original.value ? '确认修改' : '确认创建', cancelText: '继续编辑',
      danger: !form.enabled || form.role === 'admin' || Boolean(original.value && form.password),
    })) return;
    // The server uses the username for both inserts and updates. Recheck before posting.
    const refreshed = await props.refresh();
    if (!refreshed) return;
    await nextTick();
    if (nameError.value || changed.value) return;
    const result = await api.saveUser({ ...form });
    setBaseline(form);
    message.value = result || '账户已保存。';
    await props.refresh();
  } catch (err) {
    failure.value = ['NETWORK_ERROR', 'INVALID_JSON_RESPONSE'].includes(err.code)
      ? '未能确认保存结果，请先刷新并核对账户状态。' + err.message : err.message;
  } finally {
    saving.value = false;
  }
}
</script>

<style scoped>
.directory { container-type: inline-size; }
.mobile-create { display: none; }
.section-heading, .editor-title, .actions, .filters { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.summary { color: var(--muted-strong); font-size: 13px; font-variant-numeric: tabular-nums; }
.account-form, .directory-list { display: grid; min-width: 0; gap: 12px; }
.account-form { grid-template-columns: minmax(0, 1fr); }
.account-form p { margin: 0; }
.editor-title { min-height: 34px; }
.editor-title .btn { margin-left: auto; }
.editor-title .btn, td .btn { min-height: 34px; padding: 5px 11px; }
.fields { display: grid; gap: 14px; grid-template-columns: minmax(0, 1fr) minmax(155px, .9fr) minmax(0, 1fr) auto; align-items: end; }
.fields > label { min-width: 0; display: grid; gap: 6px; color: var(--muted-strong); font-size: 13px; }
.fields .actions { min-height: var(--control-height); }
.filters .input { width: min(220px, 100%); }
.filters .select { width: auto; min-width: 122px; max-width: 100%; }
.directory table { min-width: 0; table-layout: fixed; }
.role-col { width: 22%; }
.status-col { width: 14%; }
.action-col { width: 185px; }
.directory td { overflow-wrap: anywhere; white-space: normal; }
.directory tr.selected { background: var(--brand-soft); }
@container (max-width: 870px) {
  .fields { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@container (max-width: 640px) {
  .mobile-create { display: inline-flex; margin-left: auto; min-height: 36px; padding: 6px 10px; }
  .account-form:not(.expanded) { display: none; }
  .section-heading .summary { order: 1; flex-basis: 100%; }
  .filters { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .filters .input { grid-column: 1/-1; width: 100%; }
  .filters .select { width: 100%; min-width: 0; }
  .directory :is(table, tbody) { display: block; width: 100%; }
  .directory :is(thead, colgroup) { display: none; }
  .directory tr { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; align-items: center; padding: 12px; }
  .directory tr + tr { border-top: 1px solid var(--line); }
  .directory td { padding: 0; border: 0; }
  .directory td:first-child, .directory td:last-child { grid-column: 1/-1; }
}
@container (max-width: 490px) {
  .fields { grid-template-columns: minmax(0, 1fr); }
  .fields .actions { justify-content: space-between; }
}
</style>
