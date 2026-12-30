<template>
  <details ref="guide" class="task-guide surface-card" @toggle="opened">
    <summary>任务编写示例</summary>
    <div class="guide-content">
      <template v-if="!editing">
        <div class="guide-filters">
          <input ref="search" class="input" v-model="keyword" type="search" aria-label="查找任务示例"
            placeholder="查找名称、说明、文件名或源码" autocomplete="off" />
          <select class="select" aria-label="示例语言" v-model="language">
            <option value="">全部语言</option>
            <option v-for="(name, key) in languages" :key="key" :value="key">{{ name }}</option>
          </select>
          <button type="button" class="btn" :disabled="loading" @click="load">刷新示例</button>
          <button type="button" class="btn" :disabled="loading || !loaded || full" @click="create">新增示例类型</button>
        </div>
        <div class="guide-count hint">
          <span aria-live="polite">匹配 {{ matches.length }} / {{ examples.length }} 个示例</span>
          <button v-if="keyword || language" class="btn subtle" @click="clearFilters"><ActionIcon name="close" />清空筛选</button>
          <span v-if="full">已达 100 个示例上限</span>
        </div>
        <p v-if="loading" role="status">正在读取示例…</p>
        <p v-else-if="error" class="inline-alert danger" role="alert">
          {{ error }} <button type="button" class="btn" @click="load">重新读取</button>
        </p>
        <div v-if="example" ref="viewer" class="guide-layout" tabindex="-1">
          <div ref="topics" class="guide-topics" role="group" aria-label="任务示例类型">
            <button v-for="item in matches" :key="item.id" class="btn"
              :aria-label="item.title" :title="item.title" :aria-pressed="example.id === item.id"
              @click="select(item)">
              <span>{{ item.title }}</span>
              <small>{{ languages[item.language] || item.language }}</small>
            </button>
          </div>
          <section class="guide-example" aria-label="任务示例内容">
            <div class="guide-heading">
              <h3>{{ example.title }}</h3>
              <button class="btn" :disabled="loading" @click="edit">编辑此示例</button>
            </div>
            <p v-if="example.description">{{ example.description }}</p>
            <p v-if="example.database" class="inline-alert info">
              请先在“数据库连接”中保存 mysql_orders 并授权任务使用，或替换为已授权的业务连接标识。
              查询示例需要 orders(id, status) 表，事务示例使用独立演示表 task_demo_items(id, status)。
              任务不能使用保留标识 platform。
            </p>
            <div class="filter-actions">
              <button class="btn primary" @click="copy">复制代码</button>
              <button class="btn guide-download" @click="download">下载 {{ example.filename }}</button>
            </div>
            <p v-if="message && !loading" class="hint" role="status">{{ message }}</p>
            <CodeBlock class="guide-code" :key="example.id" :code="example.code" :language="example.language" />
            <p v-if="example.note" class="hint">{{ example.note }}</p>
          </section>
        </div>
        <p v-else-if="!loading && !error" class="guide-empty hint">
          {{ examples.length ? '没有匹配的示例，请更换关键词或语言。' : '暂无任务示例，可新增示例类型。' }}
        </p>
      </template>

      <form v-else class="guide-editor" aria-label="编辑任务示例" @submit.prevent="save">
        <div class="guide-heading" ref="editor" tabindex="-1">
          <h3>{{ draft.id ? '编辑示例' : '新增示例类型' }}</h3>
          <span class="tag warning" v-if="dirty">未保存</span>
          <span class="hint">保存后所有管理员都能看到修改。此处不会执行代码。</span>
        </div>
        <fieldset :disabled="saving || loading">
          <div class="filter-grid">
            <div class="form-row">
              <label for="example-title">示例类型名称</label>
              <input id="example-title" v-model.trim="draft.title" class="input" required maxlength="60" />
            </div>
            <div class="form-row">
              <label for="example-filename">下载文件名</label>
              <input id="example-filename" v-model.trim="draft.filename" class="input" required maxlength="100" />
            </div>
            <div class="form-row">
              <label for="example-language">代码语言</label>
              <select id="example-language" v-model="draft.language" class="select">
                <option v-for="(name, key) in languages" :key="key" :value="key">{{ name }}</option>
              </select>
            </div>
            <label class="checkbox-row"><input v-model="draft.database" type="checkbox" />显示数据库使用说明</label>
          </div>
          <div class="form-row">
            <label for="example-description">示例说明</label>
            <textarea id="example-description" v-model="draft.description" class="input" rows="2" maxlength="1000"></textarea>
          </div>
          <div class="form-row">
            <label for="example-note">补充提示</label>
            <textarea id="example-note" v-model="draft.note" class="input" rows="2" maxlength="2000"></textarea>
          </div>
          <div class="form-row">
            <div class="guide-heading">
              <label for="example-code">示例源码</label>
              <span class="hint">{{ draft.code.length }} / 65536</span>
            </div>
            <textarea id="example-code" v-model="draft.code" class="input guide-source" rows="13"
              maxlength="65536" required spellcheck="false"></textarea>
          </div>
          <details class="disclosure" @toggle="preview = $event.target.open">
            <summary>预览代码高亮</summary>
            <div v-if="preview" class="disclosure-body">
              <CodeBlock class="guide-code" :code="draft.code" :language="draft.language" label="编辑预览代码" />
            </div>
          </details>
          <p v-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
          <div v-if="conflict" class="guide-conflict">
            <button v-if="!latest" class="btn" type="button" @click="load">{{ loading ? '读取中…' : '读取最新版本' }}</button>
            <template v-else>
              <h3>核对最新版本 · {{ latest.title }}</h3>
              <p>{{ latest.filename }} · {{ languages[latest.language] }} · {{ latest.database ? '显示' : '隐藏' }}数据库使用说明</p>
              <p v-if="latest.description">{{ latest.description }}</p>
              <p v-if="latest.note">{{ latest.note }}</p>
              <CodeBlock class="guide-code" :code="latest.code" :language="latest.language" label="最新版本源码" />
              <label class="checkbox-row"><input type="checkbox" v-model="reviewed" />已核对最新版本，保存时用当前草稿覆盖</label>
            </template>
          </div>
          <div class="filter-actions">
            <button class="btn primary" :disabled="conflict && !reviewed">{{ saving ? '保存中…' : '保存示例' }}</button>
            <button class="btn" type="button" @click="cancel">取消编辑</button>
          </div>
        </fieldset>
      </form>

      <div class="guide-notes">
        <section>
          <h3>打包与发布</h3>
          <ol>
            <li>把 Python 入口 main.py 放在任务根目录，按相对路径提交其他模块、SQL 和资源文件。</li>
            <li>未提供 requirements.txt 时，平台会识别代码与公共模块依赖，可在版本页补充包名。使用 Nexus 安装时请检查仓库是否有对应包。</li>
            <li>离线模式下，全部间接依赖也必须锁定，并提供 wheels/。每个任务版本使用独立环境。</li>
            <li>合并到 GitLab 后，在“任务更新”中选择入口、检查依赖和差异，再确认发布。首次发布后先手动执行，核对输出，再启用调度。</li>
          </ol>
        </section>
        <section>
          <h3>连接、日志与重复执行</h3>
          <ul>
            <li>使用 with NewDB(...) 自动归还连接。同一进程复用连接池，不同执行子进程使用各自的连接池。</li>
            <li>SQL 参数单独传递，大量操作分批处理。使用目标数据库支持的语法。</li>
            <li>使用 print(..., flush=True) 在执行记录中查看输出。遇到错误请抛出异常，让平台标记失败。</li>
            <li>脚本结束即完成一次执行。请确保任务可以安全重试，避免启动无限循环或另一个定时器。持久数据写入 WFS_TASK_DATA_DIR，并安排保留与清理。</li>
          </ul>
        </section>
      </div>
    </div>
  </details>
</template>
<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import ActionIcon from './ActionIcon.vue';
import { computed, nextTick, ref, watch } from 'vue';
import { api } from '../api';
import { copyText } from '../clipboard';
import { useUnsavedChanges } from '../composables/useUnsavedChanges';
import CodeBlock from './CodeBlock.vue';

const props = defineProps({ confirm: Function });
const languages = { python: 'Python', sql: 'SQL', bash: 'Shell', json: 'JSON', plaintext: '纯文本 / requirements' };
const guide = ref(null), search = ref(null), viewer = ref(null), topics = ref(null), editor = ref(null);
const examples = ref([]), keyword = ref('');
const selected = useViewPreference('examples.topic', 'hello', id => typeof id === 'string' && id.length > 0 && id.length <= 200);
const language = useViewPreference('examples.language', '', ['', ...Object.keys(languages)]);
const loading = ref(false), loaded = ref(false), error = ref(''), message = ref('');
const editing = ref(false), saving = ref(false), preview = ref(false), draft = ref({});
const conflict = ref(false), latest = ref(null), reviewed = ref(false);
const { dirty, saved } = useUnsavedChanges(() => draft.value, () => editing.value);
const full = computed(() => examples.value.length >= 100);
const matches = computed(() => {
  const term = keyword.value.trim().toLowerCase();
  return examples.value.filter(item => {
    if (language.value && language.value !== item.language) return false;
    return !term || [item.title, item.filename, item.description, item.note, item.code]
      .some(value => value?.toLowerCase().includes(term));
  });
});
// 筛选时临时展示首个匹配项，不用它覆盖用户主动选择的示例。
const example = computed(() => matches.value.find(item => item.id === selected.value) || matches.value[0]);

function clearFilters() {
  keyword.value = language.value = '';
}
function select(item) {
  selected.value = item.id;
  message.value = '';
}
function positionSelection() {
  const list = topics.value;
  const active = list?.querySelector('[aria-pressed="true"]');
  if (!active) return;
  const box = list.getBoundingClientRect();
  const item = active.getBoundingClientRect();
  if (item.top < box.top) list.scrollTop += item.top - box.top;
  else if (item.bottom > box.bottom) list.scrollTop += item.bottom - box.bottom;
}
watch([matches, example, editing], positionSelection, { flush:'post' });
watch(topics, (list, _, cleanup) => {
  if (!list) return;
  const observer = new ResizeObserver(positionSelection);
  observer.observe(list);
  cleanup(() => observer.disconnect());
});
watch([keyword, language], () => { message.value = ''; }, { flush:'sync' });

async function focusArea(area) {
  await nextTick();
  const target = area.value || search.value;
  target?.focus({ preventScroll:true });
  target?.scrollIntoView({ block:'start' });
}
async function reveal(term) {
  guide.value.open = true;
  if (!editing.value && typeof term === 'string') {
    language.value = '';
    keyword.value = term;
  }
  await focusArea(editing.value ? editor : search);
}
defineExpose({ reveal });

function opened(event) {
  if (!event.target.open) return;
  if (!loaded.value && !editing.value) load();
  else positionSelection();
}
async function load() {
  if (loading.value || (editing.value && !conflict.value)) return;
  loading.value = true;
  error.value = message.value = '';
  try {
    const { items } = await api.taskExamples();
    examples.value = items;
    loaded.value = true;
    if (conflict.value) {
      latest.value = items.find(item => item.id === draft.value.id);
      if (!latest.value) error.value = '未找到原示例，请先复制草稿内容。';
    }
  } catch (err) {
    error.value = err.message;
  } finally {
    loading.value = false;
  }
}

function begin(item) {
  draft.value = { database:false, ...item };
  saved();
  editing.value = true;
  preview.value = false;
  error.value = message.value = '';
  focusArea(editor);
}
function edit() {
  select(example.value);
  begin(example.value);
}
function create() {
  begin({
    title: '',
    filename: 'main.py',
    language: 'python',
    description: '',
    note: '',
    code: "def main():\n    print('Hello', flush=True)\n\n\nif __name__ == '__main__':\n    main()\n",
    revision: 0,
  });
}
function closeEditor() {
  editing.value = conflict.value = reviewed.value = false;
  error.value = '';
  latest.value = null;
  draft.value = {};
  saved();
  focusArea(viewer);
}
async function cancel() {
  if (saving.value || loading.value) return;
  if (dirty.value) {
    const question = '取消编辑会丢失当前示例的未保存内容。';
    const discard = props.confirm ? await props.confirm({
      title:'放弃未保存的修改？', message:question, confirmText:'放弃修改', cancelText:'继续编辑', danger:true,
    }) : window.confirm(question);
    if (!discard) return;
  }
  closeEditor();
}
async function save() {
  if (saving.value || loading.value || (conflict.value && !reviewed.value)) return;
  saving.value = true;
  error.value = '';
  try {
    // 仅在用户核对过最新内容后才使用新版本号，冲突时不自动重试。
    const item = await api.saveTaskExample({
      ...draft.value, revision:latest.value?.revision ?? draft.value.revision,
    });
    const index = examples.value.findIndex(entry => entry.id === item.id);
    if (index < 0) examples.value.push(item);
    else examples.value[index] = item;
    if (!matches.value.some(entry => entry.id === item.id)) clearFilters();
    select(item);
    closeEditor();
    message.value = '示例已保存。';
  } catch (err) {
    error.value = err.message;
    if (err.code === 'HTTP_409') {
      conflict.value = true;
      reviewed.value = false;
      latest.value = null;
    }
  } finally {
    saving.value = false;
  }
}
async function copy() {
  const current = example.value;
  const ok = await copyText(current.code);
  if (!editing.value && example.value === current) {
    message.value = ok ? '代码已复制。' : '浏览器未允许复制，请选中下方代码后复制。';
  }
}
function download() {
  const url = URL.createObjectURL(
    new Blob([example.value.code], { type: 'text/plain;charset=utf-8' }),
  );
  const link = document.createElement('a');
  link.href = url;
  link.download = example.value.filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
</script>
<style scoped>
.task-guide { min-width:0; container: library / inline-size; }
.task-guide > summary { cursor:pointer; font-weight:600; line-height:1.7; color:var(--ink-strong); }
.guide-content, .guide-editor fieldset, .guide-example, .guide-conflict {
  display:grid;
  grid-template-columns:minmax(0,1fr);
  align-content:start;
  gap:14px;
  min-width:0;
  overflow-wrap:anywhere;
}
.guide-content { margin-top:16px; }
.guide-content :is(p,h3) { margin:0; }
.guide-content p { line-height:1.75; }
.guide-content h3 { color:var(--ink-strong); font-size:15px; font-weight:600; }
.guide-content .hint { font-size:13px; }
.guide-filters {
  display:grid;
  grid-template-columns:minmax(160px,1fr) minmax(145px,190px) auto auto;
  align-items:center;
  gap:10px;
}
.guide-filters > *, .guide-editor fieldset > *, .form-row, .guide-notes > * { min-width:0; }
.guide-filters .input, .guide-heading, .guide-layout { scroll-margin-top:var(--guide-offset,86px); }
.guide-count,.guide-heading { display:flex; gap:8px 14px; flex-wrap:wrap; align-items:center; }
.guide-count { font-variant-numeric:tabular-nums; }
.guide-empty { padding:20px; background:var(--panel-soft); border-radius:var(--radius); text-align:center; }
.guide-layout {
  display:grid;
  grid-template-columns:clamp(210px,25%,280px) minmax(0,1fr);
  gap:20px;
  align-items:start;
}
.guide-topics {
  display:grid;
  grid-template-columns:minmax(0,1fr);
  gap:4px;
  overflow:auto;
  max-height:clamp(320px,61vh,620px);
  padding:5px;
  border:1px solid var(--line);
  border-radius:var(--radius);
  background:var(--panel-soft);
}
.guide-topics .btn {
  display:grid;
  grid-template-columns:minmax(0,1fr);
  justify-items:start;
  gap:5px;
  text-align:left;
  white-space:normal;
  padding:10px 12px;
  border-color:transparent;
  background:transparent;
}
.guide-topics .btn:hover { background:var(--panel); box-shadow:none; }
.guide-topics .btn[aria-pressed="true"] {
  background:var(--brand-soft);
  color:var(--brand-strong);
  border-color:var(--brand);
  font-weight:600;
}
.guide-topics .btn:focus-visible { outline-offset:-2px; }
.guide-topics .btn span {
  display:-webkit-box;
  -webkit-line-clamp:2;
  -webkit-box-orient:vertical;
  overflow:hidden;
  max-width:100%;
  min-width:0;
  overflow-wrap:anywhere;
}
.guide-topics small { color:var(--muted-strong); font-size:12px; line-height:1.3; font-weight:400; }
.guide-example { gap:12px; }
.guide-example .guide-heading { justify-content:space-between; }
.guide-example .guide-heading h3 { flex:1 1 155px; }
.guide-heading .btn { min-height:32px; padding:4px 10px; font-size:13px; }
.guide-download { display:block; white-space:normal; overflow-wrap:anywhere; text-align:left; max-width:100%; }
.guide-code {
  min-width:0;
  max-height:420px;
  overflow:auto;
  overflow-wrap:normal;
  margin:0;
  padding:16px;
  border:1px solid var(--line);
  border-radius:var(--radius);
  background:var(--panel-soft);
}
.guide-notes {
  display:grid;
  grid-template-columns:repeat(2,minmax(0,1fr));
  gap:20px;
  margin-top:4px;
  padding-top:18px;
  border-top:1px solid var(--line);
}
.guide-notes :is(ol,ul) { margin:8px 0 0; padding-left:19px; line-height:1.8; color:var(--muted-strong); font-size:13px; }
.guide-notes li + li { margin-top:6px; }
.guide-editor fieldset { border:0; padding:0; margin:16px 0 0; }
.guide-editor .filter-grid { grid-template-columns:repeat(2,minmax(0,1fr)); border:1px solid var(--line); border-radius:var(--radius); }
.guide-editor .checkbox-row { align-self:end; }
.guide-editor textarea { min-width:0; resize:vertical; line-height:1.65; }
.guide-editor .guide-source { font-family:var(--mono); min-height:240px; white-space:pre; tab-size:4; }
.guide-conflict { padding:14px; border:1px solid var(--line-strong); border-radius:var(--radius); background:var(--panel-soft); }
.guide-conflict .btn { justify-self:start; }
@container library (max-width:710px) {
  .guide-filters { grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; }
  .guide-filters .btn,.guide-filters .select { min-width:0; }
  .guide-layout,.guide-notes { grid-template-columns:minmax(0,1fr); gap:16px; }
  .guide-topics { max-height:205px; }
  .guide-topics .btn { display:flex; justify-content:space-between; align-items:center; padding:8px; gap:10px; }
  .guide-topics small { flex-shrink:0; max-width:32%; }
}
@container library (max-width:480px) {
  .guide-editor .filter-grid { grid-template-columns:minmax(0,1fr); }
  .guide-filters .input,.guide-filters .select { grid-column:1/-1; }
  .guide-filters .btn { padding-inline:6px; font-size:13px; }
  .guide-code { max-height:340px; padding:12px; }
  .guide-heading .hint { flex-basis:100%; }
}
</style>
