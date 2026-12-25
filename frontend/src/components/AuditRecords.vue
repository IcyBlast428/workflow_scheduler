<template>
  <section class="admin-section audit-records" aria-labelledby="audit-heading" :aria-busy="loading">
    <div class="section-heading">
      <h3 id="audit-heading">最近 100 条操作记录</h3>
    </div>
    <div class="filters" role="search" aria-label="筛选操作记录">
      <input v-model="query" type="search" class="input" aria-label="搜索操作记录" placeholder="搜索操作人、操作名称或英文标识、对象">
      <select v-model="outcome" class="select" aria-label="操作结果">
        <option value="">全部结果</option>
        <option value="success">成功</option>
        <option value="failed">失败</option>
        <option v-if="hasOther || outcome === 'other'" value="other">其他结果</option>
      </select>
      <button type="button" class="btn" :disabled="!query && !outcome" @click="clear"><ActionIcon name="close" />清空筛选</button>
    </div>
    <div v-if="records.length" class="results">
      <span role="status">
        {{ error ? '上次读取' : '最近' }} {{ records.length }} 条
        <template v-if="keyword || outcome"> · 匹配 {{ matched.length }} 条</template>
      </span>
      <ReviewPager v-model="page" :total="matched.length" :size="size" label="审计记录分页" />
    </div>
    <p v-if="error && records.length" class="stale">当前显示上次读取的记录，筛选结果可能已过时。</p>
    <table v-if="visible.length" aria-labelledby="audit-heading">
      <thead>
        <tr><th>操作人</th><th>操作</th><th>对象</th><th>结果</th><th>时间</th></tr>
      </thead>
      <tbody>
        <tr v-for="(row, index) in visible" :key="index">
          <td data-label="操作人">{{ row.actor || '—' }}</td>
          <td data-label="操作" :title="row.action">{{ row.label || '—' }}</td>
          <td data-label="对象">{{ row.target || '—' }}</td>
          <td data-label="结果">
            <span v-if="row.outcome === 'success'" class="tag success">成功</span>
            <span v-else-if="row.outcome === 'failed'" class="tag danger">失败</span>
            <span v-else>{{ row.outcome || '未知' }}</span>
          </td>
          <td data-label="时间"><time>{{ displayDateTime(row.created_at) }}</time></td>
        </tr>
      </tbody>
    </table>
    <p v-else-if="records.length" class="hint">最近读取的记录中没有符合筛选条件的操作。</p>
    <p v-else-if="!loading && !error" class="hint">暂无操作记录。</p>
  </section>
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
import { computed, ref, watch } from 'vue';
import { actionLabel } from '../executionLabels.js';
import { displayDateTime } from '../timebase.js';
import ReviewPager from './ReviewPager.vue';

const props = defineProps({ records: { type: Array, required: true }, loading: Boolean, error: String });
const query = ref(''), outcome = ref(''), page = ref(1), size = 10;
const keyword = computed(() => query.value.trim().toLowerCase());
const result = value => value === 'failed' || value === 'success' ? value : 'other';
const hasOther = computed(() => props.records.some(row => result(row.outcome) === 'other'));
// Keep the audit details out of the searchable text as well as the rendered rows.
const rows = computed(() => props.records.map(({ actor, action, target, outcome, created_at }) => ({
  actor, action, target, outcome, created_at, label: actionLabel(action),
})));
const matched = computed(() => rows.value.filter(row =>
  (!outcome.value || result(row.outcome) === outcome.value)
  && (!keyword.value || [row.actor, row.action, row.label, row.target].some(value =>
    String(value || '').toLowerCase().includes(keyword.value)))));
const visible = computed(() => matched.value.slice((page.value - 1) * size, page.value * size));
watch([keyword, outcome], () => { page.value = 1; });
watch(() => matched.value.length, count => {
  page.value = Math.min(page.value, Math.max(1, Math.ceil(count / size)));
});
function clear() {
  query.value = outcome.value = '';
}
</script>

<style scoped>
.audit-records { container: audit / inline-size; grid-template-columns: minmax(0, 1fr); }
.filters, .results { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.filters .input { flex: 1 1 260px; min-width: 0; }
.filters .select { width: auto; }
.results { justify-content: space-between; }
.results, .hint, time { font-size: 13px; color: var(--muted-strong); }
.stale { color: var(--warning-ink); font-size: 13px; }
p { margin: 0; }
.audit-records table { min-width: 0; table-layout: fixed; font-size: 13px; }
th:first-child { width: 18%; }
th:nth-child(2) { width: 21%; }
th:nth-child(4) { width: 80px; }
th:last-child { width: 178px; }
td { overflow-wrap: anywhere; vertical-align: middle; }
time { font-variant-numeric: tabular-nums; }
@container audit (max-width: 740px) {
  .filters .select { flex-grow: 1; }
  table, tbody { display: block; }
  thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  tr { display: grid; gap: 6px; padding-block: 12px; border-top: 1px solid var(--line); }
  td { display: grid; grid-template-columns: 52px minmax(0, 1fr); gap: 8px; align-items: center; padding: 0; border: 0; }
  td::before { content: attr(data-label); color: var(--muted); font-size: 12px; }
  .tag { justify-self: start; }
}
</style>
