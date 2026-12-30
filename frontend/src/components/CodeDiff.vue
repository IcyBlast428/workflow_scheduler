<template>
  <div class="code-diff" :class="{ plain, wrap }">
    <div class="diff-tools">
      <span v-if="plain || !model.changes.length">{{ model.rows.length }} 行</span>
      <template v-else>
        <span class="diff-count" aria-label="当前内容增删行数">
          <b>+{{ model.added }}</b><b>−{{ model.removed }}</b>
        </span>
        <span>{{ active < 0 ? '共 ' : (active + 1) + ' / ' }}{{ model.changes.length }} 处变更</span>
        <button class="btn subtle icon-only" @click="jump(-1)" type="button" aria-label="上一处变更"><ActionIcon name="up" /></button>
        <button class="btn subtle icon-only" @click="jump(1)" type="button" aria-label="下一处变更"><ActionIcon name="down" /></button>
      </template>
      <button class="btn wrap-button" type="button" :aria-pressed="wrap" @click="wrap = !wrap">自动换行</button>
    </div>
    <pre ref="viewer" :aria-label="label" tabindex="0"><code><span v-for="(line, i) in rows" :key="i"
      :data-left="line.left" :data-right="line.right"
      :class="['diff-line', line.tone, { current: offset + i === model.changes[active] }]">{{ line.value }}</span></code></pre>
    <div v-if="model.rows.length > pageSize" class="diff-tools segment">
      <button type="button" class="btn" :disabled="!page" @click="segment(-1)">上一段</button>
      <span>第 {{ offset + 1 }}–{{ offset + rows.length }} 行，共 {{ model.rows.length }} 行</span>
      <button type="button" class="btn" :disabled="offset + rows.length === model.rows.length" @click="segment(1)">下一段</button>
    </div>
  </div>
</template>
<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import ActionIcon from './ActionIcon.vue';
import { computed, nextTick, ref, watch } from 'vue';
import { parseDiff } from '../codeDiff.js';

const props = defineProps({ text: { type: String, required: true }, plain: Boolean, label: { type: String, default: '文件差异' } });
const viewer = ref(null), active = ref(-1), page = ref(0);
const wrap = useViewPreference('diff.wrap', false);
const model = computed(() => parseDiff(props.text, props.plain));
const pageSize = 400;
const offset = computed(() => page.value * pageSize);
const rows = computed(() => model.value.rows.slice(offset.value, offset.value + pageSize));
function segment(delta) {
  active.value = -1;
  page.value += delta;
  viewer.value?.scrollTo(0, 0);
}
watch(model, () => segment(-page.value));
async function jump(step) {
  const points = model.value.changes;
  let next = active.value + step;
  if (active.value < 0) {
    next = step > 0 ? points.findIndex(index => index >= offset.value)
      : points.findLastIndex(index => index < offset.value + rows.value.length);
    if (step > 0 && next < 0) next = 0;
  }
  active.value = (next + points.length) % points.length;
  page.value = Math.floor(points[active.value] / pageSize);
  await nextTick();
  const line = viewer.value?.querySelector('.current');
  if (line) viewer.value.scrollTo(0, Math.max(0, line.offsetTop - 40));
}
</script>
<style scoped>
.code-diff { min-width: 0; max-width: 100%; }
.diff-tools { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 12px; color: var(--muted-strong); margin-bottom: 8px; }
.diff-count { display: inline-flex; gap: 8px; font-family: var(--mono); margin-right: 4px; }
.diff-count b:first-child { color: var(--success); }
.diff-count b:last-child { color: var(--danger); }
.diff-tools .btn { min-height: var(--compact-height); min-width: var(--compact-height); }
.diff-tools .btn:not(.icon-only) { padding: 4px 9px; }
.diff-tools .wrap-button { margin-left: auto; }
.diff-tools [aria-pressed=true] { background: var(--brand-soft); color: var(--brand-strong); border-color: var(--brand); }
.segment { justify-content: space-between; margin: 8px 0 0; }
.code-diff pre {
  margin: 0; padding: 8px 0; position: relative; overflow: auto; max-height: min(58dvh, 640px);
  background: var(--gitlab-diff-bg); border: 1px solid var(--line); border-radius: var(--radius);
  color: var(--ink); line-height: 1.75; tab-size: 4;
}
.code-diff pre:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.code-diff code { display: block; min-width: 100%; width: max-content; font: 12px/1.8 var(--mono); }
.diff-line { display: block; position: relative; padding: 0 12px 0 13ch; min-height: 1.8em; white-space: pre; }
.diff-line::before, .diff-line::after {
  position: absolute; left: 0; top: 0; width: 5ch; user-select: none;
  text-align: right; color: var(--muted); font-size: 11px; line-height: 21.6px;
}
.diff-line::before { content: attr(data-left); }
.diff-line::after { content: attr(data-right); left: 6ch; }
.plain .diff-line { padding-left: 7ch; }
.plain .diff-line::after { left: 0; }
.wrap code { width: 100%; }
.wrap .diff-line { white-space: pre-wrap; word-break: break-all; }
.add { background: var(--success-soft); color: var(--gitlab-diff-add); }
.delete { background: var(--danger-soft); color: var(--gitlab-diff-delete); }
.hunk { color: var(--active); background: var(--active-soft); }
.header { color: var(--muted-strong); }
.current { box-shadow: inset 3px 0 var(--brand); }
</style>
