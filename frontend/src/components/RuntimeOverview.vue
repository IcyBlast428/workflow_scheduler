<template>
  <button v-if="triggerLabel" type="button" class="btn attention-trigger"
    :class="{ warning: pendingCount > 0 || error }" aria-haspopup="dialog" :aria-expanded="open" @click="open = true">
    {{ triggerLabel }}
  </button>
  <Teleport to="body">
    <ModalShell :open="open" label="需要处理" drawer panel-class="attention-drawer" @close="closeDrawer">
      <header class="modal-head">
        <h3>需要处理</h3>
        <div class="modal-actions">
          <button type="button" class="btn" :disabled="loading" @click="refreshLoop.refresh()">刷新</button>
          <button type="button" class="btn icon-only" aria-label="关闭" @click="closeDrawer"><ActionIcon name="close" /></button>
        </div>
      </header>
      <div class="modal-body attention-body">
        <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
        <template v-else>
          <div v-if="schedulerUnhealthy" class="attention-scheduler inline-alert warning">
            <p><strong>调度器异常</strong> · {{ data.scheduler.message || '心跳异常或尚未就绪' }}</p>
            <button v-if="canManage" type="button" class="btn subtle" @click="navigate('admin')">查看运行状态</button>
          </div>
          <ul v-if="issues.length" class="attention-list">
            <li v-for="item in issues" :key="noteKey(item)">
              <div>
                <strong>{{ item.title }}</strong>
                <p v-if="item.message">{{ item.message }}</p>
                <small v-if="item.time" class="muted">{{ displayDateTime(item.time) }}</small>
                <p v-if="item.resolution?.note">
                  {{ item.active ? '已记录，仍待核对' : '已处理' }} · {{ item.resolution.note }}<template v-if="item.resolution.actor"> · {{ item.resolution.actor }}</template>
                </p>
                <p v-if="item.can_annotate === false" class="hint">记录过多或列表有变化，请进入详情逐项核对。</p>
              </div>
              <div v-if="item.run_id || item.pid || canManage" class="filter-actions">
                <button v-if="item.run_id" type="button" class="btn subtle" @click="navigate('execution', item.run_id)"><ActionIcon name="log" />查看执行</button>
                <button v-else-if="item.pid" type="button" class="btn subtle" @click="navigate('detail', item.pid)"><ActionIcon name="task" />查看任务</button>
                <template v-else-if="canManage && item.key === 'queue-expired'">
                  <button type="button" class="btn subtle" @click="navigate('investigate', {target:'queue', status:'expired', window_end:item.window_end})">查看等待超时</button>
                  <button type="button" class="btn subtle" @click="navigate('investigate', {target:'queue', status:'rejected', window_end:item.window_end})">查看未接收</button>
                </template>
                <button v-else-if="canManage && item.key.startsWith('queue-')" type="button" class="btn subtle"
                  @click="navigate('investigate', { target:'queue', status:item.key.startsWith('queue-backlog-') || item.key === 'queue-resource' ? 'pending' : item.key.slice(6) })">查看队列</button>
                <button v-else-if="canManage && item.key.startsWith('alerts-')" type="button" class="btn subtle"
                  @click="navigate('investigate', { target:'alerts', status:item.key.slice(7) })">查看通知</button>
                <button v-else-if="canManage" type="button" class="btn subtle" @click="navigate('admin')">平台设置</button>
                <button v-if="canManage && item.can_annotate !== false && !item.resolution?.note" type="button" class="btn" :disabled="saving"
                  @click="openResolution(noteKey(item))">记录处理结果</button>
              </div>
              <form v-if="canManage && resolving === noteKey(item)" class="attention-resolution" @submit.prevent="resolve(noteKey(item))">
                <small v-if="item.active">说明仅关联本次异常。请在对应页面核对结果，保存说明不会解除异常。</small>
                <input v-model.trim="note" class="input" aria-label="异常处理说明" maxlength="1000" :disabled="saving">
                <button type="submit" class="btn" :disabled="saving || !note">保存处理结果</button>
                <p v-if="resolutionError" class="inline-alert danger" role="alert">{{ resolutionError }}</p>
              </form>
            </li>
          </ul>
          <p v-if="data.truncated" class="hint">仅显示优先级较高的事项，更多详情请查看执行队列、通知和执行记录。</p>
          <p v-else-if="!schedulerUnhealthy && !issues.length" class="hint">当前没有待处理事项。</p>
        </template>
      </div>
    </ModalShell>
  </Teleport>
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
import { computed, nextTick, onBeforeUnmount, ref } from 'vue';
import ModalShell from './ModalShell.vue';
import { api } from '../api';
import { useRefreshLoop } from '../composables/useRefreshLoop.js';
import { displayDateTime } from '../timebase.js';

defineProps({ canManage: Boolean });
const emit = defineEmits(['detail', 'execution', 'admin', 'investigate']);

const open = ref(false);
const data = ref({});
const error = ref('');
const loading = ref(false);
const resolving = ref('');
const note = ref('');
const saving = ref(false);
const resolutionError = ref('');
const issues = computed(() => data.value.issues || []);
const noteKey = item => item.resolution_key || item.key;
const schedulerUnhealthy = computed(() => data.value.scheduler?.healthy === false);
const pendingCount = computed(() => issues.value.filter(item => item.active || !item.resolution?.note).length
  + Number(schedulerUnhealthy.value && !issues.value.some(item => item.key === 'scheduler-progress')));
const triggerLabel = computed(() => {
  if (error.value) return '运行状态读取失败';
  if (pendingCount.value) return `待处理 ${pendingCount.value}${data.value.truncated ? '+' : ''} 项`;
  if (data.value.truncated) return '查看更多事项';
  return issues.value.length ? `已处理 ${issues.value.length} 项` : '';
});
let stopped = false;

function closeDrawer() {
  open.value = false;
  resolving.value = '';
  note.value = '';
  resolutionError.value = '';
}

async function navigate(event, target) {
  closeDrawer();
  await nextTick();
  emit(event, target);
}

async function load() {
  loading.value = true;
  try {
    const result = await api.attention();
    if (!stopped) {
      data.value = result;
      if (resolving.value && !issues.value.some(item => noteKey(item) === resolving.value)) {
        resolving.value = '';
        note.value = '';
      }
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
.attention-trigger { white-space: nowrap; min-height: 34px; padding: 6px 10px; font-size: 13px; }
.attention-body { overscroll-behavior: contain; }
.attention-body > .hint { margin: 8px 0 0; }
.attention-scheduler p { margin: 0; }
.attention-list { margin: 0; padding: 0; list-style: none; }
.attention-list > li { display: grid; gap: 8px; padding-block: 14px; overflow-wrap: anywhere; }
.attention-list > li + li { border-top: 1px solid var(--line); }
.attention-list p { margin: 4px 0; color: var(--muted); font-size: 13px; }
.attention-resolution { display: flex; flex-wrap: wrap; gap: 8px; }
.attention-resolution small { flex-basis: 100%; color: var(--muted-strong); }
.attention-resolution .input { flex: 1 1 200px; min-width: 0; }
.attention-resolution .inline-alert { flex-basis: 100%; color: var(--danger); }
</style>
