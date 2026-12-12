<template>
  <section v-if="embedded && open" class="embedded-workspace"><slot /></section>
  <div v-else-if="open" ref="backdrop" class="modal-backdrop" :class="[backdropClass, { 'drawer-backdrop': drawer }]" @click.self="$emit('close')">
    <section ref="panel" class="modal glass-surface glass-floating" :class="[panelClass, { 'modal-drawer': drawer }]" role="dialog" aria-modal="true" :aria-label="label" :aria-describedby="describedBy" tabindex="-1">
      <slot />
    </section>
  </div>
</template>
<script setup>
import { nextTick, ref, watch } from 'vue';
import { dialogStack, enterDialog, leaveDialog } from '../dialogStack';

const props = defineProps({
  open: Boolean, embedded: Boolean, drawer: Boolean,
  label: { type: String, required: true }, describedBy: String,
  panelClass: String, backdropClass: String,
});
const emit = defineEmits(['close']);
const backdrop = ref(null), panel = ref(null);

function focusable() {
  const selector = 'button, a[href], input, select, textarea, summary, [tabindex]';
  return [...panel.value.querySelectorAll(selector)].filter(el =>
    el.tabIndex >= 0 && !el.matches(':disabled') && !el.closest('[inert]') &&
    el.getClientRects().length && getComputedStyle(el).visibility === 'visible');
}

function keydown(event) {
  if (dialogStack.at(-1) !== backdrop.value || event.defaultPrevented ||
      event.isComposing || event.keyCode === 229 || event.ctrlKey || event.altKey || event.metaKey) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    if (!event.repeat) emit('close');
    return;
  }
  if (event.key !== 'Tab') return;
  const items = focusable(), first = items[0], last = items.at(-1);
  const active = document.activeElement;
  if (first && panel.value.contains(active) && active !== panel.value &&
      active !== (event.shiftKey ? first : last)) return;
  event.preventDefault();
  const target = event.shiftKey ? last : first;
  (target || panel.value).focus();
}

watch(() => props.open && !props.embedded, async (open, _, onCleanup) => {
  if (!open || typeof document === 'undefined') return;
  const origin = document.activeElement;
  let root, disposed = false;
  onCleanup(() => {
    disposed = true;
    if (!root) return;
    document.removeEventListener('keydown', keydown);
    leaveDialog(root);
  });
  await nextTick();
  if (disposed || !backdrop.value || !panel.value) return;
  root = backdrop.value;
  enterDialog(root, origin);
  // 冒泡阶段再接管，允许内部菜单或输入控件优先消费按键。
  document.addEventListener('keydown', keydown);
  const target = panel.value.querySelector('[data-dialog-initial]') || panel.value;
  target.focus({ preventScroll: props.drawer });
}, { immediate: true });
</script>

<style scoped>
.modal-backdrop.drawer-backdrop {
  display: flex;
  align-items: stretch;
  justify-content: flex-end;
  padding: 12px;
  overflow: hidden;
}
.modal.modal-drawer {
  width: min(var(--drawer-width, 1200px), 100%);
  height: calc(100dvh - 24px);
  max-height: calc(100dvh - 24px);
}
@media (max-width: 600px) {
  .modal-backdrop.drawer-backdrop { padding: 0; }
  .modal.modal-drawer { height: 100dvh; max-height: 100dvh; border-radius: 0; }
}
</style>
