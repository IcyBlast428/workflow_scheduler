<template>
  <form class="surface-card review-form" aria-label="核对派发请求" @submit.prevent="submit('check')">
    <div><h3>核对派发请求 · {{ item.task_name }}</h3><div class="mono hint">{{ item.id }}</div></div>
    <label>已有执行编号（选填）<input ref="firstField" v-model.trim="runId" class="input" maxlength="32" autocomplete="off" placeholder="留空以按请求编号查找"></label>
    <div class="filter-actions">
      <button type="submit" class="btn primary" :disabled="busy">匹配执行记录</button>
      <button type="button" class="btn" :disabled="busy" @click="$emit('close')">收起</button>
    </div>
    <p v-if="message" role="status">{{ message }}</p>
    <details v-if="checked">
      <summary>记录人工核对结果</summary>
      <label>处理说明<textarea v-model.trim="note" class="input" rows="2" maxlength="500" placeholder="填写已检查的业务结果和处理决定"></textarea></label>
      <button type="button" class="btn" :disabled="busy || !note" @click="submit('close')">人工结案</button>
    </details>
  </form>
</template>
<script setup>
import { onMounted, ref } from 'vue';
import { api } from '../api';

const props = defineProps({item:{type:Object,required:true}, confirm:{type:Function,required:true}});
const emit = defineEmits(['close', 'resolved']);
const firstField = ref(null), runId = ref(''), note = ref(''), message = ref('');
const busy = ref(false), checked = ref(false);
onMounted(() => firstField.value?.focus());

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
.review-form,.review-form label,.review-form details[open]{display:grid;gap:10px}.review-form{padding:16px;max-width:640px}.review-form h3,.review-form p{margin:0}.review-form summary{cursor:pointer}
</style>
