<template>
  <nav class="pagination" :aria-label="label" :aria-busy="busy">
    <span class="muted" role="status">{{ busy ? '正在读取第 ' + page + ' 页…' : exact ? `共 ${total} 条，第 ${page} / ${totalPages} 页` : `第 ${page} 页${hasMore ? '，后面还有记录' : '，已到最后一页'}` }}</span>
    <div class="pagination-controls">
      <select ref="sizePicker" class="select compact" aria-label="每页条数" :value="pageSize" :disabled="busy" @change="emitPageSize">
        <option v-for="size in pageSizes" :key="size" :value="size">{{ size }} 条 / 页</option>
      </select>
      <button class="btn" type="button" :disabled="busy || page <= 1" @click="$emit('page', page - 1)">上一页</button>
      <button class="btn" type="button" :disabled="busy || (exact ? page >= totalPages : !hasMore)" @click="$emit('page', page + 1)">下一页</button>
      <form v-if="exact && totalPages > 2" class="page-jump" @submit.prevent="jump">
        <label>前往
          <input ref="field" v-model.trim="draft" class="input" aria-label="跳至任务页码" inputmode="numeric"
            :disabled="busy" :aria-invalid="invalid" :aria-describedby="invalid ? 'page-error' : undefined"
            @focus="$event.target.select()" @input="invalid = false" @keydown.esc="reset">
          页
        </label>
        <button type="submit" class="btn" :disabled="busy">跳转</button>
        <span v-if="invalid" id="page-error" role="alert">请输入 1 到 {{ totalPages }} 之间的整数</span>
      </form>
    </div>
  </nav>
</template>

<script setup>
import { computed, ref, watch } from 'vue';

const props = defineProps({
  label: { type: String, default: '记录分页' },
  page: { type: Number, required: true },
  pageSize: { type: Number, required: true },
  total: { type: Number, required: true },
  exact: { type: Boolean, default: true },
  hasMore: { type: Boolean, default: false },
  busy: { type: Boolean, default: false },
});

const emit = defineEmits(['page', 'page-size']);
const pageSizes = [10, 20, 50, 100];
const totalPages = computed(() => Math.max(1, Math.ceil(props.total / props.pageSize)));
const sizePicker = ref(null), field = ref(null);
const draft = ref(String(props.page)), invalid = ref(false);
function reset() {
  draft.value = String(props.page);
  invalid.value = false;
}
watch([() => props.page, () => props.pageSize, totalPages], reset);
function focusPage() {
  const target = field.value || sizePicker.value;
  target?.scrollIntoView({ block: 'center' });
  target?.focus({ preventScroll: true });
  field.value?.select();
}
function jump() {
  if (props.busy) return;
  const value = Number(draft.value);
  if (!/^\d+$/.test(draft.value) || value < 1 || value > totalPages.value) {
    invalid.value = true;
    focusPage();
    return;
  }
  if (value !== props.page) emit('page', value);
  else reset();
}
defineExpose({ focusPage });

function emitPageSize(event) {
  emit('page-size', Number(event.target.value));
}
</script>

<style scoped>
.pagination { flex-wrap: wrap; font-variant-numeric: tabular-nums; }
.pagination-controls { max-width: 100%; }
.page-jump, .page-jump label { display: flex; gap: 8px; align-items: center; }
.page-jump { flex-wrap: wrap; color: var(--muted-strong); font-size: 13px; }
.page-jump input { width: 64px; padding-inline: 6px; text-align: center; font: inherit; }
.page-jump [aria-invalid="true"] { border-color: var(--danger); }
.page-jump [role="alert"] { color: var(--danger); }
@media (max-width: 480px) {
  .pagination { padding-inline: 12px; gap: 10px; }
  .pagination-controls { display: grid; width: 100%; grid-template-columns: minmax(0, 1fr) auto auto; gap: 8px 6px; }
  .pagination-controls .btn { padding-inline: 10px; font-size: 13px; }
  .pagination-controls .select { width: 100%; min-width: 0; padding-inline-start: 8px; font-size: 13px; }
  .page-jump { grid-column: 1 / -1; justify-content: flex-end; }
}
</style>
