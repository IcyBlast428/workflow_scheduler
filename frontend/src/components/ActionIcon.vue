<template>
  <svg class="action-icon" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
    <path :d="paths[name]" />
  </svg>
</template>

<script>
const paths = {
  history: 'M3 8a7.2 7.2 0 1 1 .6 5.4M3 3.5V8h4.5M10 6v4l2.8 1.8',
  log: 'M5 2.5h6L16 7v9a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 16V4A1.5 1.5 0 0 1 5 2.5ZM11 2.5V7h5M7 10.5h5.5M7 14h4',
  task: 'm2.5 5 1.6 1.7L7.5 3M10 5.5h7.5m-15 8 1.6 1.7 3.4-3.7M10 14h7.5',
  list: 'M3 5h.5M7 5h10M3 10h.5M7 10h10M3 15h.5M7 15h10',
  retry: 'M17 8a7.2 7.2 0 1 0-.6 5.4M17 3.5V8h-4.5',
  copy: 'M7 7h10v10H7zM13 4V2.5H2.5V13H4',
  code: 'm6 6-4 4 4 4m8-8 4 4-4 4M12 3 8 17',
  close: 'M5 5l10 10M15 5 5 15',
  add: 'M3 10h14M10 3v14',
  up: 'm5 12 5-5 5 5',
  down: 'm5 8 5 5 5-5',
  right: 'm8 5 5 5-5 5',
  back: 'M17 10H3m6-6-6 6 6 6',
  star: 'm10 2 2.45 5.15 5.55.76-4.03 3.93.98 5.62L10 14.8l-4.95 2.66.98-5.62L2 7.91l5.55-.76Z',
};
</script>

<script setup>
defineProps({ name: { type: String, required: true, validator: name => Object.hasOwn(paths, name) } });
</script>

<style scoped>
.action-icon {
  width: 16px;
  height: 16px;
  flex: none;
  vertical-align: middle;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.65;
  stroke-linecap: round;
  stroke-linejoin: round;
  pointer-events: none;
}
</style>
