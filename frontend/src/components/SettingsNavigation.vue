<template>
  <div class="settings-heading">
    <nav class="settings-groups" aria-label="平台设置分组">
      <button v-for="item in groups" :key="item.id" type="button" class="btn" :aria-pressed="group === item"
        @click="choose(item.sections[0])">
        <svg aria-hidden="true" viewBox="0 0 24 24"><path :d="item.icon" /></svg>{{ item.label }}
      </button>
    </nav>
    <div class="settings-tools">
      <div ref="finder" class="finder" @focusout="leave" @keydown.esc.prevent="clear">
        <svg aria-hidden="true" viewBox="0 0 24 24"><circle cx="10" cy="10" r="7" /><path d="m15 15 6 6" /></svg>
        <input ref="field" v-model="query" class="input" type="search" aria-label="查找设置" placeholder="查找设置"
          autocomplete="off" @focus="focused=true" @keydown.enter="accept" @keydown.down.prevent="move(1)" @keydown.up.prevent="move(-1)">
        <div v-if="focused && query.trim()" class="results" @keydown.down.prevent="move(1)" @keydown.up.prevent="move(-1)">
          <button v-for="item in matches" :key="item.id" type="button" @mousedown.prevent @click="choose(item)">
            <span>{{ item.label }}</span><small>{{ item.group }}</small>
          </button>
          <p v-if="!matches.length" role="status">没有匹配的设置</p>
        </div>
      </div>
      <slot />
    </div>
  </div>
  <nav v-if="group.sections.length > 1" class="settings-tabs" aria-label="平台设置分栏">
    <button v-for="item in group.sections" :key="item.id" type="button" :aria-pressed="item.id === section"
      @click="choose(item)">{{ item.label }}</button>
  </nav>
</template>

<script>
export const groups = [
  { label: '运行与发布', icon: 'M3 7h4m4 0h10M3 17h10m4 0h4M7 4h4v6H7zM13 14h4v6h-4z', sections: [
    { id: 'runtime', label: '运行策略', keywords: '调度 并发 队列 维护 性能 诊断 通知 告警 邮件' },
    { id: 'release', label: '发布设置', keywords: '审批 试运行 发布策略' },
  ] },
  { label: '连接与依赖', icon: 'M4 6c0-5 16-5 16 0s-16 5-16 0v12c0 5 16 5 16 0V6M4 12c0 5 16 5 16 0', sections: [
    { id: 'connections', label: '数据库连接', keywords: '数据库 平台库 数据源 连接测试 Nacos SQL' },
    { id: 'repository', label: '依赖仓库', keywords: '环境 Python pip 镜像 包管理' },
    { id: 'ai-models', label: 'AI 模型', keywords: 'AI模型 大模型 智能 助手 API 提示词 故障诊断 诊断模式' },
  ] },
  { label: '账户与权限', icon: 'M3 20v-2a6 6 0 0 1 12 0v2M5 7a4 4 0 1 0 8 0 4 4 0 1 0-8 0M16 4a3 3 0 0 1 0 6m1 3q4 1 4 7', sections: [
    { id: 'accounts', label: '账户权限', keywords: '用户 账号 密码 角色 登录 任务授权 维护员 管理员' },
  ] },
  { label: '审计与存储', icon: 'M5 3h14v18H5zM9 8h6m-6 4h6m-6 4h3', sections: [
    { id: 'audit', label: '审计记录', keywords: '操作记录 操作人 操作日志' },
    { id: 'storage', label: '存储清理与备份', keywords: '历史记录 保留 日志清理 版本清理 磁盘 空间' },
  ] },
];
export const settings = groups.flatMap(group => group.sections.map(item => ({ ...item, group: group.label })));
</script>

<script setup>
import { computed, ref } from 'vue';
const props = defineProps({ section: String });
const emit = defineEmits(['select']);
const group = computed(() => groups.find(item => item.sections.some(s => s.id === props.section)));
const query = ref(''), focused = ref(false), finder = ref(null), field = ref(null);
const matches = computed(() => {
  const words = query.value.toLowerCase().trim().split(/\s+/);
  return settings.filter(item => {
    const labels = [item.label, item.group, item.keywords, item.id].join(' ').toLowerCase();
    return words.every(word => labels.includes(word));
  });
});
function leave(event) {
  if (!finder.value.contains(event.relatedTarget)) focused.value = false;
}
function clear() {
  query.value = '';
  field.value.focus();
}
function choose(item) {
  query.value = '';
  emit('select', item.id);
}
function accept(event) {
  if (event.isComposing || !query.value.trim() || !matches.value.length) return;
  event.preventDefault();
  choose(matches.value[0]);
}
function move(direction) {
  const buttons = finder.value.querySelectorAll('button');
  if (!buttons.length) return;
  const current = [...buttons].indexOf(document.activeElement);
  if (current === 0 && direction < 0) field.value.focus();
  else buttons[current < 0 && direction < 0 ? buttons.length - 1 : (current + direction) % buttons.length].focus();
}
</script>

<style scoped>
.settings-heading, .settings-groups, .settings-tools, .settings-tabs {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px;
}
.settings-heading, .settings-tabs { padding: 12px var(--panel-padding); border-bottom: 1px solid var(--line); }
.settings-heading { gap: 12px; }
.settings-groups .btn { background: transparent; border-color: transparent; min-height: 40px; padding: 7px 10px; color: var(--muted-strong); }
.settings-groups .btn[aria-pressed=true] { background: var(--brand-soft); color: var(--brand-strong); font-weight: 650; }
svg { width: 17px; height: 17px; fill: none; stroke: currentColor; stroke-linecap: round; stroke-linejoin: round; stroke-width: 1.7; }
.settings-tabs { gap: 20px; padding-block: 0; background: var(--panel-soft); }
.settings-tabs button { min-height: 42px; padding: 8px 2px; color: var(--muted-strong); background: transparent; border: 0; border-bottom: 2px solid transparent; }
.settings-tabs button:hover, .settings-tabs [aria-pressed=true] { color: var(--brand-strong); }
.settings-tabs [aria-pressed=true] { font-weight: 650; border-bottom-color: var(--brand); }
.settings-tools { margin-left: auto; flex-wrap: nowrap; min-width: 0; }
.finder { position: relative; width: 184px; min-width: 0; }
.finder svg { position: absolute; left: 11px; top: 50%; transform: translateY(-50%); color: var(--muted); pointer-events: none; }
.finder input { min-height: 40px; padding-left: 35px; }
.results { position: absolute; z-index: 8; right: 0; top: calc(100% + 5px); width: min(272px, 100vw - 72px);
  border-radius: var(--radius); border: 1px solid var(--line-strong); padding: 5px; background: var(--panel); box-shadow: var(--shadow); }
.results button { display: flex; align-items: center; justify-content: space-between; gap: 6px; border: none;
  width: 100%; padding: 10px; color: var(--ink); background: transparent; border-radius: var(--radius); }
.results button:hover, .results button:focus-visible { background: var(--brand-soft); }
.results p, .results small { color: var(--muted); }
.results p { margin: 8px; }
@container settings (max-width: 850px) {
  .settings-tools, .finder { flex: 1 1 100%; }
  .results { left: 0; right: auto; width: max(100%, 180px); }
}
@container settings (max-width: 545px) {
  .settings-groups { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); width: 100%; gap: 4px; }
  .settings-groups .btn { padding-inline: 3px; gap: 5px; }
  .settings-tabs { gap: 10px; font-size: 13px; }
}
</style>
