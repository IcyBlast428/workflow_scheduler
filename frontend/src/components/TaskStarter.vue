<template>
  <section class="starter" aria-labelledby="starter-heading">
    <header>
      <div>
        <h3 id="starter-heading">从示例接入任务</h3>
        <p>选择项目，生成带目录的 ZIP。合并到 GitLab 后，再审查、试运行并发布。</p>
      </div>
      <button type="button" class="btn" :disabled="busy" @click="load">刷新仓库设置</button>
    </header>
    <p v-if="loading" role="status">正在读取任务目录…</p>
    <div v-else-if="configError" class="inline-alert warning" role="alert">
      {{ configError }} 可先使用下方完整项目示例。
      <button class="btn" type="button" @click="emit('review', '')">查看 GitLab 设置</button>
    </div>
    <div v-show="!configError" class="builder">
      <form @submit.prevent="download">
        <fieldset :disabled="busy">
          <label class="wide">项目模板
            <select v-model="kind" class="select" aria-label="项目模板" @change="changeTemplate">
              <option v-for="item in templates" :key="item.id" :value="item.id">{{ item.name }} · {{ item.type }}</option>
            </select>
          </label>
          <p class="wide">{{ chosen.description }}</p>
          <label class="wide">任务根目录
            <select class="select mono" v-model="root" :disabled="!config" aria-label="任务根目录">
              <option v-if="!root" value="" disabled>请选择根目录</option>
              <option v-for="item in config?.task_roots" :key="item" :value="item">{{ item }}</option>
            </select>
          </label>
          <label>任务分类<input v-model.trim="group" class="input" maxlength="80" placeholder="例如 报表" required></label>
          <label>任务目录名<input v-model.trim="folder" class="input" maxlength="80" placeholder="例如 daily_report" required></label>
        </fieldset>
        <p v-if="!issue" class="path-hint">分类和目录名支持中英文、数字、下划线和连字符，不能以下划线开头。解压前请确认目标目录为空。</p>
        <p v-if="issue" class="invalid" role="alert">{{ issue }}</p>
        <p v-if="failure" class="inline-alert danger" role="alert">{{ failure }}</p>
        <div class="actions">
          <button class="btn primary" :disabled="busy || !valid">
            <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 2v10m-4-4 4 4 4-4M3 13v4h14v-4" /></svg>
            {{ downloading ? '正在生成…' : '下载任务模板 ZIP' }}
          </button>
          <button type="button" class="btn" :disabled="busy || !valid" @click="copy">{{ copyLabel || '复制任务目录' }}</button>
        </div>
      </form>
      <div class="preview">
        <div class="repo">
          <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="5" cy="4" r="2"/><circle cx="5" cy="16" r="2"/><circle cx="15" cy="4" r="2"/><path d="M5 6v8m10-8c0 7-10 2-10 8"/></svg>
          <strong>{{ config?.project || '未配置 GitLab 项目' }}</strong>
          <code v-if="config?.target">{{ config.target }}</code>
        </div>
        <div class="file">
          <span>仓库内的 Python 入口</span>
          <code v-if="valid">{{ directory }}/<b>main.py</b></code>
          <p v-else>目录填写完整后显示入口路径</p>
        </div>
        <ol>
          <li><div><strong>解压到仓库根目录</strong><p>ZIP 已包含任务根目录，无需再创建同名文件夹。</p></div></li>
          <li><div><strong>提交并合并任务代码</strong><p>将解压后的文件合并到目标分支。平台会自动生成任务标识。</p></div></li>
          <li><div><strong>在任务更新中审查</strong><p>点击“立即检查”，核对入口和差异，准备依赖后试运行。</p></div></li>
        </ol>
        <p class="expectation" :class="{ caution: chosen.warning }">{{ chosen.expect }}</p>
        <p v-if="config && !config.enabled" class="hint">仓库检查尚未启用，可先下载模板，再到任务更新中配置。</p>
        <p v-if="downloaded" class="downloaded" role="status">已请求下载 {{ downloaded }}。请完成合并后再检查，平台尚未创建任务。</p>
        <button class="btn next" type="button" :disabled="busy || !valid" @click="emit('review', directory)"><ActionIcon name="task" />到任务更新定位目录</button>
      </div>
    </div>
  </section>
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { api } from '../api';
import { copyText } from '../clipboard';
import { templates, directoryError } from '../taskStarter.js';

const draft = defineModel('draft', { required: true });
const emit = defineEmits(['review']);
const kind = ref(draft.value.kind || 'outputs');
const chosen = computed(() => templates.find(item => item.id === kind.value));
const root = ref(draft.value.root || ''), group = ref(draft.value.group ?? '示例任务');
const suggested = item => item.folder || item.id;
const folder = ref(draft.value.folder ?? suggested(chosen.value));
let previous = chosen.value;
const config = ref(null), configError = ref(''), loading = ref(false), downloading = ref(false);
const busy = computed(() => loading.value || downloading.value);
const directory = computed(() => [root.value, group.value, folder.value].join('/'));
const issue = computed(() => config.value ? directoryError({
  root: root.value, group: group.value, folder: folder.value,
}, config.value) : '');
const valid = computed(() => Boolean(config.value && !issue.value));
const downloaded = ref(''), copyLabel = ref(''), failure = ref('');
const abort = new AbortController();
let copyTimer;
onBeforeUnmount(() => { abort.abort(); clearTimeout(copyTimer); });
watch([kind, root, group, folder], ([kind, root, group, folder]) => {
  draft.value = { kind, root, group, folder };
  downloaded.value = copyLabel.value = failure.value = '';
});
function changeTemplate() {
  if (folder.value === suggested(previous)) folder.value = suggested(chosen.value);
  previous = chosen.value;
}
async function load() {
  if (busy.value) return;
  loading.value = true;
  configError.value = downloaded.value = failure.value = '';
  try {
    const data = await api.gitlabConfiguration();
    if (abort.signal.aborted) return;
    if (!Array.isArray(data?.task_roots) || !data.task_roots.length) throw new Error('未读取到仓库的任务根目录。');
    const { project, target, enabled, task_roots, tasks = [] } = data;
    config.value = { project, target, enabled, task_roots, tasks };
    if (!root.value) root.value = task_roots[0];
    else if (!task_roots.includes(root.value)) root.value = '';
  } catch (err) {
    config.value = null;
    configError.value = err.message;
  } finally {
    loading.value = false;
  }
}
onMounted(load);
async function copy() {
  const path = directory.value;
  const success = await copyText(path);
  if (abort.signal.aborted || path !== directory.value) return;
  copyLabel.value = success ? '目录已复制' : '请手动复制目录';
  clearTimeout(copyTimer);
  copyTimer = setTimeout(() => { copyLabel.value = ''; }, 2600);
}
async function download() {
  if (busy.value || !valid.value) return;
  downloading.value = true;
  downloaded.value = failure.value = '';
  try {
    const blob = await api.taskStarter({
      kind: kind.value, root: root.value, group: group.value, folder: folder.value,
    }, abort.signal);
    if (abort.signal.aborted) return;
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = folder.value + '-starter.zip';
    document.body.append(link);
    try {
      link.click();
      downloaded.value = link.download;
    } finally {
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    }
  } catch (err) {
    if (!abort.signal.aborted) failure.value = '模板生成失败。' + err.message;
  } finally {
    downloading.value = false;
  }
}
</script>

<style scoped>
.starter { container: starter / inline-size; min-width: 0; display: grid; grid-template-columns: minmax(0,1fr); gap: 18px; }
header, .actions, .repo { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
header { justify-content: space-between; }
h3 { font-size: 18px; margin: 0 0 4px; color: var(--ink-strong); }
p { margin: 0; line-height: 1.6; color: var(--muted-strong); font-size: 13px; overflow-wrap: anywhere; }
svg { width: 17px; height: 17px; fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
.builder { display: grid; grid-template-columns: minmax(0,1fr) minmax(0,1.12fr); gap: 24px; align-items: start; }
form, fieldset, .preview { display: grid; gap: 14px; min-width: 0; grid-template-columns: minmax(0,1fr); }
form { padding-top: 4px; }
fieldset { margin: 0; padding: 0; border: 0; grid-template-columns: repeat(2,minmax(0,1fr)); }
fieldset p { margin-top: -9px; }
.wide { grid-column: 1 / -1; }
label { display: grid; gap: 6px; min-width: 0; font-size: 13px; font-weight: 550; }
label .input, label .select { min-width: 0; font-size: 14px; font-weight: 400; }
.path-hint { font-size: 12px; color: var(--muted); }
.invalid { color: var(--danger); }
.preview { background: var(--panel-soft); border: 1px solid var(--line); border-radius: var(--radius); padding: 18px; overflow-wrap: anywhere; gap: 12px; }
.repo svg, .file b { color: var(--brand-strong); }
.repo code { color: var(--brand-strong); background: var(--brand-soft); border-radius: 5px; padding: 2px 6px; font-size: 12px; }
.file { display: grid; gap: 4px; font-size: 13px; padding-bottom: 12px; border-bottom: 1px solid var(--line); }
.file span { color: var(--muted); font-size: 12px; }
.file code { user-select: all; }
ol { display: grid; gap: 10px; padding: 0; margin: 0; list-style: none; counter-reset: steps; }
li { counter-increment: steps; display: flex; gap: 10px; }
li::before { content: counter(steps); display: grid; place-items: center; font-size: 12px; font-weight: 650;
  flex: 0 0 22px; height: 22px; border-radius: 50%; background: var(--brand-soft); color: var(--brand-strong); }
.expectation { padding: 8px 10px; border-left: 2px solid var(--brand); background: var(--panel); }
.caution { color: var(--warning-ink); background: var(--warning-soft); }
.downloaded { color: var(--success); }
.next { justify-self: start; }
@container starter (max-width: 760px) {
  .builder { grid-template-columns: minmax(0,1fr); gap: 16px; }
  .preview { padding: 14px; }
}
@container starter (max-width: 440px) {
  fieldset { grid-template-columns: minmax(0,1fr); }
  .actions button { flex: 1 1 auto; }
  .next { justify-self: stretch; white-space: normal; }
}
</style>
