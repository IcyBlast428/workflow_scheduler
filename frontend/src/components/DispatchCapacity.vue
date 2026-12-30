<template>
  <section class="capacity" aria-label="自动计划容量">
    <div class="capacity-head">
      <h3>自动计划容量</h3>
      <span v-if="report.limits">
        {{ report.live ? '生效策略' : '上次采样策略' }} · {{ adaptive ? '自适应间隔' : '固定启动间隔' }} {{ report.limits.start_interval_ms }} ms
        · 理论上限 {{ report.limits.starts_per_minute }} 次/分 · 并发 {{ report.limits.max_active }}
      </span>
    </div>
    <p v-if="adaptive" class="hint">最短间隔 {{ report.limits.adaptive_min_ms }} ms · {{ report.limits.interval_reason }}。理论上限按采样时的间隔计算。</p>
    <p v-if="!report.live" class="hint">等待调度器采样。{{ hasData ? '下方保留窗口内已收到的数据。' : '' }}</p>
    <div class="capacity-values">
      <div v-for="metric in counters" :key="metric.key"><span>{{ metric.label }}</span>
        <strong>{{ hasData ? report.totals[metric.key] : '—' }}</strong></div>
      <div><span>启动延迟 P95</span><strong>{{ delay(report.delay_p95_ms) }}</strong></div>
    </div>
    <p v-if="report.totals.expired" class="hint">已有计划超过启动期限，可检查持续积压、任务耗时和允许等待时间。</p>
    <p v-if="peakMinutes" class="hint">{{ peakMinutes }} 个已结束的分钟内，计划数超出{{ adaptive ? '自适应最快档' : '当前启动间隔' }}允许的次数。可结合积压与延迟检查错峰安排和并发名额。</p>
    <p v-if="report.incomplete" class="hint">部分进程采样缺失，统计可能偏低。</p>
    <details :open="minutesOpen" @toggle="minutesOpen = $event.currentTarget.open">
      <summary>逐分钟统计 · 近 {{ report.minutes }} 分钟 · {{ report.observed_minutes }} 分钟收到采样</summary>
      <p class="hint">按计划时刻统计已登记的自动计划，启动与过期按实际发生时刻统计。启动延迟包含错峰和排队。当前分钟仍在累计。</p>
      <div class="table-wrap"><table><thead><tr><th>时间（UTC+8）</th><th v-for="metric in counters" :key="metric.key">{{ metric.label }}</th><th>启动延迟 P95</th></tr></thead>
        <tbody><tr v-for="row in report.rows" :key="row.minute"><td>{{ minuteLabel(row.minute) }}</td>
          <td v-for="metric in counters" :key="metric.key">{{ row.observed || row[metric.key] ? row[metric.key] : '—' }}</td>
          <td>{{ delay(row.delay_p95_ms) }}</td></tr></tbody></table></div>
    </details>
  </section>
</template>

<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import { computed } from 'vue';
const minutesOpen = useViewPreference('queue.minutes', false);
const props = defineProps({ report: { type: Object, required: true } });
const counters = [{key: 'planned', label: '计划数'}, {key: 'started', label: '实际启动'}, {key: 'expired', label: '过期数'}];
const hasData = computed(() => props.report.observed_minutes > 0 || Object.values(props.report.totals).some(count => count > 0));
const adaptive = computed(() => props.report.limits?.interval_mode === 'adaptive');
const peakMinutes = computed(() => {
  const {live, limits, rows} = props.report;
  if (!live || !limits) return 0;
  const fastest = adaptive.value ? limits.adaptive_min_ms : limits.start_interval_ms;
  return rows.slice(1).filter(row => row.planned > Math.ceil(60000 / fastest)).length;
});
const formatter = new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai', hour:'2-digit', minute:'2-digit', hourCycle:'h23'});
const minuteLabel = value => formatter.format(new Date(value * 60000));
const delay = ms => ms == null ? '—' : ms < 1000 ? Math.round(ms) + ' ms' : (ms / 1000).toFixed(1) + ' 秒';
</script>

<style scoped>
.capacity{border-block:1px solid var(--line);padding-block:12px;display:grid;grid-template-columns:minmax(0,1fr);gap:10px;min-width:0}
.capacity-head,.capacity-values{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap}
.capacity-head h3{font-size:15px;margin:0}.capacity-head span,.capacity-values span,.capacity summary{font-size:13px}
.capacity-values{column-gap:clamp(14px,4vw,56px)}.capacity-values>div{display:grid;gap:3px}
.capacity-values strong{font-size:18px;font-variant-numeric:tabular-nums}
.capacity summary{cursor:pointer}.capacity details[open] summary{margin-bottom:10px}.capacity details .hint{margin:8px 0}
.capacity details{min-width:0}.capacity table{min-width:335px}.capacity th,.capacity td{padding:8px}
</style>
