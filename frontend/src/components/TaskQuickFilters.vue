<template>
  <div class="quick-row">
    <div class="quick-options" role="group" aria-label="快捷筛选">
      <button type="button" :aria-pressed="!filtered" @click="$emit('reset')">全部任务</button>
      <button v-for="item in shortcuts" :key="item.id" type="button"
        :aria-pressed="tasks.params.status === item.id" :title="item.hint"
        @click="$emit('status', tasks.params.status === item.id ? '' : item.id)">
        <i :class="item.id" aria-hidden="true"></i>{{ item.label }}
      </button>
    </div>
    <button class="manage" type="button" :aria-expanded="expanded" @click="expanded = !expanded">
      <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2h8v12l-4-3-4 3z"/></svg>
      常用筛选{{ presets.length ? ' · ' + presets.length : '' }}
    </button>
    <slot />
  </div>
  <section v-if="expanded" class="presets" aria-label="个人常用筛选">
    <div v-if="presets.length" class="saved-list">
      <div v-for="item in presets" :key="item.name" class="saved">
        <button type="button" :title="describe(item)" @click="apply(item)">{{ item.name }}</button>
        <button type="button" :aria-label="'删除筛选 ' + item.name" @click="persist(presets.filter(p => p !== item))"><ActionIcon name="close" /></button>
      </div>
    </div>
    <form @submit.prevent="save">
      <input v-model.trim="name" class="input" aria-label="筛选名称" maxlength="24" placeholder="筛选名称" @input="error = ''">
      <button type="submit" class="btn" :disabled="!name || hasDraft || !filtered">保存当前筛选</button>
      <small role="status">{{ error || (hasDraft ? '请先搜索以应用输入' : filtered ? '仅保存在本机当前账号' : '请先选择筛选条件') }}</small>
    </form>
  </section>
</template>

<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import ActionIcon from './ActionIcon.vue';
import { computed, ref } from 'vue';
import { readPreference } from '../workspacePreferences.js';

const props = defineProps({
  userKey: String, tasks: Object, fields: Object, statuses: Object,
  onlyFavorites: Boolean, hasDraft: Boolean,
});
const emit = defineEmits(['status', 'reset', 'preset']);
const shortcuts = [
  { id: 'active', label: '有活动实例', hint: '查看当前有活动实例的任务' },
  { id: 'failed', label: '最近失败', hint: '最近一次执行结果异常' },
  { id: 'streak', label: '连续失败', hint: '连续失败至少 2 次' },
  { id: 'paused', label: '已暂停', hint: '已暂停调度的任务' },
  { id: 'invalid', label: '配置异常', hint: '存在配置问题的任务' },
];
const expanded = useViewPreference('tasks.presets', false);
const name = ref(''), error = ref('');
const fields = Object.keys(props.fields);
const filtered = computed(() => props.onlyFavorites || fields.some(key => props.tasks.params[key]));
const key = 'wfs:task-presets:v1:' + props.userKey;
const saved = readPreference(key, []);
const presets = ref(Array.isArray(saved) ? saved.filter(item => typeof item?.name === 'string' &&
  fields.every(field => typeof item.filters?.[field] === 'string') &&
  Object.hasOwn(props.statuses, item.filters.status)) : []);

function describe(item) {
  const labels = fields.filter(field => item.filters[field]).map(field =>
    field === 'status' ? props.statuses[item.filters.status] : props.fields[field] + ' · ' + item.filters[field]);
  if (item.favorites) labels.push('仅看收藏');
  return labels.join(' / ');
}
function persist(items) {
  try {
    localStorage.setItem(key, JSON.stringify(items));
    presets.value = items;
    error.value = '';
    return true;
  } catch {
    error.value = '浏览器未能保存更改';
    return false;
  }
}
function save() {
  if (!name.value || props.hasDraft || !filtered.value) return;
  if (presets.value.some(item => item.name === name.value)) {
    error.value = '筛选名称已存在';
    return;
  }
  const filters = Object.fromEntries(fields.map(field => [field, props.tasks.params[field]]));
  if (persist([...presets.value, { name: name.value, favorites: props.onlyFavorites, filters }])) name.value = '';
}
function apply(item) {
  for (const field of fields) props.tasks.draft[field] = item.filters[field];
  emit('preset', Boolean(item.favorites));
}
</script>

<style scoped>
.quick-row, .quick-options, .saved-list, form, button { display: flex; align-items: center; }
.quick-row { gap: 8px; padding: 0 var(--panel-padding) 6px; border-bottom: 1px solid var(--line); }
.quick-options { flex-wrap: wrap; gap: 3px; }
button:not(.btn) { background: transparent; color: var(--muted-strong); font-size: 13px; border: 0; border-radius: var(--radius); min-height: 30px; padding: 4px 10px; gap: 6px; }
button:not(.btn):hover { color: var(--ink-strong); background: var(--row-hover); }
button:is([aria-pressed=true], [aria-expanded=true]) { color: var(--brand-strong); background: var(--brand-soft); font-weight: 600; }
i { width: 7px; height: 7px; border-radius: 50%; background: var(--muted); }
.active { background: var(--active); }
.failed, .streak { background: var(--danger); }
.streak { border-radius: 2px; transform: rotate(45deg); }
.invalid { background: var(--warning); }
.manage { margin-left: auto; white-space: nowrap; }
svg { width: 15px; fill: none; stroke: currentColor; stroke-width: 1.5; }
.presets { padding: 10px var(--panel-padding); border-bottom: 1px solid var(--line); }
.saved-list, form { flex-wrap: wrap; gap: 8px; }
.saved-list { margin-bottom: 10px; }
.saved { display: flex; max-width: 100%; border: 1px solid var(--line); border-radius: 8px; }
.saved button { overflow-wrap: anywhere; }
.input { width: 180px; flex: 0 1 180px; }
small { color: var(--muted); }
@media (max-width: 760px) {
  .quick-row { padding-inline: 12px; flex-wrap: wrap; gap: 2px; }
  .quick-options { display: contents; }
  button:not(.btn) { padding-inline: 7px; font-size: 12px; min-height: 32px; }
}
</style>
