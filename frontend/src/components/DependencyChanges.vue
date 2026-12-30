<template>
  <div v-if="plan && 'dependency_origin' in plan" class="dependency-changes">
    <p v-if="missing.length" class="inline-alert warning" role="status">
      当前版本曾手动补充，本次清单未包含 {{ missing.join('，') }}。请核实是否仍需使用，系统不会自动添加。
    </p>
    <p v-else-if="plan.previous_additions === null" class="hint">当前版本的手动补充项无法核对。</p>
    <p v-if="!origin" class="hint">无法读取原依赖声明。</p>
    <template v-else>
      <p><strong>{{ origin.source === 'file' ? '仓库声明' : '无 requirements.txt · 自动识别' }}</strong>
        <span class="mono">{{ origin.requirements.join('，') || '无' }}</span>
      </p>
      <p v-if="added.length"><strong>页面新增或调整</strong> <span class="mono">{{ added.join('，') }}</span></p>
      <p v-if="removed.length"><strong>移除或替换</strong> <span class="mono">{{ removed.join('，') }}</span></p>
      <div v-if="changes" class="copy-row">
        <button class="btn" type="button" @click="copy">复制依赖变更</button>
        <span class="hint" role="status">{{ feedback || '请核对后回填到 GitLab 的 requirements.txt' }}</span>
      </div>
      <pre v-if="failed">{{ changes }}</pre>
    </template>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { copyText } from '../clipboard';

const props = defineProps({ plan:Object, text:String });
const origin = computed(() => props.plan?.dependency_origin);
const lines = computed(() => [...new Set((props.text || '').split(/\r?\n/).map(line => line.split('#')[0].trim()).filter(Boolean))]);
// Match distribution names only. The backend validates full requirement syntax on prepare.
function name(line) {
  return line.match(/^[\w.-]+/)?.[0].replace(/[-_.]+/g, '-').toLowerCase();
}
const missing = computed(() => {
  const names = new Set(lines.value.map(name));
  return (props.plan?.previous_additions || []).filter(line => !names.has(name(line)));
});
const added = computed(() => lines.value.filter(line => !origin.value.requirements.includes(line)));
const removed = computed(() => origin.value.requirements.filter(line => !lines.value.includes(line)));
const changes = computed(() => [...removed.value.map(line => '# 移除 ' + line), ...added.value].join('\n'));
const feedback = ref(''), failed = ref(false);
watch(() => [props.plan, props.text], () => {
  feedback.value = '';
  failed.value = false;
});
async function copy() {
  const text = changes.value;
  const ok = await copyText(text);
  if (text !== changes.value) return;
  failed.value = !ok;
  feedback.value = ok ? '依赖变更已复制' : '复制失败，请手动复制下方内容';
}
</script>

<style scoped>
.dependency-changes {display:grid;gap:7px;min-width:0;font-size:13px;overflow-wrap:anywhere}
p, pre {margin:0;white-space:pre-wrap}
strong {color:var(--muted-strong);margin-right:5px}
.copy-row {display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px}
</style>
