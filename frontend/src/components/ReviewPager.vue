<template>
  <nav v-if="total > size" :aria-label="label" class="review-pages">
    <span>{{ (page - 1) * size + 1 }}–{{ Math.min(page * size, total) }} / {{ total }}</span>
    <button type="button" class="btn" :disabled="page <= 1" @click="page--">上一页</button>
    <select class="select" v-model.number="page" :aria-label="label + '页码'">
      <option v-for="n in Math.ceil(total / size)" :key="n" :value="n">第 {{ n }} 页</option>
    </select>
    <button type="button" class="btn" :disabled="page * size >= total" @click="page++">下一页</button>
  </nav>
</template>
<script setup>
defineProps({ total: Number, size: Number, label: String });
const page = defineModel({ type: Number, required: true });
</script>
<style scoped>
.review-pages { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; color: var(--muted-strong); font-size: 12px; }
.review-pages > span { margin-right: 6px; font-variant-numeric: tabular-nums; }
.review-pages .btn, .review-pages .select { padding: 5px 9px; min-height: 34px; }
.review-pages .select { width: auto; padding-right: 30px; }
</style>
