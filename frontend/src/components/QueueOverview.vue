<template>
  <section class="overview" aria-label="全局队列">
    <header>
      <h2>全局队列</h2>
      <div class="slots" :class="{ full: current.ratio === 1 }">
        <span>已用名额</span>
        <b>{{ current.used ?? '—' }} / {{ current.max || '—' }}</b>
        <div class="track" aria-hidden="true"><i :style="{ width: 100 * current.ratio + '%' }" /></div>
      </div>
      <span v-if="updatedAt" class="updated">更新于 {{ updatedAt }}</span>
      <button type="button" class="btn subtle" aria-controls="queue-capacity" :aria-expanded="open" @click="open = !open">
        容量详情<ActionIcon :name="open ? 'up' : 'down'" />
      </button>
    </header>
    <div v-show="open" id="queue-capacity" class="details" role="region" aria-label="积压趋势">
      <div class="stats">
        <span>CPU <b>{{ percent(state.cpu_percent) }}</b></span>
        <span>内存 <b>{{ percent(state.memory_percent) }}</b></span>
        <span>数据盘可用 <b>{{ diskSpace(state.disk_free_mb) }}</b></span>
        <span v-if="updatedAt" class="detail-time">更新于 {{ updatedAt }}</span>
      </div>
      <div class="bars" role="group" aria-label="名额与容量">
        <div v-for="bar in bars" :key="bar.name" class="capacity" :class="{ full: bar.ratio === 1 }">
          <span>{{ bar.name }}<small v-if="bar.shared"> · 随全局</small></span>
          <b>{{ bar.used ?? '—' }} / {{ bar.max || '—' }}</b>
          <div class="track" :role="bar.ratio == null ? undefined : 'meter'" :aria-label="bar.name"
            aria-valuemin="0" :aria-valuemax="bar.max" :aria-valuenow="bar.ratio == null ? undefined : Math.min(bar.used, bar.max)"
            :aria-valuetext="bar.ratio == null ? undefined : bar.used + ' / ' + bar.max">
            <i v-if="bar.ratio != null" :style="{ width: 100 * bar.ratio + '%' }" />
          </div>
        </div>
      </div>
      <div class="stats">
        <span>近 5 分钟净增 <b>{{ growth }}</b></span>
        <span>当前最长等待 <b>{{ longest }}</b></span>
        <template v-if="state.backlog">
          <span>近 15 分钟峰值 <b>{{ state.backlog.peak ?? '—' }}</b></span>
          <small v-if="!state.backlog.live">等待积压采样</small>
          <small v-else-if="state.backlog.observed_seconds < 900">已采样 {{ observed }}</small>
        </template>
        <button v-if="state.counts?.merged" type="button" class="btn subtle"
          :disabled="locked" :aria-pressed="selected === 'merged'" @click="$emit('filter', 'merged')">24 小时已合并 {{ state.counts.merged }} 次</button>
      </div>
      <DispatchCapacity v-if="state.capacity" :report="state.capacity" />
    </div>
    <div class="queue-summary" role="group" aria-label="全局统计，按状态筛选">
      <button v-for="key in ['unknown', 'pending', 'expired', 'rejected']" :key="key" type="button"
        :data-status="key" :aria-label="'筛选' + statuses[key]" :aria-pressed="selected === key"
        :aria-description="state.counts ? (recentQueueStatuses.includes(key) ? '近 24 小时创建，' : '') + (state.counts[key] || 0) + ' 条' : undefined"
        :class="{ attention: state.counts?.[key] > 0 }" :disabled="locked" @click="$emit('filter', key)">
        <span>{{ statuses[key] }}<small v-if="recentQueueStatuses.includes(key)"> · 24h</small></span>
        <strong>{{ state.counts ? state.counts[key] || 0 : '—' }}</strong>
      </button>
    </div>
    <div v-if="state.reason || state.resource_reason || state.backlog?.warning" class="warnings" role="alert">
      <span v-if="state.reason || state.resource_reason">{{ state.reason || state.resource_reason }}</span>
      <span v-if="state.backlog?.warning">积压预警 · {{ state.backlog.warning }}</span>
    </div>
  </section>
</template>

<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import { computed } from 'vue';
import ActionIcon from './ActionIcon.vue';
import DispatchCapacity from './DispatchCapacity.vue';
import { recentQueueStatuses } from '../investigationRoutes.js';

const props = defineProps({
  state: { type: Object, required: true }, statuses: Object, selected: String, locked: Boolean,
  updatedAt: String, longest: String, observed: String,
});
defineEmits(['filter']);
const open = useViewPreference('queue.capacity', false);
const growth = computed(() => {
  const count = props.state.backlog?.growth_5m;
  return count == null ? '—' : count > 0 ? '+' + count : String(count);
});
function diskSpace(mb) {
  if (mb == null) return '待采样';
  return mb < 1024 ? mb + ' MiB' : (mb / 1024).toFixed(1) + ' GiB';
}
const percent = value => value == null ? '待采样' : value + '%';
const bars = computed(() => {
  const s = props.state;
  const bar = (name, used, max, shared = false) => ({
    name, used, max, shared,
    ratio: max > 0 && Number.isFinite(used) ? Math.min(1, Math.max(0, used / max)) : null,
  });
  return [
    bar('当前执行名额', s.active, s.max_active),
    bar('长任务名额', s.long_active, s.max_long_active === 0 ? s.max_active : s.max_long_active, s.max_long_active === 0),
    bar('排队容量', s.backlog?.occupied, s.backlog?.maximum),
  ];
});
const current = computed(() => bars.value[0]);
</script>

<style scoped>
.overview, .details { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; color: var(--muted-strong); font-size: 13px; }
header, .slots, .stats, .warnings { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 18px; }
h2 { font-size: 16px; color: var(--ink-strong); margin: 0; }
.slots { gap: 6px; }
b { color: var(--ink-strong); }
.updated { margin-left: auto; font-size: 12px; }
.detail-time { display: none; }
header .btn { gap: 4px; }
.track { grid-column: 1 / -1; border-radius: 6px; height: 6px; background: var(--line); }
.track i { display: block; height: 100%; border-radius: inherit; background: var(--success); }
.slots .track { width: clamp(50px, 9cqi, 112px); margin-left: 4px; }
.full .track i { background: var(--warning-ink); }
.full b, .warnings { color: var(--warning-ink); }
.details { padding-block: 8px 4px; gap: 16px; }
.bars { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); gap: 12px 30px; }
.capacity { display: grid; grid-template-columns: 1fr auto; gap: 7px; }
.stats b { margin-left: 3px; }
.warnings { border-left: 3px solid var(--warning); padding-inline: 10px; overflow-wrap: anywhere; }
.queue-summary { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; }
.queue-summary button {
  display: flex; align-items: center; justify-content: space-between; gap: 4px;
  min-width: 0; padding: 6px 14px; min-height: 42px; text-align: left; font-size: 14px;
  background: var(--panel-soft); color: var(--muted-strong); border: 1px solid var(--line);
  border-radius: var(--radius);
}
.queue-summary button:is(:hover, [aria-pressed='true']) { border-color: var(--brand); background: var(--accent-soft); color: var(--ink-strong); }
.queue-summary button[aria-pressed='true'] { box-shadow: inset 0 -2px var(--brand); font-weight: 600; }
.queue-summary strong { font-size: 19px; line-height: 1.3; font-weight: 600; color: var(--muted); overflow-wrap: anywhere; }
.queue-summary small { font-size: 12px; white-space: nowrap; }
.attention strong { color: var(--warning-ink); }
.attention[data-status='pending'] strong { color: var(--queued); }
.attention[data-status='rejected'] strong { color: var(--danger); }
@media (prefers-reduced-motion: no-preference) { .track i { transition: width .24s ease-out; } }
@container queue (max-width: 720px) {
  .bars { grid-template-columns: 1fr; }
  .queue-summary { grid-template-columns: repeat(2,minmax(0,1fr)); }
  .queue-summary button { padding: 5px 10px; min-height: 38px; font-size: 13px; }
  .queue-summary strong { font-size: 17px; }
  header { column-gap: 10px; }
  .updated { display: none; }
  .detail-time { display: inline; }
  header .btn { margin-left: auto; }
}
@container queue (max-width: 420px) {
  .slots .track { display: none; }
  header .btn { padding-inline: 6px; }
  h2 { font-size: 14px; }
  .slots, header .btn { font-size: 12px; }
}
</style>
