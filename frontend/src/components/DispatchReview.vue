<template>
  <Teleport to="body">
    <ModalShell :open="active" label="核对执行" panel-class="dispatch-review" @close="close">
      <header class="modal-head">
        <h3>核对执行</h3>
        <button type="button" class="btn icon-only" aria-label="关闭核对" :disabled="busy" @click="close"><ActionIcon name="close" /></button>
      </header>
      <form class="modal-body review-form" aria-label="核对派发请求" @submit.prevent="submit('check')">
        <div class="evidence">
          <strong>{{ item.task_name || item.pid }}</strong>
          <div class="mono hint">{{ item.pid }} · {{ displayDateTime(item.created_at) }}</div>
          <div>请求编号 <span class="mono">{{ item.id }}</span></div>
          <p v-if="item.message">{{ item.message }}</p>
          <p class="hint">核对期间暂停自动刷新。匹配记录和人工结案均不会启动任务。</p>
        </div>
        <label>已有执行编号（选填）
          <input v-model.trim="runId" class="input" data-dialog-initial maxlength="32" autocomplete="off"
            :disabled="busy" placeholder="留空以按请求编号查找" @input="checked = false; message = ''">
        </label>
        <div class="filter-actions">
          <button type="submit" class="btn primary" :disabled="busy">匹配执行记录</button>
          <button type="button" class="btn" :disabled="busy" @click="close">收起</button>
        </div>
        <p v-if="message" role="status">{{ message }}</p>
        <details v-if="checked">
          <summary>记录人工核对结果</summary>
          <label>处理说明<textarea v-model.trim="note" class="input" rows="2" maxlength="500" placeholder="填写已检查的业务结果和处理决定"></textarea></label>
          <button type="button" class="btn" :disabled="busy || !note" @click="submit('close')">人工结案</button>
        </details>
      </form>
    </ModalShell>
  </Teleport>
</template>

<script setup>
import { ref } from 'vue';
import ActionIcon from './ActionIcon.vue';
import ModalShell from './ModalShell.vue';
import { displayDateTime } from '../timebase';
import { api } from '../api';

const props = defineProps({ active: Boolean, item: { type: Object, required: true }, confirm: { type: Function, required: true } });
const emit = defineEmits(['close', 'resolved']);
const runId = ref(''), note = ref(''), message = ref('');
const busy = ref(false), checked = ref(false);
function close() {
  if (!busy.value) emit('close');
}

async function submit(action) {
  if (busy.value) return;
  if (action === 'close' && !await props.confirm({
    title:'人工结案', message:'将保存处理说明并关闭此次待核对请求。此操作不会启动任务。', confirmText:'保存并结案',
  })) return;
  busy.value = true;
  try {
    const result = await api.reconcileDispatch({id:props.item.id, action, run_id:action === 'check' ? runId.value : '', note:note.value});
    if (result.status === 'unknown') {
      checked.value = true;
      message.value = result.message;
    } else {
      emit('resolved', result);
    }
  } catch (error) {
    message.value = error.message;
  } finally {
    busy.value = false;
  }
}
</script>

<style scoped>
:global(.modal.dispatch-review) { width: min(570px, 100%); }
.review-form, .review-form label, .review-form details[open], .evidence {
  display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; overflow-wrap: anywhere;
}
.evidence { gap: 5px; padding-bottom: 12px; border-bottom: 1px solid var(--line); font-size: 13px; }
.evidence strong { font-size: 16px; color: var(--ink-strong); }
.evidence .mono { font-size: 12px; }
.review-form p, .review-form .filter-actions { margin: 0; }
.review-form .input { width: 100%; min-width: 0; }
.review-form summary { cursor: pointer; }
</style>
