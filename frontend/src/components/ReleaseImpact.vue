<template>
  <div class="impact" aria-label="发布影响">
    <header>
      <div>
        <h4>{{ title }}</h4>
        <p class="entry"><strong>{{ conclusion }}</strong> <code>{{ entry || '入口待确认' }}</code></p>
      </div>
      <button v-if="preview.changes?.length" type="button" class="btn" @click="$emit('files')">
        查看文件差异（{{ preview.changes.length }}）
      </button>
    </header>
    <p v-if="overridden" class="note">调度配置覆盖版本默认入口 {{ preview.release.main_file }}，试运行也使用 {{ entry }}。</p>
    <dl class="evidence">
      <div><dt>依赖环境</dt><dd :class="{ good: plan?.environment_ready }">{{ dependency }}</dd></div>
      <div><dt>候选版本试运行</dt><dd :class="{good: gates?.trial?.passed, warn: gates?.require_trial && !gates?.trial?.passed}">{{ trial }}</dd></div>
      <div><dt>业务结果</dt><dd>{{ plan?.business_verified ? '已确认' : '需人工确认' }}</dd></div>
      <div><dt>发布窗口 · {{ gates?.environment || '环境未知' }}</dt>
        <dd :class="{warn:gates?.window_open === false}">{{ gates?.window_open == null ? '待确认' : gates.window_open ? '开放' : '窗口外' }}</dd>
      </div>
    </dl>
    <div class="instances">
      <span v-for="(text,key) in counts" :key="key">{{ text }} <strong>{{ plan?.execution_counts?.[key] ?? '待确认' }}</strong></span>
    </div>
    <p class="note">已有请求和实例保留原版本。派发中的请求可能已创建实例。</p>
  </div>
</template>
<script setup>
import { computed } from 'vue';
import { displayDateTime } from '../timebase';
const props = defineProps({ preview:{type:Object,required:true}, entry:String, overridden:Boolean, title:String });
defineEmits(['files']);
const plan = computed(() => props.preview.preflight);
const gates = computed(() => props.preview.gates);
const counts = { running:'运行中', pending:'等待派发', dispatching:'派发中', queued:'待启动' };
const conclusion = computed(() => {
  const p = plan.value;
  if (p?.entry_present === false) return '缺少调度指定的入口';
  if (p?.schedule_enabled == null) return '调度状态待确认，生效入口';
  if (!p.schedule_enabled) return '自动调度暂停或未配置，生效入口';
  if (!p.next_run_time) return '下次时间待确认，生效入口';
  return '按当前计划，下一次 ' + displayDateTime(p.next_run_time) + ' 使用';
});
const dependency = computed(() => {
  if (plan.value?.environment_ready) return '已就绪';
  if (props.preview.release.status === 'failed') return '准备失败';
  if (props.preview.release.status === 'preparing') return '准备中';
  return plan.value?.environment_ready === false ? '待准备' : '待确认';
});
const trial = computed(() => {
  const g = gates.value;
  if (g?.trial?.passed) return '已有成功记录';
  if (g?.require_trial == null) return '待确认';
  return g.require_trial ? '必需 · 尚未通过' : '可选 · 无成功记录';
});
</script>

<style scoped>
.impact {display:grid;gap:10px;min-width:0}
header {display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
header > div {flex:1 1 300px;min-width:0}
h4,.note,dt {font-size:12px;color:var(--muted-strong);font-weight:400;margin:0}
.entry {font-size:15px;line-height:1.55;color:var(--ink-strong);margin:3px 0 0}
.entry code {color:var(--brand-strong);font-weight:600}
.evidence {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));margin:0;gap:10px;padding:12px;background:var(--panel-soft);border-radius:var(--radius)}
dd {margin:4px 0 0;font-size:14px;font-weight:600;color:var(--ink-strong)}
.good {color:var(--success)}
.warn {color:var(--warning-ink)}
.instances {display:flex;flex-wrap:wrap;gap:5px 20px;font-size:13px;color:var(--muted-strong)}
.instances strong {color:var(--ink-strong);font-variant-numeric:tabular-nums}
.note {line-height:1.55}
@media (max-width:720px) {.evidence {grid-template-columns:repeat(2,minmax(0,1fr))}.entry {font-size:14px}.instances {gap:4px 12px}}
</style>
