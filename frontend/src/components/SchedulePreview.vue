<template>
  <section class="schedule-preview" tabindex="-1" aria-label="未来执行时间" :aria-busy="previewLoading">
    <div class="preview-head">
      <div>
        <strong>未来执行时间</strong>
        <span class="preview-zone">北京时间</span>
      </div>
      <span v-if="previewLoading" class="tag info">计算中</span>
      <span v-else-if="!enabled" class="tag info">仅预览 · 自动调度关闭</span>
      <span v-else class="tag success">按当前规则推算</span>
    </div>
    <p v-if="problem" id="schedule-rule-error" class="preview-problem" role="alert">{{ problem }}</p>
    <template v-else>
      <p class="preview-rule">{{ rule }}</p>
      <div v-if="previewError" class="inline-alert danger" role="alert">
        <strong>预览失败</strong>
        <span>{{ previewError }}</span>
        <button type="button" class="btn" @click="$emit('retry')">重新预览</button>
      </div>
      <p v-else-if="previewLoading" class="hint" role="status">正在计算执行时间…</p>
      <p v-else-if="!preview.length" class="hint">当前规则没有未来执行时间。</p>
      <template v-else>
        <ul class="preview-times" aria-label="预计时间列表">
          <li v-for="item in times" :key="item.datetime" class="preview-time">
            <strong>{{ item.date }}</strong>
            <span>{{ item.time }}</span>
          </li>
        </ul>
        <button
          v-if="preview.length > limit" type="button" class="preview-expand"
          :aria-expanded="expanded" @click="expanded = !expanded"
        >{{ expanded ? '收起预览' : `查看全部 ${preview.length} 次` }}</button>
      </template>
    </template>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue';

const props = defineProps({
  enabled: Boolean,
  rule: String,
  problem: String,
  preview: { type: Array, default: () => [] },
  previewLoading: Boolean,
  previewError: String,
});
defineEmits(['retry']);
const limit = 5;
const expanded = ref(false);
const times = computed(() => expanded.value ? props.preview : props.preview.slice(0, limit));
watch(() => props.preview, () => { expanded.value = false; });
</script>

<style scoped>
.schedule-preview { gap: 8px; min-width: 0; overflow-wrap: anywhere; scroll-margin-top: 10px; }
.preview-head { flex-wrap: wrap; gap: 6px; }
.preview-zone { font-size: 12px; margin-left: 10px; color: var(--muted); }
.preview-rule, .preview-problem { margin: 0; font-weight: 600; font-variant-numeric: tabular-nums; }
.preview-rule { color: var(--brand-strong); }
.preview-problem { color: var(--danger); }
.preview-time { padding: 10px 8px; font-variant-numeric: tabular-nums; }
.preview-time:first-child { border-color: var(--brand); background: var(--accent-soft); }
.preview-expand {
  justify-self: start; font-size: 12px; font-weight: 600; padding: 5px 0;
  color: var(--brand-strong); background: transparent; border: 0;
}
.preview-expand:hover { text-decoration: underline; }
.inline-alert .btn { justify-self: start; }
</style>
