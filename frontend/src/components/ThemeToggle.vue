<template>
  <button
    class="btn ghost icon-only theme-toggle"
    type="button"
    aria-label="亮色主题"
    :title="light ? '切换到深色主题' : '切换到亮色主题'"
    :aria-pressed="light"
    @click="$emit('toggle')"
  >
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true">
      <template v-if="light">
        <circle cx="12" cy="12" r="4" />
        <path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4m11.2 11.2L19 19M5 19l1.4-1.4M17.6 6.4 19 5" />
      </template>
      <path v-else d="M21 14A9.4 9.4 0 0 1 10 3a9.2 9.2 0 1 0 11 11Z" />
    </svg>
  </button>
</template>

<script setup>
defineProps({ light: Boolean });
defineEmits(['toggle']);
</script>

<style scoped>
.theme-toggle { flex: none; }
.theme-toggle svg { width: 18px; height: 18px; color: var(--brand); }
</style>
