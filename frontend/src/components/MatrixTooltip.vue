<template>
  <Teleport to="body">
    <div v-if="content" ref="popup" class="matrix-tooltip" role="tooltip">
      <strong>{{ content.title }}</strong>
      <span :class="content.tone">{{ content.detail }}</span>
      <small>{{ content.meta }}</small>
    </div>
  </Teleport>
</template>

<script setup>
import { nextTick, onBeforeUnmount, ref, shallowRef } from 'vue';

const content = shallowRef(null), popup = ref(null);
let anchor, point;
function hide() {
  if (!anchor) return;
  anchor = null;
  content.value = null;
  window.removeEventListener('scroll', onScroll, true);
  window.removeEventListener('resize', hide);
  document.removeEventListener('keydown', onKey);
}
function position() {
  if (!anchor || !popup.value) return;
  const rect = point || anchor.getBoundingClientRect();
  const { width, height } = popup.value.getBoundingClientRect();
  const gap = 10;
  const left = Math.min(document.documentElement.clientWidth - width - gap, rect.left + (rect.width - width) / 2);
  const top = rect.top > height + gap * 2 ? rect.top - gap - height : rect.bottom + gap;
  popup.value.style.left = Math.max(gap, left) + 'px';
  popup.value.style.top = Math.max(gap, Math.min(top, window.innerHeight - height - gap)) + 'px';
}
function onKey(event) {
  if (event.key === 'Escape') hide();
}
function onScroll() {
  // Keyboard navigation may scroll the cell into view after focus.
  if (anchor === document.activeElement) {
    const box = anchor.getBoundingClientRect();
    const viewport = anchor.closest('.recent-scroll, .heatmap-table')?.getBoundingClientRect();
    if (viewport && box.right > viewport.left && box.left < viewport.right && box.bottom > Math.max(0, viewport.top)
        && box.top < Math.min(window.innerHeight, viewport.bottom)) return position();
  }
  hide();
}
function show(element, value, pointer) {
  anchor = element;
  point = pointer ? { left: pointer.clientX, width: 0, top: pointer.clientY, bottom: pointer.clientY } : null;
  content.value = value;
  window.addEventListener('scroll', onScroll, true);
  window.addEventListener('resize', hide);
  document.addEventListener('keydown', onKey);
  nextTick(position);
}
onBeforeUnmount(hide);
defineExpose({ show, hide });
</script>

<style scoped>
.matrix-tooltip {
  position: fixed;
  z-index: 610;
  pointer-events: none;
  max-width: min(320px, calc(100vw - 32px));
  display: grid;
  gap: 4px;
  padding: 12px 14px;
  background: var(--panel);
  border: 1px solid var(--line-strong);
  color: var(--ink);
  box-shadow: var(--tooltip-shadow);
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.matrix-tooltip strong { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.matrix-tooltip small { font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; }
.matrix-tooltip .success { color: var(--success); }
.matrix-tooltip .failed { color: var(--danger); }
.matrix-tooltip .other { color: var(--warning-ink); }
</style>
