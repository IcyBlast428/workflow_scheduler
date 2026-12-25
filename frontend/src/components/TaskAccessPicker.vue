<template>
  <div class="picker">
    <form class="filters" role="search" aria-label="筛选授权任务" @submit.prevent="read(1)">
      <input v-model.trim="filters.taskname" class="input" type="search" aria-label="任务名称" placeholder="任务名称">
      <input v-model.trim="filters.taskid" class="input" type="search" aria-label="任务编号" placeholder="任务编号">
      <select v-model="filters.taskgroup" class="select" aria-label="任务分组" @change="read(1)">
        <option value="">全部分组</option>
        <option v-for="group in options" :key="group" :value="group">{{ group }}</option>
      </select>
      <button class="btn">筛选任务</button>
      <button type="button" class="btn" @click="clear"><ActionIcon name="close" />清空筛选</button>
    </form>
    <p v-if="groupError" role="alert" class="inline-alert danger">读取任务分组失败。{{ groupError }}
      <button class="btn" @click="readGroups">重试分组</button>
    </p>
    <label v-if="filters.taskgroup" class="checkbox-row group-choice">
      <input type="checkbox" v-model="groups" :value="filters.taskgroup">
      授权整个分组「{{ filters.taskgroup }}」，包括今后加入的任务
    </label>
    <div class="bar">
      <span>{{ loading ? '正在读取任务…' : '共 ' + total + ' 个任务' }} · 勾选仅调整单项授权</span>
      <ReviewPager :model-value="page" :total="total" :size="10" label="授权任务分页" @update:model-value="read($event, false)" />
    </div>
    <p v-if="error" role="alert" class="inline-alert danger">读取任务失败。{{ error }} 请重新筛选。</p>
    <p v-else-if="!loading && !items.length" class="hint">没有符合条件的任务，可在下方手动编辑范围。</p>
    <div v-else class="items" :aria-busy="loading">
      <label v-for="item in items" :key="item.id" class="item">
        <input type="checkbox" v-model="tasks" :value="item.id">
        <span class="identity">
          <strong :title="item.name">{{ item.name }}</strong>
          <span :title="item.id">{{ item.id }}</span>
        </span>
        <span class="group" :title="item.group_name">{{ item.group_name || '未分组' }}</span>
        <span v-if="groups.includes(item.group_name)" class="tag warning">分组覆盖</span>
        <span v-else-if="tasks.includes(item.id)" class="tag info">单项指定</span>
      </label>
    </div>
  </div>
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue';
import { api } from '../api';
import ReviewPager from './ReviewPager.vue';
const tasks = defineModel('tasks', { type: Array, required: true });
const groups = defineModel('groups', { type: Array, required: true });
const available = ref([]), groupError = ref(''), filters = reactive({ taskid: '', taskname: '', taskgroup: '' });
const options = computed(() => [...new Set([...available.value, ...groups.value, filters.taskgroup].filter(Boolean))]);
const items = ref([]), page = ref(1), total = ref(0), loading = ref(false), error = ref('');
let sequence = 0, applied = {};
async function readGroups() {
  groupError.value = '';
  try {
    const result = await api.groups();
    if (!Array.isArray(result)) throw new Error('分组列表无效。');
    available.value = result;
  } catch (e) { groupError.value = e.message; }
}
async function read(currentPage, searching = true) {
  const request = ++sequence;
  if (searching) applied = { ...filters };
  loading.value = true;
  error.value = '';
  items.value = [];
  try {
    const data = await api.taskState({ ...applied, currentPage, pagesize: 10 });
    if (request !== sequence) return;
    if (!Array.isArray(data.items)) throw new Error('任务列表无效。');
    // The task catalog can shrink between page requests.
    const lastPage = Math.max(1, Math.ceil(data.total / 10));
    if (currentPage > lastPage) return read(lastPage, false);
    items.value = data.items;
    total.value = data.total;
    page.value = currentPage;
  } catch (e) {
    if (request === sequence) { error.value = e.message; total.value = 0; }
  } finally {
    if (request === sequence) loading.value = false;
  }
}
function clear() {
  Object.assign(filters, { taskid: '', taskname: '', taskgroup: '' });
  read(1);
}
onMounted(() => { readGroups(); read(1); });
onBeforeUnmount(() => { sequence++; });
</script>

<style scoped>
.picker { display: grid; gap: 10px; grid-template-columns: minmax(0, 1fr); }
.filters, .bar { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.filters .input, .filters .select { flex: 1 1 150px; min-width: 0; }
.group-choice { color: var(--warning-ink); }
.bar, .item { font-size: 13px; color: var(--muted-strong); }
.bar { justify-content: space-between; }
.item { display: grid; align-items: center; grid-template-columns: auto minmax(0, 1fr) minmax(0, 25%) 78px; gap: 10px; padding: 9px; border-top: 1px solid var(--line); cursor: pointer; }
.item:hover, .item:focus-within { background: var(--row-hover); }
.identity { display: grid; gap: 3px; min-width: 0; }
.identity strong { color: var(--ink); }
.identity span { font-size: 12px; }
.identity > *, .group { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.item .tag { justify-self: end; }
@container access (max-width: 600px) {
  .item { grid-template-columns: auto minmax(0,1fr) auto; gap: 6px; }
  .identity { grid-column: 2 / -1; }
  .group { grid-column: 2; }
}
</style>
