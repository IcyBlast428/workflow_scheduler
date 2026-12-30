<template>
  <div class="version-history" aria-label="版本记录">
    <div v-if="entries.length > recentLimit" class="version-filter">
      <input v-model="query" type="search" class="input" aria-label="搜索版本" placeholder="搜索已加载的版本、操作人或发布说明">
      <span class="hint">{{ filtered.length }} / {{ entries.length }} 条</span>
    </div>
    <p v-if="!filtered.length && !loading" class="hint">{{ entries.length ? '已加载的记录中没有匹配的版本。' : '暂无版本记录。' }}</p>
    <template v-if="filtered.length">
      <div class="version-columns" aria-hidden="true">
        <span>类型</span><span>版本</span><span>状态</span><span>时间</span><span>操作人</span><span>操作</span>
      </div>
      <ul class="version-list">
        <li v-for="item in visible" :key="item.key">
          <span class="version-type">{{ item.kind === 'code' ? '任务代码' : '调度配置' }}</span>
          <span class="version-id mono" :title="String(item.version)">{{ item.label }}</span>
          <span class="version-state" :class="item.current ? 'current' : item.status">{{ item.current ? '当前' : labels[item.status] || '历史' }}</span>
          <time :title="item.time">{{ displayDateTime(item.time) }}</time>
          <span class="version-actor" :title="item.actor">{{ item.actor || '—' }}</span>
          <button v-if="item.kind === 'code' && item.status !== 'cleaned'" type="button" class="btn subtle"
            :disabled="busy || !inspect" @click="inspect(item.version, $event.currentTarget)">查看版本</button>
          <button v-else-if="item.kind === 'config' && !item.current" type="button" class="btn" :disabled="loading || busy"
            @click="$emit('restore', item.version)">恢复此配置</button>
        </li>
      </ul>
      <button v-if="filtered.length > recentLimit" type="button" class="btn subtle older" :aria-expanded="expanded" @click="expanded = !expanded">
        <ActionIcon :name="expanded ? 'up' : 'down'" />{{ expanded ? '收起更早记录' : '查看更早记录' }}
      </button>
    </template>
    <button v-if="currentCode && inspect && !visible.some(item => item.kind === 'code' && item.current)"
      type="button" class="btn" :disabled="busy" @click="inspect(currentCode, $event.currentTarget)">查看当前版本</button>
  </div>
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
import { computed, ref, watch } from 'vue';
import { displayDateTime, timestamp } from '../timebase';

const props = defineProps({
  versions: { type: Array, default: () => [] },
  configs: { type: Array, default: () => [] },
  currentCode: String,
  currentConfig: [String, Number],
  inspect: Function,
  busy: Boolean,
  loading: Boolean,
});
defineEmits(['restore']);

const recentLimit = 8;
const expanded = ref(false), query = ref('');
const labels = { staged:'待检查', preparing:'检查中', ready:'待发布', applied:'已发布', failed:'检查失败', cleaned:'已清理' };
const entries = computed(() => [
  ...props.versions.map(item => ({
    kind: 'code',
    key: 'code-' + item.version,
    version: item.version,
    label: item.version.slice(0, 12),
    current: item.version === props.currentCode,
    status: item.status,
    time: item.published_at || item.created_at,
    actor: item.published_by || item.actor,
    search: [item.actor, item.publish_reason, item.git_source?.sha],
  })),
  ...props.configs.map(item => ({
    kind: 'config',
    key: 'config-' + item.version,
    version: item.version,
    label: 'v' + item.version,
    current: Number(item.version) === Number(props.currentConfig),
    time: item.changed_at,
    actor: item.changed_by,
  })),
].sort((a, b) => (timestamp(b.time) || 0) - (timestamp(a.time) || 0)));
const filtered = computed(() => {
  const value = query.value.trim().toLowerCase();
  if (!value || entries.value.length <= recentLimit) return entries.value;
  return entries.value.filter(item => [item.label, item.version, item.actor, ...(item.search || [])]
    .some(field => String(field || '').toLowerCase().includes(value)));
});
const visible = computed(() => expanded.value ? filtered.value : filtered.value.slice(0, recentLimit));
watch(query, () => { expanded.value = false; });
watch(() => props.versions.length, (length, previous) => {
  if (previous && length > previous) expanded.value = true;
});
</script>

<style scoped>
.version-history { min-width:0; }
.version-filter { display:flex; align-items:center; gap:10px; margin-bottom:10px; }
.version-filter input { flex:1; min-width:0; max-width:320px; }
.version-list { padding:0; margin:0; list-style:none; }
.version-columns, .version-list li {
  display:grid; align-items:center; column-gap:12px; padding:8px 12px;
  grid-template-columns: minmax(68px, .8fr) minmax(100px, 1.15fr) minmax(66px, .85fr) minmax(150px, 1.5fr) minmax(90px, 1.8fr) 94px;
}
.version-columns { background:var(--table-head); border-radius:var(--radius); color:var(--muted-strong); font-size:13px; }
.version-columns span:last-child { text-align:right; padding-right:14px; }
.version-list li { min-height:50px; border-bottom:1px solid var(--line); }
.version-list li:hover, .version-list li:focus-within { background:var(--row-hover); }
.version-id { font-size:13px; color:var(--ink-strong); }
.version-state, time, .version-actor { color:var(--muted-strong); font-size:13px; font-variant-numeric:tabular-nums; }
.version-state.current { color:var(--success); }
.version-state.current::before { content:''; display:inline-block; width:6px; height:6px; border-radius:50%; background:currentColor; margin-right:6px; vertical-align:2px; }
.version-state.failed { color:var(--danger); }
.version-state.ready, .version-state.staged, .version-state.preparing { color:var(--warning-ink); }
.version-actor, .version-id { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.version-list .btn, .older { min-height:32px; padding:5px 9px; font-size:13px; }
.version-list .btn { justify-self:end; }
.older { display:flex; margin:10px auto 0; }
@media (max-width: 780px) {
  .version-columns { display:none; }
  .version-list li { grid-template-columns:auto minmax(0,1fr) auto; gap:6px 9px; padding:10px 2px; font-size:13px; }
  .version-list time { grid-column:1 / 3; grid-row:2; }
  .version-actor { grid-column:1 / 3; grid-row:3; }
  .version-list .btn { grid-column:3; grid-row:2 / 4; min-height:36px; }
  .version-state { text-align:right; }
}
</style>
