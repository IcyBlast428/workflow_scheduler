<template>
  <button
    class="btn theme-toggle"
    type="button"
    :aria-pressed="light"
    @click="$emit('toggle')"
  >
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true">
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4m11.2 11.2L19 19M5 19l1.4-1.4M17.6 6.4 19 5" />
    </svg>
    亮色主题
  </button>
</template>

<script setup>
defineProps({ light: Boolean });
defineEmits(['toggle']);
</script>

<style scoped>
.theme-toggle { flex: none; gap: 6px; padding-inline: 10px; font-size: 13px; }
.theme-toggle svg { width: 17px; height: 17px; }
.theme-toggle[aria-pressed="true"] { color: var(--brand-strong); border-color: var(--brand); background: var(--brand-soft); }
</style>
