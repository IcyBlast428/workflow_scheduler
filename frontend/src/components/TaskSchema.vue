<template>
  <div class="task-schema">
    <div v-if="error" class="inline-alert danger" role="alert">
      {{ error }}
      <button v-if="!ddl" class="btn" type="button" @click="work(load)">重试</button>
    </div>
    <p v-if="message" role="status">{{ message }}</p>
    <p v-if="!ddl && busy" class="hint" role="status">正在读取 DDL 与标签…</p>

    <div v-if="ddl" class="schema-grid">
      <section class="schema-card" aria-label="数据库 DDL">
        <header class="schema-heading">
          <h4>数据库 DDL</h4>
          <code class="hint">{{ ddl.file }}</code>
        </header>
        <form class="schema-form" @submit.prevent="saveDraft">
          <textarea v-model="content" aria-label="DDL 内容" class="input mono ddl-editor" spellcheck="false"
            :readonly="!editable || busy" />
          <div v-if="editable" class="draft-actions">
            <label>修改说明
              <input v-model="note" class="input" maxlength="500" :readonly="busy" />
            </label>
            <button type="submit" class="btn primary" :disabled="busy || !note.trim()">保存 DDL 草稿</button>
          </div>
        </form>

        <details v-if="ddl.history.length" class="disclosure">
          <summary>DDL 历史</summary>
          <ul class="ddl-history">
            <li v-for="item in ddl.history" :key="item.revision">
              <div class="history-row">
                <div class="history-name">
                  <strong>v{{ item.revision }} · {{ item.note }}</strong>
                  <small class="hint">{{ item.actor }} · {{ displayDateTime(item.at) }}</small>
                </div>
                <button class="btn" type="button" :aria-expanded="selected === item.revision"
                  @click="selected = selected === item.revision ? null : item.revision">
                  {{ selected === item.revision ? '收起版本' : '查看版本' }}
                </button>
                <button v-if="editable" class="btn" type="button" :disabled="busy" @click="restore(item)">载入编辑器</button>
              </div>
              <pre v-if="selected === item.revision" class="log-pre">{{ item.content }}</pre>
            </li>
          </ul>
        </details>

        <details v-if="ddl.diff" class="disclosure">
          <summary>草稿差异</summary>
          <pre class="disclosure-body log-pre">{{ ddl.diff }}</pre>
        </details>
        <details v-if="editable" class="disclosure">
          <summary>GitLab</summary>
          <div class="disclosure-body gitlab-actions">
            <div class="schema-actions">
              <button type="button" class="btn" :disabled="busy" @click="importRemote">载入 GitLab 最新 DDL</button>
              <button type="button" class="btn" :disabled="busy || !ddl.current.revision || dirty" @click="previewGit">预览 GitLab 提交</button>
            </div>
            <template v-if="preview">
              <p class="hint">{{ preview.branch }} → {{ preview.target }}</p>
              <pre class="log-pre">{{ preview.diff }}</pre>
              <div class="schema-actions">
                <button type="button" class="btn primary" :disabled="busy || dirty" @click="submitGit">提交到独立分支</button>
                <button type="button" class="btn" :disabled="busy" @click="preview = null">取消预览</button>
              </div>
            </template>
            <a v-if="receipt" class="btn subtle" :href="receipt.url" target="_blank" rel="noopener noreferrer">在 GitLab 创建合并请求</a>
          </div>
        </details>
      </section>

      <section class="schema-card" aria-label="任务标签">
        <h4>任务标签</h4>
        <ul v-if="tags.length" class="schema-tags">
          <li v-for="tag in tags" :key="tag" class="tag info">
            <span>{{ tag }}</span>
            <button v-if="editable" class="remove-tag" type="button" :disabled="busy"
              :aria-label="'移除标签 ' + tag" @click="tags = tags.filter(value => value !== tag)"><ActionIcon name="close" /></button>
          </li>
        </ul>
        <p v-else-if="!editable" class="hint">暂无标签</p>
        <form v-if="editable" class="schema-form" @submit.prevent="saveTags">
          <div class="tag-entry">
            <input ref="tagField" v-model="tagInput" aria-label="标签名称" placeholder="输入标签" class="input" :readonly="busy"
              @keydown.enter="acceptTagKey" />
            <button type="button" class="btn" :disabled="busy || !tagInput.trim() || Boolean(tagError)" @click="addTag">添加</button>
          </div>
          <p v-if="tagError" class="hint" role="status">{{ tagError }}</p>
          <button type="submit" class="btn save-tags" :disabled="busy || !tagsDirty || Boolean(tagError)">保存标签</button>
        </form>
      </section>
    </div>
  </div>
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { api } from '../api';
import { useUnsavedChanges } from '../composables/useUnsavedChanges';
import { displayDateTime } from '../timebase';

const props = defineProps({ pid: String, editable: Boolean, confirm: Function });
const ddl = ref(null);
const content = ref('');
const note = ref('');
const tags = ref([]);
const tagInput = ref('');
const tagField = ref(null);
const tagRevision = ref(0);
const error = ref('');
const message = ref('');
const busy = ref(false);
const preview = ref(null);
const receipt = ref(null);
const selected = ref(null);
let alive = true;

const draftTags = computed(() => {
  const value = tagInput.value.trim();
  return value && !tags.value.includes(value) ? [...tags.value, value] : tags.value;
});
const tagError = computed(() => {
  if (draftTags.value.length > 20) return '最多可添加 20 个标签。';
  if ([...tagInput.value.trim()].length > 40) return '每个标签最多 40 个字。';
  return '';
});
const editing = () => Boolean(ddl.value && props.editable);
const { dirty, saved } = useUnsavedChanges(() => content.value, editing);
const { dirty: tagsDirty, saved: tagsSaved } = useUnsavedChanges(() => draftTags.value, editing);

async function work(action) {
  if (busy.value) return;
  busy.value = true;
  error.value = '';
  message.value = '';
  try {
    await action();
  } catch (reason) {
    if (alive) error.value = reason.message;
  } finally {
    busy.value = false;
  }
}

function applyDraft(value) {
  ddl.value = value;
  content.value = value.current.content;
  note.value = '';
  preview.value = null;
  saved();
}

function applyTags(value) {
  tags.value = value.tags;
  tagRevision.value = value.revision;
  tagInput.value = '';
  tagsSaved();
}

async function load() {
  const [draft, labels] = await Promise.all([api.taskDdl(props.pid), api.taskTags(props.pid)]);
  if (!alive) return;
  applyDraft(draft);
  applyTags(labels);
}

function addTag() {
  if (busy.value || tagError.value) return;
  tags.value = draftTags.value;
  tagInput.value = '';
  tagField.value?.focus();
}

function acceptTagKey(event) {
  if (event.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  addTag();
}

function saveTags() {
  if (!tagsDirty.value || tagError.value) return;
  return work(async () => {
    const value = await api.saveTaskTags(props.pid, { revision: tagRevision.value, tags: draftTags.value });
    if (!alive) return;
    applyTags(value);
    message.value = '标签已保存。';
  });
}

function changeDraft(action, fields, successMessage) {
  return work(async () => {
    const value = await api.changeTaskDdl(props.pid, { action, revision: ddl.value.current.revision, ...fields });
    if (!alive) return;
    const history = [value, ...ddl.value.history].slice(0, 100);
    applyDraft({ ...ddl.value, current: value, history, diff: '' });
    message.value = successMessage;
    const fresh = await api.taskDdl(props.pid);
    if (alive && fresh.current.revision === value.revision) ddl.value = fresh;
  });
}

function saveDraft() {
  if (!note.value.trim()) return;
  return changeDraft('save', { content: content.value, note: note.value }, 'DDL 草稿已保存并记录历史。');
}

async function importRemote() {
  const accepted = await props.confirm({
    title: '载入 GitLab 最新 DDL',
    message: '将用 GitLab 文件替换编辑器内容，并保存为新的 DDL 版本。',
    confirmText: '载入最新版本',
    danger: true,
  });
  if (accepted && alive) return changeDraft('import', {}, '已载入 GitLab 最新 DDL。');
}

function previewGit() {
  return work(async () => {
    const value = await api.changeTaskDdl(props.pid, { action: 'preview', revision: ddl.value.current.revision });
    if (!alive) return;
    preview.value = value;
    receipt.value = null;
  });
}

async function submitGit() {
  const accepted = await props.confirm({
    title: '提交 DDL 到 GitLab',
    message: '将 DDL 提交到独立分支 ' + preview.value.branch + '。之后可在 GitLab 创建合并请求。',
    confirmText: '提交独立分支',
  });
  if (!accepted || !alive) return;
  return work(async () => {
    const value = await api.changeTaskDdl(props.pid, { action: 'submit', token: preview.value.token });
    if (!alive) return;
    receipt.value = value;
    preview.value = null;
    message.value = 'DDL 已提交到 GitLab。';
  });
}

async function restore(item) {
  if (dirty.value && !await props.confirm({
    title: '载入历史版本',
    message: '将用历史版本替换当前未保存的 DDL。',
    confirmText: '载入版本',
    danger: true,
  })) return;
  if (!alive) return;
  content.value = item.content;
  note.value = '恢复自 v' + item.revision;
  preview.value = null;
}

onMounted(() => work(load));
onBeforeUnmount(() => { alive = false; });
</script>

<style scoped>
.task-schema, .schema-form, .gitlab-actions, .schema-card {
  display: grid;
  gap: 12px;
  min-width: 0;
}
.task-schema h4, .task-schema p { margin: 0; }
.schema-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(225px, 270px);
  gap: 12px;
  align-items: start;
}
.schema-card {
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--panel-soft);
}
.schema-heading, .schema-actions, .history-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.schema-heading { justify-content: space-between; }
.ddl-editor {
  width: 100%;
  min-height: 248px;
  resize: vertical;
  padding: 12px;
  tab-size: 4;
  line-height: 1.6;
}
.draft-actions {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: end;
  gap: 8px;
}
.draft-actions label { display: grid; gap: 4px; }
.tag-entry { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 6px; }
.save-tags { justify-self: start; }
.schema-tags, .ddl-history { margin: 0; list-style: none; }
.schema-tags { display: flex; flex-wrap: wrap; gap: 6px; padding: 0; }
.schema-tags .tag { max-width: 100%; white-space: normal; overflow-wrap: anywhere; }
.remove-tag {
  display: inline-grid;
  place-items: center;
  flex: none;
  border: 0;
  border-radius: 50%;
  padding: 0;
  width: 24px;
  height: 24px;
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.remove-tag:hover { background: var(--panel-soft); }
.remove-tag:disabled { cursor: default; }
.ddl-history { display: grid; gap: 8px; padding: 8px 12px; }
.ddl-history li + li { border-top: 1px solid var(--line); padding-top: 8px; }
.history-name { min-width: 0; flex: 1 1 130px; overflow-wrap: anywhere; }
.history-name small { display: block; margin-top: 3px; }
.task-schema .log-pre {
  max-height: 300px;
  overflow: auto;
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.ddl-history .log-pre { margin-top: 8px; }
@media (max-width: 760px) {
  .schema-grid { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 460px) {
  .draft-actions { grid-template-columns: minmax(0, 1fr); }
  .draft-actions .btn { justify-self: start; }
}
</style>
