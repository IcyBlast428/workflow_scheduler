<template>
  <div class="version-history" aria-label="版本记录">
    <p v-if="!entries.length && !loading" class="hint">暂无版本记录。</p>
    <ul v-else-if="entries.length" class="version-list">
      <li v-for="item in expanded ? entries : entries.slice(0, recentLimit)" :key="item.key">
        <div class="version-name">
          <span class="tag" :class="item.kind === 'code' ? 'info' : 'muted'">{{ item.kind === 'code' ? '代码' : '配置' }}</span>
          <strong class="mono" :title="String(item.version)">{{ item.label }}</strong>
          <small v-if="item.current" class="hint">当前</small>
          <small v-else-if="item.status" class="hint">{{ item.status }}</small>
        </div>
        <div class="version-time">
          <time :title="item.time">{{ displayDateTime(item.time) }}</time>
          <span v-if="item.actor" class="hint">{{ item.actor }}</span>
        </div>
        <button v-if="item.kind === 'code'" type="button" class="btn" :disabled="busy || !inspect || item.cleaned"
          :aria-current="item.version === selected ? 'true' : undefined" @click="inspect(item.version)">查看版本</button>
        <button v-else type="button" class="btn" :disabled="loading" @click="$emit('restore', item.version)">恢复此配置</button>
      </li>
    </ul>
    <button v-if="entries.length > recentLimit" type="button" class="btn" :aria-expanded="expanded" @click="expanded = !expanded">
      {{ expanded ? '收起更早记录' : '查看更早记录' }}
    </button>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue';
import { displayDateTime, timestamp } from '../timebase';

const props = defineProps({
  versions: { type: Array, default: () => [] },
  configs: { type: Array, default: () => [] },
  currentCode: String,
  currentConfig: [String, Number],
  selected: String,
  inspect: Function,
  busy: Boolean,
  loading: Boolean,
});
defineEmits(['restore']);

const recentLimit = 8;
const expanded = ref(false);
const labels = { staged: '待检查', preparing: '检查中', ready: '待发布', applied: '已发布', failed: '检查失败', cleaned: '已清理' };
const entries = computed(() => [
  ...props.versions.map(item => ({
    kind: 'code',
    key: `code-${item.version}`,
    version: item.version,
    label: item.version.slice(0, 8),
    current: item.version === props.currentCode,
    status: labels[item.status],
    cleaned: item.status === 'cleaned',
    time: item.published_at || item.created_at,
    actor: item.published_by || item.actor,
  })),
  ...props.configs.map(item => ({
    kind: 'config',
    key: `config-${item.version}`,
    version: item.version,
    label: `v${item.version}`,
    current: Number(item.version) === Number(props.currentConfig),
    time: item.changed_at,
    actor: item.changed_by,
  })),
].sort((a, b) => (timestamp(b.time) || 0) - (timestamp(a.time) || 0)));
</script>

<style scoped>
.version-list { margin: 0 0 8px; padding: 0; list-style: none; }
.version-list li { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto; align-items: center; gap: 8px 12px; padding: 9px 0; border-bottom: 1px solid var(--line); }
.version-name, .version-time { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px; overflow-wrap: anywhere; }
.version-time { font-variant-numeric: tabular-nums; }
.version-list [aria-current] { color: var(--brand); border-color: var(--brand); }
@media (max-width: 600px) {
  .version-list li { grid-template-columns: minmax(0, 1fr) auto; row-gap: 3px; }
  .version-time { grid-column: 1; grid-row: 2; font-size: 12px; }
  .version-list li > .btn { grid-column: 2; grid-row: 1 / span 2; }
}
</style>
