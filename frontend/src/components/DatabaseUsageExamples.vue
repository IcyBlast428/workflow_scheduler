<template>
  <section class="surface-card database-usage-examples">
    <div class="examples-heading"><h3>{{ kind==='platform'?'平台数据库开发示例':'任务中的统一用法' }}</h3><button type="button" class="btn" @click="copy">{{ copied?'已复制':'复制示例' }}</button></div>
    <p class="hint">{{ kind==='platform'?'仅用于平台内部开发，任务代码必须使用“任务示例与文档”中的 NewDB 示例，不能访问平台内部库。':'先在任务详情中授权连接，再通过 NewDB 使用连接标识。直接配置与 Nacos 来源使用相同写法。' }}</p>
    <slot name="settings" />
    <label>示例类型<select class="select" aria-label="示例类型" v-model="selected"><option v-for="example in examples" :key="example.id" :value="example.id">{{ example.title }}</option></select></label>
    <p>{{ current?.description }}</p><CodeBlock :class="{'connection-example':kind==='business'}" :code="current?.code || ''" language="python" label="数据库示例代码" />
    <p v-if="current?.note" class="hint">{{ current.note }}</p><p v-if="copyError" class="inline-alert warning" role="status">{{ copyError }}</p>
    <p class="hint">示例仅供复制参考，页面不会执行 SQL。请按实际表结构调整，并在测试库验证。</p>
  </section>
</template>
<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import {computed,ref,watch} from 'vue';
import {databaseExamples} from '../databaseExamples';
import CodeBlock from './CodeBlock.vue';
import {copyText} from '../clipboard';
const props=defineProps({kind:{type:String,default:'business'},connectionId:String,dialect:String});
const examples=computed(()=>databaseExamples({kind:props.kind,connectionId:props.connectionId,dialect:props.dialect}));
const selected = useViewPreference('examples.database.' + props.kind, 'query', id => examples.value.some(item => item.id === id));
const copied=ref(false),copyError=ref('');
const current=computed(()=>examples.value.find(item=>item.id===selected.value)||examples.value[0]);
watch(current,()=>{copied.value=false;copyError.value='';});
async function copy() {
  const example = current.value;
  if (!example?.code) return;
  const ok = await copyText(example.code);
  if (current.value !== example) return;
  copied.value = ok;
  copyError.value = ok ? '' : '请选中示例代码，再用系统的复制命令。';
}
</script>
<style scoped>
.database-usage-examples{display:grid;gap:14px;min-width:0}.database-usage-examples h3,.database-usage-examples p{margin:0;overflow-wrap:anywhere}.examples-heading{display:flex;justify-content:space-between;gap:12px;align-items:center;flex-wrap:wrap}.database-usage-examples label{display:grid;gap:8px;max-width:340px;min-width:0}.database-usage-examples pre{margin:0;padding:16px;border-radius:var(--radius-md,12px);background:var(--panel-soft);border:1px solid var(--line);white-space:pre-wrap;overflow-wrap:anywhere;min-width:0;font-size:12px;line-height:1.7}.database-usage-examples :deep(code){font:inherit}
</style>
