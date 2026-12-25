<template>
  <ModalShell :open="modelValue.open" :label="modelValue.title" :described-by="descriptionId" panel-class="confirm-modal" backdrop-class="confirm-backdrop" @close="dismiss">
      <header class="modal-head">
        <div>
          <p class="eyebrow">{{ modelValue.eyebrow || '高风险操作' }}</p>
          <h3>{{ modelValue.title }}</h3>
        </div>
        <button class="btn icon-only" type="button" title="关闭" aria-label="关闭" @click="dismiss"><ActionIcon name="close" /></button>
      </header>
      <div :id="descriptionId" class="modal-body confirm-body">
        <p>{{ modelValue.message }}</p>
        <ul v-if="modelValue.details?.length" class="confirm-details">
          <li v-for="detail in modelValue.details" :key="detail">{{ detail }}</li>
        </ul>
      </div>
      <footer class="confirm-footer">
        <button class="btn" type="button" data-dialog-initial @click="cancel">{{ modelValue.cancelText || '取消' }}</button>
        <button class="btn" :class="modelValue.danger ? 'danger' : 'primary'" type="button" @click="confirm">
          {{ modelValue.confirmText || '确认执行' }}
        </button>
      </footer>
  </ModalShell>
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
import { useId } from 'vue';
import ModalShell from './ModalShell.vue';
const descriptionId = useId();
const props = defineProps({
  modelValue: { type: Object, required: true },
});

const emit = defineEmits(['resolve']);

function cancel() {
  emit('resolve', false);
}

function dismiss() { emit('resolve', null); }

function confirm() {
  emit('resolve', true);
}
</script>
