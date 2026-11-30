<template>
  <section class="surface-card ai-settings" aria-label="AI 模型接入">
    <div class="filter-actions"><h3>AI 模型接入</h3><button type="button" class="btn" :disabled="!!busy" @click="reload">重新加载</button></div>
    <p class="hint">分析请求由平台服务器发送到当前模型。可保存多台推理服务器的配置，按需启用或切换。</p>
    <p v-if="busy === 'load'" role="status">正在读取配置…</p>
    <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
    <p v-if="message" class="inline-alert success" role="status">{{ message }}</p>
    <form v-if="form" @submit.prevent="save">
      <fieldset :disabled="!!busy">
        <label class="checkbox-row"><input v-model="form.enabled" type="checkbox">启用 AI 分析</label>
        <label class="checkbox-row"><input v-model="form.precompute" :disabled="!form.enabled" type="checkbox">后台预分析已发布的任务</label>
        <p class="hint">后台可为新任务起草说明，并根据任务代码和近期失败日志生成优化建议与失败诊断。</p>
        <label>当前模型<select v-model="form.active_id" class="select" :required="form.enabled">
          <option v-if="!form.enabled" value="">未选择</option>
          <option v-for="p in form.profiles" :key="p.id" :value="p.id">{{ p.name || '未命名模型' }}</option>
        </select></label>
        <div class="filter-actions"><label>编辑配置<select v-model="editId" class="select">
          <option v-for="p in form.profiles" :key="p.id" :value="p.id">{{ p.name || '未命名模型' }}</option>
        </select></label>
          <button class="btn" type="button" :disabled="form.profiles.length>=16" @click="addProfile">添加模型</button>
          <button v-if="profile" class="btn" type="button" @click="removeProfile">移除所选配置</button>
        </div>
        <div v-if="profile" class="ai-model-fields">
          <label>显示名称<input v-model.trim="profile.name" class="input" required maxlength="80"></label>
          <label>模型 ID<input v-model.trim="profile.model" class="input" required maxlength="180" placeholder="服务公布的模型别名"></label>
          <label>API 根地址<input v-model.trim="profile.base_url" class="input" type="url" required maxlength="1024" placeholder="http://127.0.0.1:8080/v1"></label>
          <label>推理超时（秒）<input v-model.number="profile.timeout" class="input" type="number" min="5" max="300" required></label>
          <label>API 密钥（可选）<input v-model="profile.api_key" class="input" type="password" autocomplete="new-password" maxlength="4096"
            :disabled="profile.clear_key" :placeholder="profile.api_key_set ? '留空保留已保存的密钥' : '服务无需认证时留空'"></label>
          <label v-if="profile.api_key_set" class="checkbox-row"><input v-model="profile.clear_key" type="checkbox" @change="profile.api_key=''">清除原密钥</label>
          <label class="checkbox-row"><input v-model="profile.disable_thinking" type="checkbox">发送关闭思考参数（llama.cpp / Qwen）</label>
        </div>
        <div v-if="profile" class="context-info" role="group" aria-label="模型上下文窗口" aria-live="polite">
          <span>模型上下文窗口</span>
          <strong>{{ contextText }}</strong>
          <small v-if="contextState==='known'" class="hint">一次请求的输入和输出共用此额度。</small>
        </div>
        <div class="filter-actions">
          <button v-if="profile" class="btn" type="button" @click="testProfile">{{ busy==='test' ? '正在测试…' : '测试模型连接' }}</button>
          <button class="btn primary" type="submit" :disabled="!dirty">{{ busy==='save' ? '正在保存…' : '保存配置' }}</button>
        </div>
      </fieldset>
    </form>
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue';
import { api } from '../api';
import { createRequestId } from '../requestId';
import { useUnsavedChanges } from '../composables/useUnsavedChanges';

const props = defineProps({confirm: {type: Function, required: true}});
const form = ref(null), editId = ref(''), busy = ref(''), error = ref(''), message = ref('');
const profile = computed(() => form.value?.profiles.find(p => p.id === editId.value));
const {dirty, saved} = useUnsavedChanges(() => form.value, () => !!form.value);
const savedProfiles = ref([]);
const contextWindow = ref(null), contextState = ref('untested');
let contextRequest = 0;
const contextText = computed(() => {
  if (contextState.value === 'known') return contextWindow.value.toLocaleString('zh-CN') + ' tokens';
  if (contextState.value === 'loading') return '正在读取…';
  if (contextState.value === 'unknown') return '服务未报告窗口大小';
  if (contextState.value === 'stale') return '配置已更新，请重新加载';
  if (contextState.value === 'unavailable') return '暂时无法读取，可测试模型连接重试';
  return '测试模型连接后显示';
});

function showContext(result) {
  const size = result?.context_window;
  contextWindow.value = Number.isSafeInteger(size) && size > 0 ? size : null;
  contextState.value = contextWindow.value ? 'known' : 'unknown';
}

// 仅自动检测已保存的连接。切换模型、修改密钥或手动测试后，忽略之前的响应。
watch(() => [savedProfiles.value, profile.value?.id, profile.value?.model, profile.value?.base_url,
  profile.value?.api_key, profile.value?.clear_key], async () => {
  const requestId = ++contextRequest;
  contextWindow.value = null;
  const current = profile.value;
  const original = savedProfiles.value.find(item => item.id === current?.id);
  if (!original || original.model !== current.model || original.base_url !== current.base_url ||
      current.api_key || current.clear_key) {
    contextState.value = 'untested';
    return;
  }
  contextState.value = 'loading';
  try {
    const result = await api.aiProfileContext(current.id, form.value.revision);
    if (requestId === contextRequest) showContext(result);
  } catch (err) {
    if (requestId === contextRequest) contextState.value = err.code === 'HTTP_409' ? 'stale' : 'unavailable';
  }
});

function assign(settings) {
  savedProfiles.value = settings.profiles;
  form.value = {...settings, profiles:settings.profiles.map(p => ({...p, api_key:'', clear_key:false}))};
  if (!profile.value) editId.value = form.value.active_id || form.value.profiles[0]?.id || '';
  saved();
}

async function reload() {
  if (busy.value || (dirty.value && !await props.confirm({
    title:'重新加载模型配置？', message:'未保存的修改会被覆盖。', confirmText:'重新加载',
  }))) return;
  busy.value = 'load'; error.value = ''; message.value = '';
  try { assign(await api.aiConfig()); }
  catch (err) { error.value = err.message; }
  finally { busy.value = ''; }
}

function addProfile() {
  const id = createRequestId();
  form.value.profiles.push({id, name:'新模型', model:'', base_url:'', timeout:120,
    disable_thinking:false, api_key:'', api_key_set:false, clear_key:false});
  editId.value = id;
  if (!form.value.active_id) form.value.active_id = id;
}

async function removeProfile() {
  const id = editId.value;
  if (!await props.confirm({title:'移除模型配置？', message:'保存后生效。', confirmText:'移除配置', danger:true})) return;
  form.value.profiles = form.value.profiles.filter(p => p.id !== id);
  editId.value = form.value.profiles[0]?.id || '';
  if (form.value.active_id === id) {
    form.value.active_id = '';
    form.value.enabled = false;
  }
}

async function testProfile() {
  const requestId = ++contextRequest;
  contextState.value = 'loading';
  busy.value = 'test'; error.value = ''; message.value = '';
  try {
    const result = await api.testAiProfile({revision:form.value.revision, profile:profile.value});
    if (requestId !== contextRequest) return;
    showContext(result);
    message.value = '连接成功，服务已列出模型 ' + result.model + '。';
  } catch (err) {
    if (requestId === contextRequest) {
      contextState.value = err.code === 'HTTP_409' ? 'stale' : 'unavailable';
      error.value = err.message;
    }
  }
  finally { busy.value = ''; }
}

async function save() {
  busy.value = 'save'; error.value = ''; message.value = '';
  try {
    assign(await api.saveAiConfig(form.value));
    message.value = '已保存，新的分析将使用当前配置。';
  } catch (err) { error.value = err.message; }
  finally { busy.value = ''; }
}

watch([form, editId], () => { message.value = ''; }, {deep:true, flush:'sync'});
onMounted(reload);
</script>

<style scoped>
.ai-settings, .ai-settings fieldset {display:grid;gap:16px;min-width:0}
.ai-settings fieldset {border:0;padding:0;margin:0}
.ai-settings h3, .ai-settings p {margin:0}
.ai-model-fields {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(220px,100%),1fr));gap:14px}
.ai-settings label {display:grid;gap:6px;align-content:start;min-width:0}
.ai-settings .checkbox-row {display:flex;align-items:center}
.ai-settings .filter-actions {flex-wrap:wrap;align-items:end}
.context-info {display:flex;align-items:baseline;flex-wrap:wrap;gap:4px 12px}
.context-info strong {font-variant-numeric:tabular-nums}
</style>
