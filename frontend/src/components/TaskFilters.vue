<template>
  <form class="task-search" role="search" aria-label="筛选任务" @submit.prevent="$emit('search')">
    <div class="task-search-basic">
      <label>
        任务名称
        <span class="search-field">
          <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5.5"/><path d="m13 13 4 4"/></svg>
          <input id="taskname" ref="nameInput" v-model.trim="tasks.draft.taskname" class="input"
            placeholder="搜索名称关键字" type="search" aria-keyshortcuts="/" />
          <kbd v-if="!tasks.draft.taskname" aria-hidden="true">/</kbd>
        </span>
      </label>
      <label v-if="!narrow">标签<input v-model.trim="tasks.draft.tag" class="input" placeholder="搜索标签"></label>
      <label>任务状态
        <select :value="tasks.params.status" class="select" aria-label="任务状态" @change="$emit('filter', 'status', $event.target.value)">
          <option v-for="(label, key) in statuses" :key="key" :value="key">{{ label }}</option>
        </select>
      </label>
      <div class="filter-actions">
        <button class="btn primary" type="submit">搜索</button>
        <button class="btn" type="button" @click="$emit('reset')">清空</button>
        <button class="btn advanced" type="button" :aria-expanded="advancedOpen"
          aria-controls="task-advanced-filters" @click="advancedOpen = !advancedOpen">
          更多筛选{{ advancedCount ? ' · ' + advancedCount : '' }}
          <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m5 8 5 5 5-5"/></svg>
        </button>
      </div>
    </div>
    <div v-show="advancedOpen" id="task-advanced-filters" class="task-search-advanced">
      <label v-if="narrow">标签<input v-model.trim="tasks.draft.tag" class="input" placeholder="搜索标签"></label>
      <label>任务 ID<input id="taskid" v-model.trim="tasks.draft.taskid" class="input" placeholder="输入任务 ID"></label>
      <label>任务分组
        <select :value="tasks.params.taskgroup" class="select" aria-label="任务分组" @change="$emit('filter', 'taskgroup', $event.target.value)">
          <option value="">全部分组</option>
          <option v-if="tasks.params.taskgroup && !tasks.groups.includes(tasks.params.taskgroup)" :value="tasks.params.taskgroup">{{ tasks.params.taskgroup }}</option>
          <option v-for="group in tasks.groups" :key="group" :value="group">{{ group }}</option>
        </select>
      </label>
      <label>负责人<input v-model.trim="tasks.draft.owner" class="input" placeholder="负责人关键字"></label>
    </div>
    <div v-if="chips.length || tasks.overview || hasDraft" class="conditions" role="group" aria-label="当前筛选">
      <button v-if="tasks.overview" type="button" class="restore" @click="$emit('restore-list')">
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m8 5-5 5 5 5M3 10h14"/></svg>
        恢复我的筛选
      </button>
      <span v-if="chips.length">已应用</span>
      <button v-for="chip in chips" :key="chip.key" class="condition" type="button"
        :aria-label="'移除筛选 ' + chip.text" :title="chip.text" @click="remove(chip.key, $event)">
        <span class="clip">{{ chip.text }}</span>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m5 5 10 10m0-10L5 15"/></svg>
      </button>
      <span v-if="hasDraft" class="unsaved" role="status">有未应用的输入，按回车搜索</span>
    </div>
  </form>
  <TaskQuickFilters :tasks="tasks" :user-key="userKey" :only-favorites="onlyFavorites"
    :statuses="statuses" :fields="fields" :has-draft="hasDraft"
    @status="$emit('filter', 'status', $event)" @reset="$emit('reset')" @preset="$emit('preset', $event)">
    <label class="checkbox-row" :class="{ active: onlyFavorites }">
      <input :checked="onlyFavorites" type="checkbox" @change="$emit('favorites-only', $event.target.checked)">
      仅看收藏
    </label>
  </TaskQuickFilters>
</template>
<script setup>
import { computed, nextTick, onMounted, onBeforeUnmount, ref } from 'vue';
import TaskQuickFilters from './TaskQuickFilters.vue';

const props = defineProps({
  tasks: { type: Object, required: true },
  userKey: String,
  onlyFavorites: Boolean,
  narrow: Boolean,
});
const emit = defineEmits(['filter', 'search', 'reset', 'restore-list', 'favorites-only', 'preset']);
const statuses = { '': '全部状态', active: '有活动实例', failed: '最近结果异常', streak: '连续失败', paused: '已暂停', invalid: '配置异常', enabled: '调度已启用' };
const fields = { taskname: '名称', tag: '标签', status: '状态', taskid: 'ID', taskgroup: '分组', owner: '负责人' };
const nameInput = ref(null);
const advancedOpen = ref(false);
const advancedCount = computed(() => {
  const { taskid, taskgroup, owner, tag } = props.tasks.params;
  return [taskid, taskgroup, owner, props.narrow && tag].filter(Boolean).length;
});
const hasDraft = computed(() => Object.keys(fields).some(key => props.tasks.draft[key] !== props.tasks.params[key]));
const chips = computed(() => {
  const applied = [];
  for (const [key, label] of Object.entries(fields)) {
    const value = props.tasks.params[key];
    if (value) applied.push({ key, text: label + ' · ' + (key === 'status' ? statuses[value] || value : value) });
  }
  if (props.onlyFavorites) applied.push({ key: 'onlyFavorites', text: '已收藏' });
  return applied;
});
async function remove(key, event) {
  const target = event.currentTarget;
  const adjacent = target.nextElementSibling?.closest('button') || target.previousElementSibling?.closest('button');
  if (key === 'onlyFavorites') emit('favorites-only', false);
  else emit('filter', key, '');
  await nextTick();
  if (!target.isConnected) (adjacent?.isConnected ? adjacent : nameInput.value)?.focus({ preventScroll: true });
}
function focusSearch(event) {
  if (event.key !== '/' || event.isComposing || event.altKey || event.metaKey || event.ctrlKey ||
    event.defaultPrevented || event.target.closest?.('input, textarea, select, [contenteditable], [role="textbox"]') ||
    document.querySelector('[aria-modal="true"], .action-menu, dialog[open]')) return;
  event.preventDefault();
  nameInput.value?.focus();
  nameInput.value?.select();
}
onMounted(() => window.addEventListener('keydown', focusSearch));
onBeforeUnmount(() => window.removeEventListener('keydown', focusSearch));
</script>

<style scoped>
.task-search {
  container: search / inline-size;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 14px;
  padding: 12px var(--panel-padding) 8px;
  background: linear-gradient(180deg, color-mix(in srgb, var(--panel-soft) 45%, transparent), transparent);
}
.task-search-basic, .task-search-advanced {
  display: grid;
  align-items: end;
  grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr) minmax(145px, .75fr) auto;
  gap: 14px;
}
.task-search-advanced { grid-template-columns: repeat(3, minmax(0, 1fr)); }
label { display: grid; gap: 7px; min-width: 0; font-size: 13px; color: var(--muted-strong); }
.input, .select { min-width: 0; width: 100%; }
.search-field { position: relative; display: flex; align-items: center; }
.search-field .input { padding-left: 36px; }
svg { width: 16px; height: 16px; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; fill: none; flex: none; }
.search-field svg, kbd { position: absolute; color: var(--muted); pointer-events: none; }
.search-field svg { left: 12px; width: 17px; height: 17px; }
kbd { right: 10px; padding: 2px 6px; font: 12px var(--mono); border-radius: 4px; border: 1px solid var(--line-strong); }
.search-field:focus-within kbd { visibility: hidden; }
.search-field:focus-within svg { color: var(--brand); }
.search-field input::-webkit-search-cancel-button { cursor: pointer; }
.filter-actions { gap: 8px; }
.filter-actions .btn { padding-inline: 13px; }
.filter-actions .primary { padding-inline: 20px; }
.advanced[aria-expanded=true] { border-color: var(--brand); color: var(--brand-strong); }
.advanced[aria-expanded=true] svg { transform: rotate(180deg); }
.checkbox-row { display: flex; align-items: center; min-height: 30px; cursor: pointer; white-space: nowrap; }
.checkbox-row.active { color: var(--brand-strong); }
.conditions, .conditions button { display: flex; align-items: center; gap: 6px; font-size: 12px; }
.conditions { flex-wrap: wrap; min-width: 0; color: var(--muted); gap: 6px 8px; }
.condition .clip { min-width: 0; }
.conditions button { max-width: 100%; border: 1px solid transparent; border-radius: 6px; min-height: 27px; padding: 3px 8px; }
.conditions svg { width: 14px; height: 14px; }
.conditions .condition { background: var(--brand-soft); color: var(--brand-strong); }
.conditions .restore { background: var(--panel-soft); border-color: var(--line); color: var(--ink); }
.conditions button:hover { border-color: var(--brand); }
.unsaved { color: var(--warning-ink); }
@container search (max-width: 895px) {
  .task-search-basic { grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr) minmax(0, 1fr); }
  .filter-actions { grid-column: 1/-1; }
}
@media (max-width: 600px) {
  .task-search { padding: 14px; gap: 10px; }
  .task-search-basic, .task-search-advanced { grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr); gap: 10px; }
  .filter-actions { flex-wrap: wrap; gap: 6px; }
  .filter-actions .btn, .filter-actions .primary { padding-inline: 9px; min-height: 36px; font-size: 13px; }
  .filter-actions .advanced { gap: 2px; }
  .checkbox-row { margin-left: auto; gap: 5px; font-size: 12px; }
  kbd { display: none; }
  .search-field .input { padding-left: 9px; }
  .search-field svg { display: none; }
  .conditions button { min-height: 32px; }
}
@container search (max-width: 300px) {
  .filter-actions .btn, .filter-actions .primary { padding-inline: 6px; font-size: 12px; }
  .advanced svg { display: none; }
}
</style>
