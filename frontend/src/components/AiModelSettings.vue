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
          <label>审阅上下文上限（tokens）<input :value="profile.context_limit" class="input" type="number" min="1024"
            max="4194304" placeholder="自动检测" @input="profile.context_limit = $event.target.valueAsNumber || null"></label>
          <div class="review-output-field">
            <label>代码审阅输出上限（tokens）<input v-model.number="profile.review_output_tokens" class="input" type="number"
              min="256" max="8192" step="1" required aria-describedby="review-output-help"></label>
            <small id="review-output-help" class="hint">每批代码审阅的额度，含模型计入的思考 tokens。</small>
          </div>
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
          <button v-if="profile" class="btn" type="button" :disabled="dirty" @click="testGeneration">测试实际生成</button>
          <button class="btn primary" type="submit" :disabled="!dirty">{{ busy==='save' ? '正在保存…' : '保存配置' }}</button>
          <small v-if="profile && dirty" class="hint">保存设置后可测试实际生成。</small>
        </div>
      </fieldset>
    </form>
    <p v-if="generationProgress" class="hint" role="status">{{ generationProgress }}</p>
    <button v-if="generationResumeId" class="btn generation-resume" type="button" :disabled="!!busy"
      @click="resumeGeneration">重新获取测试结果</button>
    <div v-if="generationResult" class="generation-report inline-alert" role="group" aria-label="实际生成结果">
      <p :role="generationResult.ok ? 'status' : 'alert'">{{ generationResult.ok ? '实际生成成功。' : generationResult.message || '实际生成未完成。' }}</p>
      <dl>
        <div><dt>结束原因</dt><dd>{{ finishNames[generationResult.finish_reason] || '未报告' }}</dd></div>
        <div><dt>输入</dt><dd>{{ formatTokens(generationResult.prompt_tokens) }}</dd></div>
        <div><dt>生成</dt><dd>{{ formatTokens(generationResult.completion_tokens) }}</dd></div>
        <div><dt>思考</dt><dd>{{ formatTokens(generationResult.reasoning_tokens) }}</dd></div>
        <div><dt>输出上限</dt><dd>{{ formatTokens(generationResult.max_tokens) }}</dd></div>
        <div><dt>总耗时</dt><dd>{{ formatMs(generation.timing?.total_ms) }}</dd></div>
      </dl>
    </div>
    <details @toggle="toggleStats">
      <summary>分析耗时与源码覆盖率</summary>
      <p v-if="statsError" class="hint">{{ statsError }}</p>
      <template v-if="stats">
        <p class="hint">最近 {{ stats.limit }} 次分析。平均耗时取自成功样本，总耗时包含排队。覆盖率按完整审阅文件数计算。</p>
        <div v-if="stats.groups.length" class="ai-stats-scroll"><table>
          <thead><tr><th>模型 / 配置</th><th>分析类型</th><th>成功 / 失败</th><th>平均排队</th><th>平均总耗时</th><th>源码覆盖率</th></tr></thead>
          <tbody><tr v-for="row in stats.groups" :key="JSON.stringify([row.profile,row.model,row.kind])">
            <td>{{ row.model }} · {{ savedProfiles.find(p => p.id === row.profile)?.name || row.profile }}</td>
            <td>{{ kindNames[row.kind] || row.kind }}</td><td>{{ row.completed }} / {{ row.failed }}</td>
            <td>{{ formatMs(row.queue_ms) }}</td><td>{{ formatMs(row.total_ms) }}</td>
            <td>{{ row.coverage_pct == null ? '—' : row.coverage_pct + '%' }}</td>
          </tr></tbody>
        </table></div>
        <p v-else class="hint">暂无分析样本。</p>
      </template>
      <button class="btn" type="button" :disabled="statsLoading" @click="loadStats">{{ statsLoading ? '正在读取…' : '刷新统计' }}</button>
    </details>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { api } from '../api';
import { createRequestId } from '../requestId';
import { useUnsavedChanges } from '../composables/useUnsavedChanges';

const props = defineProps({confirm: {type: Function, required: true}});
const DEFAULT_REVIEW_OUTPUT = 1600;
const form = ref(null), editId = ref(''), busy = ref(''), error = ref(''), message = ref('');
const profile = computed(() => form.value?.profiles.find(p => p.id === editId.value));
const {dirty, saved} = useUnsavedChanges(() => form.value, () => !!form.value);
const savedProfiles = ref([]);
const stats = ref(null), statsLoading = ref(false), statsError = ref('');
const kindNames = {optimization:'代码优化', description:'任务说明', failure:'失败诊断', release:'版本差异', matrix:'执行矩阵', docs:'文档问答'};
const formatMs = ms => ms == null ? '—' : (ms / 1000).toLocaleString('zh-CN', {maximumFractionDigits:2}) + ' 秒';
const formatTokens = value => Number.isSafeInteger(value) ? value.toLocaleString('zh-CN') + ' tokens' : '未报告';
const finishNames = { stop:'正常结束', length:'达到输出上限', content_filter:'内容过滤',
  tool_calls:'请求工具调用', function_call:'请求函数调用' };
const generation = ref(null), generationResumeId = ref('');
const generationResult = computed(() => generation.value?.generation);
const generationProgress = computed(() => {
  if (busy.value !== 'generate') return '';
  if (generation.value?.status === 'queued') {
    const position = generation.value.position;
    return position > 0 ? `生成测试已排队，队列位置 ${position}。` : '生成测试已排队。';
  }
  return generation.value ? '模型正在生成测试回答…' : '正在提交生成测试…';
});
let generationTimer, disposed = false;

async function loadStats() {
  if (statsLoading.value) return;
  statsLoading.value = true;
  statsError.value = '';
  try { stats.value = await api.aiMetrics(); }
  catch (err) { statsError.value = err.message; }
  finally { statsLoading.value = false; }
}
function toggleStats(event) {
  if (event.target.open && !stats.value) loadStats();
}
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
  form.value = {...settings, profiles:settings.profiles.map(p => ({...p,
    review_output_tokens:p.review_output_tokens ?? DEFAULT_REVIEW_OUTPUT, api_key:'', clear_key:false}))};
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
    review_output_tokens:DEFAULT_REVIEW_OUTPUT, disable_thinking:false, api_key:'', api_key_set:false, clear_key:false});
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

function receiveGeneration(value) {
  if (disposed) return;
  generation.value = value;
  if ((value.status === 'queued' || value.status === 'running') && value.id) {
    generationTimer = window.setTimeout(() => pollGeneration(value.id), value.status === 'queued' ? 1500 : 1000);
    return;
  }
  busy.value = '';
  if (!value.generation) error.value = value.message || '未收到生成测试结果。';
}

async function pollGeneration(id) {
  try { receiveGeneration(await api.aiAnalysisStatus(id)); }
  catch (err) {
    if (disposed) return;
    busy.value = '';
    error.value = err.message;
    if (['NETWORK_ERROR', 'HTTP_502', 'HTTP_503', 'HTTP_504'].includes(err.code)) generationResumeId.value = id;
  }
}

function resumeGeneration() {
  if (!generationResumeId.value || busy.value) return;
  const id = generationResumeId.value;
  generationResumeId.value = '';
  busy.value = 'generate';
  error.value = '';
  pollGeneration(id);
}

async function testGeneration() {
  if (!profile.value || busy.value || dirty.value) return;
  const body = {revision:form.value.revision, profile_id:profile.value.id};
  generation.value = null;
  generationResumeId.value = '';
  busy.value = 'generate';
  error.value = ''; message.value = '';
  try { receiveGeneration(await api.startAiGenerationTest(body)); }
  catch (err) {
    if (disposed) return;
    busy.value = '';
    error.value = err.message;
  }
}

async function save() {
  busy.value = 'save'; error.value = ''; message.value = '';
  try {
    assign(await api.saveAiConfig(form.value));
    message.value = '已保存，新的分析将使用当前配置。';
  } catch (err) { error.value = err.message; }
  finally { busy.value = ''; }
}

watch([form, editId], () => { message.value = ''; generation.value = null; generationResumeId.value = ''; }, {deep:true, flush:'sync'});
onMounted(reload);
onBeforeUnmount(() => { disposed = true; window.clearTimeout(generationTimer); });
</script>

<style scoped>
.ai-settings, .ai-settings fieldset {display:grid;gap:16px;min-width:0}
.ai-settings fieldset {border:0;padding:0;margin:0}
.ai-settings h3, .ai-settings p {margin:0}
.ai-model-fields {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(220px,100%),1fr));gap:14px}
.review-output-field {display:grid;gap:6px;align-content:start;min-width:0}
.ai-settings label {display:grid;gap:6px;align-content:start;min-width:0}
.ai-settings .checkbox-row {display:flex;align-items:center}
.ai-settings .filter-actions {flex-wrap:wrap;align-items:end}
.context-info {display:flex;align-items:baseline;flex-wrap:wrap;gap:4px 12px}
.context-info strong {font-variant-numeric:tabular-nums}
.generation-resume {justify-self:start}
.generation-report dl {display:flex;flex-wrap:wrap;gap:8px 18px;margin:0}
.generation-report dl div {display:flex;gap:6px;font-size:13px}
.generation-report dt {color:var(--muted-strong)}
.generation-report dd {margin:0;font-variant-numeric:tabular-nums}
.ai-settings details {min-width:0}
.ai-settings summary {cursor:pointer}
.ai-settings details > * + * {margin-top:12px}
.ai-stats-scroll {overflow-x:auto}
.ai-stats-scroll table {min-width:max-content;width:100%;text-align:left;font-variant-numeric:tabular-nums}
.ai-stats-scroll th,.ai-stats-scroll td {padding:6px 10px}
</style>
