<template>
  <section class="schedule-preview" aria-label="未来执行时间" :aria-busy="previewLoading">
    <div class="preview-head">
      <strong>未来执行时间</strong>
      <span v-if="previewLoading" class="tag info">计算中</span>
    </div>
    <div v-if="previewError" class="inline-alert danger">
      <strong>预览失败</strong>
      <span>{{ previewError }}</span>
    </div>
    <p v-else-if="!items.length" class="hint">暂无未来执行点</p>
    <ul v-else class="preview-times">
      <li v-for="item in items" :key="item.datetime" class="preview-time">
        <strong>{{ item.date }}</strong>
        <span>{{ item.time }}</span>
      </li>
    </ul>
  </section>
</template>

<script setup>
import { computed } from 'vue';

const props = defineProps({ preview: { type: Array, default: () => [] }, previewLoading: Boolean, previewError: String });
const items = computed(() => props.preview || []);
</script>
