<template>
  <section v-if="error || schedulerUnhealthy || issues.length" class="panel attention-panel" aria-labelledby="dashboard-attention-heading">
    <div class="panel-head">
      <h2 id="dashboard-attention-heading">{{ error ? '运行状态读取失败' : '需要处理' }}</h2>
      <button type="button" class="btn" :disabled="loading" @click="refreshLoop.refresh()">刷新</button>
    </div>
    <div class="panel-body">
      <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
      <div v-else-if="schedulerUnhealthy" class="attention-scheduler">
        <p><strong>调度器异常</strong> · {{ data.scheduler.message || '心跳异常或尚未就绪' }}</p>
        <button v-if="canManage" type="button" class="btn" @click="$emit('admin')">运行维护</button>
      </div>
      <ul v-if="!error && issues.length" class="attention-list">
        <li v-for="item in issues" :key="item.key">
          <div>
            <strong>{{ item.title }}</strong>
            <p v-if="item.message">{{ item.message }}</p>
            <small v-if="item.time" class="muted">{{ displayDateTime(item.time) }}</small>
            <p v-if="item.resolution?.note">
              已处理：{{ item.resolution.note }}<template v-if="item.resolution.actor"> · {{ item.resolution.actor }}</template>
            </p>
          </div>
          <div v-if="item.run_id || item.pid || canManage" class="filter-actions">
            <button v-if="item.run_id" type="button" class="btn" @click="$emit('execution', item.run_id)">查看执行</button>
            <button v-else-if="item.pid" type="button" class="btn" @click="$emit('detail', item.pid)">查看任务</button>
            <button v-else-if="canManage && item.key.startsWith('queue-')" type="button" class="btn" @click="$emit('queue')">查看队列</button>
            <button v-else-if="canManage" type="button" class="btn" @click="$emit('admin')">运行维护</button>
            <button v-if="canManage && !item.resolution?.note" type="button" class="btn" :disabled="saving"
              @click="openResolution(item.key)">记录处理结果</button>
          </div>
          <form v-if="canManage && resolving === item.key" class="attention-resolution" @submit.prevent="resolve(item.key)">
            <input v-model.trim="note" class="input" aria-label="异常处理说明" maxlength="1000" :disabled="saving">
            <button type="submit" class="btn" :disabled="saving || !note">保存处理结果</button>
            <p v-if="resolutionError" class="inline-alert danger" role="alert">{{ resolutionError }}</p>
          </form>
        </li>
      </ul>
      <p v-if="!error && data.truncated" class="hint">更多记录可在执行记录中查询。</p>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref } from 'vue';
import { api } from '../api';
import { useRefreshLoop } from '../composables/useRefreshLoop.js';
import { displayDateTime } from '../timebase.js';

defineProps({ canManage: Boolean });
defineEmits(['detail', 'execution', 'admin', 'queue']);

const data = ref({});
const error = ref('');
const loading = ref(false);
const resolving = ref('');
const note = ref('');
const saving = ref(false);
const resolutionError = ref('');
const issues = computed(() => data.value.issues || []);
const schedulerUnhealthy = computed(() => data.value.scheduler?.healthy === false);
let stopped = false;

async function load() {
  loading.value = true;
  try {
    const result = await api.attention();
    if (!stopped) {
      data.value = result;
      error.value = '';
    }
  } catch (err) {
    if (!stopped) error.value = err.message;
    return false;
  } finally {
    if (!stopped) loading.value = false;
  }
}

function openResolution(key) {
  resolving.value = key;
  note.value = '';
  resolutionError.value = '';
}

async function resolve(key) {
  if (saving.value || !note.value) return;
  saving.value = true;
  resolutionError.value = '';
  try {
    await api.resolveIssue({ key, note: note.value });
    resolving.value = '';
    if (loading.value) await refreshLoop.refresh();
    await refreshLoop.refresh();
  } catch (err) {
    resolutionError.value = err.message;
  } finally {
    saving.value = false;
  }
}

const refreshLoop = useRefreshLoop({ load, interval: 30000 });
onBeforeUnmount(() => { stopped = true; });
</script>

<style scoped>
.attention-panel .panel-head { padding-block: 10px; }
.attention-panel .panel-body { gap: 10px; padding-block: 8px; }
.attention-panel .panel-body > p { margin: 4px 0; }
.attention-scheduler, .attention-list > li {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 16px;
  padding: 8px 0;
}
.attention-scheduler p { margin: 0; }
.attention-list { margin: 0; padding: 0; list-style: none; max-height: 360px; overflow-y: auto; }
.attention-list > li + li { border-top: 1px solid var(--line); }
.attention-list > li > div:first-child { flex: 1 1 260px; min-width: 0; overflow-wrap: anywhere; }
.attention-list p { margin: 4px 0; color: var(--muted); font-size: 13px; }
.attention-resolution { flex-basis: 100%; display: flex; flex-wrap: wrap; gap: 8px; }
.attention-resolution .input { flex: 1 1 200px; min-width: 0; }
.attention-resolution .inline-alert { flex-basis: 100%; }
</style>
