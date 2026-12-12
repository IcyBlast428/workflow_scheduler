<template>
  <span class="task-outcome" :class="tone">
    <svg viewBox="0 0 16 16" aria-hidden="true">
      <circle cx="8" cy="8" r="6.3" />
      <path v-if="tone === 'success'" d="m5.2 8 1.9 1.9 3.8-4" />
      <path v-else-if="tone === 'danger'" d="M8 4.8v3.8m0 2.3v.1" />
      <path v-else d="M5.6 8h4.8" />
    </svg>
    {{ state == null || state === '' ? '暂无记录' : exitLabel(state) }}
  </span>
</template>

<script setup>
import { computed } from 'vue';
import { exitLabel, exitClass } from '../executionLabels.js';
const props = defineProps({ state: [Number, String] });
const tone = computed(() => exitClass(props.state));
</script>

<style scoped>
.task-outcome { display: inline-flex; gap: 5px; align-items: center; font-size: 13px; font-weight: 500; color: var(--muted); overflow-wrap: anywhere; }
svg { width: 15px; height: 15px; flex: none; fill: none; stroke: currentColor; stroke-width: 1.55; stroke-linecap: round; stroke-linejoin: round; }
.success { color: var(--success); }
.danger { color: var(--danger); }
</style>
