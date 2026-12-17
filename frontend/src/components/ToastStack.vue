<template>
  <div class="toast-root" aria-live="polite" aria-relevant="additions text">
    <div v-for="item in items" :key="item.id" class="toast glass-surface glass-floating"
      :class="item.type" aria-atomic="true"
      @mouseenter="updateTimer(item, 'hover', true)" @mouseleave="updateTimer(item, 'hover', false)"
      @focusin="updateTimer(item, 'focused', true)" @focusout="updateTimer(item, 'focused', false)">
      <svg viewBox="0 0 20 20" aria-hidden="true">
        <circle cx="10" cy="10" r="8"/>
        <path :d="item.type === 'success' ? 'm6 10 3 3 5-6' : 'M10 6v5m0 3v.1'"/>
      </svg>
      <div>
        <strong>{{ item.title }}<small v-if="item.count > 1"> · {{ item.count }} 次</small></strong>
        <span v-if="item.message">{{ item.message }}</span>
      </div>
      <button class="dismiss" type="button" :aria-label="'关闭提示 ' + item.title"
        @click="dismiss(item)" @keydown.esc.stop.prevent="dismiss(item)">×</button>
    </div>
  </div>
</template>

<script setup>
import { onBeforeUnmount, ref } from 'vue';

const items = ref([]);
let serial = 0;
function dismiss(item) {
  clearTimeout(item.timer);
  items.value = items.value.filter(row => row.id !== item.id);
}
function clear() {
  items.value.forEach(item => clearTimeout(item.timer));
  items.value = [];
}
function updateTimer(item, reason, value) {
  clearTimeout(item.timer);
  if (reason) item[reason] = value;
  if (!item.hover && !item.focused && items.value.includes(item)) {
    item.timer = window.setTimeout(() => dismiss(item), item.type === 'error' ? 8000 : 4200);
  }
}
function show(type, title, message) {
  message = String(message || '');
  let item = items.value.find(row => row.type === type && row.title === title && row.message === message);
  if (item) {
    item.count++;
  } else {
    if (items.value.length === 3) dismiss(items.value.find(row => !row.focused && !row.hover) || items.value[0]);
    items.value.push({ id: ++serial, type, title, message, count: 1 });
    item = items.value.at(-1);
  }
  updateTimer(item);
}
defineExpose({ show, clear });
onBeforeUnmount(clear);
</script>

<style scoped>
.toast-root {
  display: flex;
  flex-direction: column;
  width: min(380px, calc(100% - 32px));
  max-height: 40dvh;
}
.toast.glass-surface {
  display: grid;
  width: 100%;
  min-height: 58px;
  grid-template-columns: 20px minmax(0, 1fr) 32px;
  grid-template-rows: minmax(0, 1fr);
  gap: 10px;
  align-items: start;
  padding: 12px 10px 12px 14px;
  overflow-wrap: anywhere;
  font-size: 13px;
}
.toast svg {
  width: 20px;
  margin-top: 2px;
  fill: none;
  stroke: var(--brand);
  stroke-width: 1.7;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.error svg { stroke: var(--danger); }
.success svg { stroke: var(--success); }
@media (prefers-reduced-motion: no-preference) {
  .toast { animation: toast-enter 200ms var(--ease-out); }
  @keyframes toast-enter { from { transform: translateY(10px); opacity: 0; } }
}
.toast strong { line-height: 22px; font-size: 14px; }
.toast small { font-size: 12px; font-weight: 500; color: var(--muted-strong); }
.toast > div { align-self: stretch; min-height: 0; max-height: 20dvh; overflow: auto; overscroll-behavior: contain; }
.toast span { color: var(--muted-strong); }
.dismiss {
  border: 0;
  border-radius: var(--radius);
  color: var(--muted);
  background: transparent;
  width: 32px;
  height: 32px;
  padding: 0;
  font-size: 20px;
}
.dismiss:hover, .dismiss:focus-visible { color: var(--ink); background: var(--button-bg); }
@media (max-height: 600px) {
  .toast-root { max-height: max(48dvh, 164px); gap: 4px; }
  .toast.glass-surface { min-height: 46px; padding-block: 6px; }
}
</style>
