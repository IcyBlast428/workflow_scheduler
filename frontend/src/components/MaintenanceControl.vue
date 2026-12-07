<template>
  <section ref="root" class="maintenance-control" :class="{ compact, 'surface-card': !compact }" aria-label="执行维护模式" @keydown.esc="closeWithEscape">
    <div v-if="compact" class="maintenance-trigger">
      <strong v-if="!controlsOpen && (state.enabled || error)" class="maintenance-notice" role="status">{{ statusLabel }}</strong>
      <button ref="trigger" type="button" class="btn" :class="{ warning: state.enabled || error }" :aria-expanded="controlsOpen" :aria-controls="panelId" @click="controlsOpen = !controlsOpen">
        {{ controlsOpen ? '收起维护' : '维护操作' }}
      </button>
    </div>
    <div v-show="!compact || controlsOpen" :id="panelId" class="maintenance-panel" :class="{ 'surface-card': compact }">
      <div class="filter-actions">
        <strong>{{ statusLabel }}</strong>
        <button type="button" class="btn" :disabled="busy" @click="load">刷新状态</button>
        <button type="button" class="btn" :class="state.enabled ? 'primary' : 'warning'" :disabled="busy || state.revision == null" @click="toggle">
          {{ state.enabled ? '结束维护' : '进入维护' }}
        </button>
      </div>
      <button type="button" class="btn maintenance-expand" :aria-expanded="expanded || state.enabled" @click="expanded = !expanded">
        {{ expanded ? '收起说明' : '维护说明与原因' }}
      </button>
      <div v-show="expanded || state.enabled" class="maintenance-details">
        <p class="hint">运行中的任务继续完成。维护期间新触发的自动计划会取消；维护前已入队的请求保留，但等待期限继续计算，结束维护后在期限内继续派发。已超时或取消的计划不会自动补跑。</p>
        <input v-model="reason" class="input" aria-label="维护原因" placeholder="维护原因（可选）" maxlength="500" :disabled="busy">
        <p v-if="state.enabled" class="hint">{{ state.reason }} · {{ state.actor }} · {{ state.updated_at }}</p>
      </div>
      <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
      <p class="maintenance-active">活动执行 {{ state.active?.length ?? '—' }} 个{{ state.enabled && state.active?.length === 0 && state.reserved === 0 ? '，可以安排停止服务' : '' }}</p>
      <ul v-if="state.active?.length"><li v-for="run in state.active" :key="run.run_id">{{ run.task_name || run.pid }} · {{ run.status === 'running' ? '运行中' : '排队中' }}</li></ul>
    </div>
  </section>
</template>
<script setup>
import { computed, ref, onMounted, onBeforeUnmount, useId } from 'vue';
import {useRefreshLoop} from '../composables/useRefreshLoop.js';
import { api } from '../api';
const props=defineProps({compact:Boolean,confirm:{type:Function,required:true}});
const expanded=ref(false), controlsOpen=ref(false);
const root = ref(null), trigger = ref(null);
const panelId = useId();
const state=ref({}), reason=ref(''), error=ref(''), busy=ref(false);
const statusLabel = computed(() => {
  if (state.value.enabled) return '维护模式：暂停启动新执行';
  if (error.value) return '执行状态读取失败';
  return state.value.revision == null ? '正在读取执行状态…' : '执行接收正常';
});
function closeOutside(event) {
  if (controlsOpen.value && !busy.value && !root.value?.contains(event.target)) controlsOpen.value = false;
}
function closeWithEscape(event) {
  if (!controlsOpen.value || busy.value) return;
  event.preventDefault();
  event.stopPropagation();
  controlsOpen.value = false;
  trigger.value?.focus();
}
let alive=true, generation=0, pending=null;
function load(){if(pending)return pending;pending=fetchState().finally(()=>{pending=null;});return pending;}
async function fetchState() {
  if (busy.value) return;
  const seq=++generation;
  try {
    const value=await api.admission();
    if (alive && seq===generation) { state.value=value; error.value=''; }
  } catch (err) { if (alive && seq===generation) error.value=err.message;return false; }
}
async function toggle() {
  if (busy.value) return;
  busy.value=true; generation++;
  const enabled=!state.value.enabled, revision=state.value.revision;
  try {
    const confirmed=await props.confirm({
      title:enabled?'进入维护模式':'结束维护模式',
      message:enabled?'停止接受新的任务执行，等待运行中任务完成。':'恢复派发仍在等待期限内的已有请求；维护期间取消的计划不会自动补跑。',
      confirmText:enabled?'进入维护':'恢复执行', danger:enabled,
    });
    if (!confirmed || !alive) return;
    const value=await api.setAdmission({enabled,revision,reason:reason.value});
    if (alive) { state.value=value; error.value=''; }
  } catch (err) { if (alive) error.value=err.message; }
  finally { if (alive) busy.value=false; }
}
useRefreshLoop({load,enabled:()=>!busy.value});
onMounted(() => { if (props.compact) document.addEventListener('pointerdown', closeOutside); });
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', closeOutside);
  alive = false;
  generation++;
});
</script>
<style scoped>
.maintenance-control { margin-bottom: 16px; padding: 12px 16px; }
.maintenance-panel { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; }
.maintenance-details { order: 4; flex-basis: 100%; display: grid; gap: 12px; overflow-wrap: anywhere; }
.maintenance-active { margin-inline-start: auto !important; }
.maintenance-expand { font-size: 12px; }
.maintenance-control p { margin: 0; }
.maintenance-control.compact { position: relative; min-width: 0; margin: 0; padding: 0; font-size: 13px; }
.maintenance-trigger { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 6px 10px; }
.maintenance-trigger > button { flex: none; }
.maintenance-notice { color: var(--warning); }
.compact > .maintenance-panel {
  position: absolute;
  inset-block-start: calc(100% + 8px);
  inset-inline-end: 0;
  z-index: 1;
  width: min(400px, calc(100vw - 32px));
  max-height: min(65dvh, 460px);
  padding: 14px;
  overflow-y: auto;
  background: var(--panel);
  box-shadow: var(--shadow);
}
.compact .maintenance-panel > .filter-actions { flex-basis: 100%; }
.compact .maintenance-panel > .filter-actions > strong { flex-basis: 100%; }
.compact .maintenance-panel > ul { flex-basis: 100%; }
.compact .maintenance-details > input { min-width: 0; }
</style>
