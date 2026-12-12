<template>
  <div class="bindings" ref="panel">
    <div class="binding-head">
      <strong>任务目录与已发布提交 <span>{{ bindings.length }} / 100</span></strong>
      <button class="btn" type="button" :disabled="bindings.length >= 100" @click="add">添加任务绑定</button>
    </div>
    <p class="hint">目录改名或移动时，绑定原任务可保留编号。{{ bindings.length >= 100 ? '手工绑定已达上限，仍可自动发现新任务。' : '' }}</p>
    <div v-if="bindings.length > size" class="binding-head">
      <select aria-label="定位任务绑定" class="select" value="" @change="locate(Number($event.target.value)); $event.target.value = ''">
        <option disabled value="">按编号定位绑定…</option>
        <option v-for="(task, index) in bindings" :key="index" :value="index">{{ index+1 }} · {{ task.pid || '未选择' }} · {{ task.path }}</option>
      </select>
      <ReviewPager label="任务绑定分页" v-model="page" :total="bindings.length" :size="size" />
    </div>
    <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
    <div v-for="(task, i) in visible" :key="offset + i" class="gitlab-binding">
      <label>任务编号<select v-model="task.pid" class="select" required>
        <option value="">选择任务</option>
        <option v-for="item in tasks" :key="item.pid" :value="item.pid">{{ item.task_name }} · {{ item.pid }}</option>
        <option v-if="task.pid && !known.has(task.pid)" :value="task.pid">{{ task.pid }}</option>
      </select></label>
      <label>仓库中的任务目录<input v-model.trim="task.path" class="input" required maxlength="500" placeholder="app/jobs/group/job" /></label>
      <label>当前已发布提交<input v-model.trim="task.commit" class="input" maxlength="64" placeholder="完整提交 SHA" /></label>
      <button type="button" class="btn" :aria-label="'移除任务绑定 ' + (offset + i + 1)" @click="remove(offset + i)">移除</button>
    </div>
  </div>
</template>
<script setup>
import { computed, nextTick, ref } from 'vue';
import ReviewPager from './ReviewPager.vue';
const props = defineProps({tasks: {type:Array, required:true}});
const bindings = defineModel({type:Array, required:true});
const size = 10;
const page = ref(1), error = ref(''), panel = ref(null);
const offset = computed(() => (page.value - 1) * size);
const visible = computed(() => bindings.value.slice(offset.value, offset.value + size));
const known = computed(() => new Set(props.tasks.map(item => item.pid)));
async function locate(index, field = 0) {
  page.value = Math.floor(index / size) + 1;
  await nextTick();
  const row = panel.value?.querySelectorAll('.gitlab-binding')[index % size];
  row?.querySelectorAll('select, input')[field]?.focus();
}
function add() {
  if (bindings.value.length >= 100) return;
  bindings.value.push({pid:'', path:'', commit:''});
  locate(bindings.value.length - 1);
}
function remove(index) {
  bindings.value.splice(index, 1);
  page.value = Math.max(1, Math.min(page.value, Math.ceil(bindings.value.length / size)));
  error.value = '';
}
// Browser validation only sees the mounted page. Check the entire draft before saving.
function validate() {
  error.value = '';
  const ids = new Set(), paths = [];
  for (const [index, task] of bindings.value.entries()) {
    const path = task.path.trim().replace(/\/+$/, '');
    let problem, field = 0;
    if (!task.pid) problem = '请选择任务';
    else if (ids.has(task.pid)) problem = '该任务已绑定其他目录';
    else if (!path || path.startsWith('/') || /[:\\]/.test(path) || path.split('/').some(part => ['.', '..', '.git'].includes(part))) {
      problem = '请填写有效的仓库相对路径';
      field = 1;
    } else if (paths.some(prev => prev === path || path.startsWith(prev + '/') || prev.startsWith(path + '/'))) {
      problem = '目录重复或互相包含';
      field = 1;
    } else if (task.commit && !/^(?:[a-f\d]{40}|[a-f\d]{64})$/.test(task.commit)) {
      problem = '请填写完整的小写提交 SHA 或留空';
      field = 2;
    }
    if (problem) {
      error.value = '第 ' + (index + 1) + ' 项绑定，' + problem + '。';
      locate(index, field);
      return false;
    }
    ids.add(task.pid);
    paths.push(path);
  }
  return true;
}
defineExpose({validate});
</script>
<style scoped>
.bindings { margin-block: 24px 16px; min-width: 0; }
.binding-head { display: flex; align-items: center; gap: 12px; justify-content: space-between; flex-wrap: wrap; }
.binding-head strong span, .hint { font-size: 12px; color: var(--muted); font-weight: normal; }
.binding-head > .select { width: min(100%, 320px); min-width: 0; font-size: 13px; }
.gitlab-binding { display: grid; grid-template-columns: 1fr 1fr 1.2fr auto; align-items: end; gap: 10px; padding: 14px 0; border-bottom: 1px solid var(--line); }
.gitlab-binding label { display: grid; min-width: 0; gap: 6px; font-size: 13px; }
.gitlab-binding select, .gitlab-binding input { min-width: 0; }
@media (max-width:1100px) { .gitlab-binding { grid-template-columns: repeat(2,minmax(0,1fr)); } }
@media (max-width:650px) { .gitlab-binding { grid-template-columns: minmax(0,1fr); } }
</style>
