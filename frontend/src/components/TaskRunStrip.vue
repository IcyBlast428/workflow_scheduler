<template>
  <div class="run-strip" role="group" :aria-label="row.name + ' 最近 10 次执行，右侧最新，方向键切换'">
    <template v-if="records?.length">
      <span v-for="n in 10 - records.length" :key="n" class="blank" aria-hidden="true"></span>
      <button v-for="item in cells" :key="item.record.key || item.record.run_id" type="button"
        :class="item.tone" :tabindex="item.rank === 1 ? 0 : -1"
        :aria-label="row.name + ' · ' + item.detail + ' · ' + item.meta + '，查看日志'"
        @pointerenter="preview($event, item)" @pointerleave="tooltip.hide()"
        @focus="preview($event, item)" @blur="tooltip.hide()" @keydown="move"
        @click="tooltip.hide(); $emit('record', { ...item.record, pid: row.id, name: row.name })">
        <span aria-hidden="true">{{ item.symbol }}</span>
      </button>
      <MatrixTooltip ref="tooltip" />
    </template>
    <small v-else>{{ records === null ? '历史暂不可用' : records ? '暂无历史' : '读取中…' }}</small>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import MatrixTooltip from './MatrixTooltip.vue';
import { statusLabel, statusClass } from '../executionLabels.js';
import { displayDateTime, timestamp } from '../timebase.js';

const props = defineProps({ row: Object, records: Array });
defineEmits(['record']);
const tooltip = ref(null);
const cells = computed(() => (props.records || []).map((record, index) => {
  const seconds = (timestamp(record.end_time) - timestamp(record.start_time)) / 1000;
  const duration = seconds >= 0 ? '耗时 ' + seconds.toFixed(1) + ' 秒' : '耗时未知';
  const tone = statusClass(record.status);
  return {
    record, rank: index + 1, tone,
    symbol: ({ danger: '×', warning: '!', info: '–' })[tone] || '',
    detail: statusLabel(record.status) + ' · 最近第 ' + (index + 1) + ' 次',
    meta: '结束 ' + displayDateTime(record.end_time || record.time) + ' · ' + duration,
  };
}).reverse());
watch(cells, () => tooltip.value?.hide());
function preview(event, item) {
  tooltip.value.show(event.currentTarget, {
    title: props.row.name, detail: item.detail, meta: item.meta,
    tone: ({ danger: 'failed', warning: 'other', success: 'success' })[item.tone],
  });
}
function move(event) {
  const buttons = [...event.currentTarget.parentElement.querySelectorAll('button')];
  const index = buttons.indexOf(event.currentTarget);
  const target = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: buttons.length - 1 }[event.key];
  if (target == null) return;
  event.preventDefault();
  buttons[target]?.focus();
}
</script>

<style scoped>
.run-strip { display: flex; width: min(100%, 150px); align-items: center; height: 20px; }
button, .blank { display: grid; place-items: center; width: 10%; height: 100%; background: none; border: 0; padding: 0; }
button span, .blank::before {
  content: ''; width: calc(100% - 3px); height: 14px; display: grid; place-items: center;
  border-radius: 3px; font: bold 12px/1 var(--mono); color: var(--panel); background: var(--muted);
}
.blank::before { background: var(--line); height: 6px; }
.success span { background: var(--success); }
.danger span { background: var(--danger); }
.warning span { background: var(--warning); }
button:is(:hover, :focus-visible) span { outline: 2px solid var(--ink); outline-offset: 1px; }
small { color: var(--muted); font-size: 11px; }
.compact .run-strip { height: 15px; }
.compact button span { height: 12px; }
@media (max-width: 560px) {
  .run-strip, .compact .run-strip { width: min(100%, 300px); height: 32px; }
  button span, .compact button span { height: 20px; }
}
</style>
