<template>
  <section class="surface-card capacity">
    <div class="section-heading">
      <h3>存储用量与趋势</h3>
      <p>{{ report?.sampled_at ? '最近采样 ' + report.sampled_at.replace('T', ' ') + '（UTC+8）' : '等待调度服务首次采样' }}</p>
    </div>
    <div class="capacity-scroll">
      <table>
        <thead><tr><th scope="col">存储项</th><th scope="col">当前用量</th><th scope="col">日均变化</th><th scope="col">30 天后估算</th></tr></thead>
        <tbody><tr v-for="(label, key) in labels" :key="key">
          <th scope="row">{{ label }}</th>
          <td>{{ usage(report?.resources?.[key]) }}</td>
          <td>{{ growth(report?.resources?.[key]?.bytes_per_day) }}</td>
          <td>{{ bytes(report?.resources?.[key]?.in_30_days) }}</td>
        </tr></tbody>
      </table>
    </div>
    <p v-if="report?.volume?.free != null">数据目录所在磁盘可用 {{ bytes(report.volume.free) }} · {{ forecast }}</p>
    <p v-else class="hint">{{ report?.sampled_at ? '无法获取数据目录所在磁盘的可用空间。' : '首次采样完成后将展示磁盘可用空间。' }}</p>
    <p class="hint">每小时后台采样，按最多 30 天、至少相隔 24 小时的样本计算趋势。数据库表包含索引；文件按逻辑大小估算。磁盘预测包含同卷其他文件的变化。</p>
  </section>
</template>
<script setup>
import {computed} from 'vue';
const props = defineProps({report: Object});
const labels = {online: '在线历史', archive: '归档历史', executions: '执行详情', journal: '执行恢复索引',
  receipts: '幂等回执明细', settings: '平台策略与去重摘要', logs: '任务日志', outputs: '执行输出（含试运行）'};
const forecast = computed(() => {
  const volume = props.report?.volume;
  if (volume?.trend === 'growing') return '按当前趋势约 ' + volume.days_remaining + ' 天用尽';
  if (volume?.trend === 'stable') return '可用空间持平或增加';
  return '趋势样本不足';
});
function bytes(value) {
  if (value == null) return '—';
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'];
  let n = Math.abs(value), i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return n.toLocaleString('zh-CN', {maximumFractionDigits: 1}) + ' ' + units[i];
}
function growth(value) {
  if (value == null) return '—';
  return (value > 0 ? '+' : value < 0 ? '−' : '') + bytes(value);
}
function usage(item) {
  if (!item || item.state === 'pending') return '待采样';
  if (item.state === 'unavailable') return '无法获取';
  return (item.state === 'partial' ? '至少 ' : item.state === 'estimate' ? '约 ' : '') + bytes(item.bytes);
}
</script>
<style scoped>
.capacity{display:grid;gap:12px;margin-bottom:16px;min-width:0}.capacity h3,.capacity p{margin:0}.capacity-scroll{overflow-x:auto}.capacity table{width:100%;border-collapse:collapse}.capacity th,.capacity td{text-align:start;padding:8px;white-space:nowrap}.capacity td{font-variant-numeric:tabular-nums}
</style>
