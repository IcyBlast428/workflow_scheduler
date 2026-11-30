<template>
  <section class="task-description" aria-label="任务说明">
    <header class="description-head">
      <div><h4>任务说明</h4><small v-if="description?.source === 'ai'" class="hint">AI 生成</small></div>
      <div v-if="description?.can_edit" class="filter-actions">
        <button v-if="!editing" type="button" class="btn" @click="startEditing()">编辑说明</button>
        <button v-if="canViewCode && !showGenerator" type="button" class="btn" :disabled="saving" @click="showGenerator = true">AI 起草说明</button>
      </div>
    </header>
    <template v-if="editing && description?.can_edit">
      <label :for="inputId">说明正文（Markdown）</label>
      <textarea :id="inputId" ref="editor" v-model="draft" class="input description-input" rows="8" maxlength="10000" :disabled="saving"></textarea>
      <p v-if="draft.length > 10000" class="hint">可保存最多 10000 字，请精简说明后保存。</p>
      <div v-if="conflict" class="inline-alert warning" role="alert">
        <strong>当前版本已更新，请对照后继续编辑。</strong>
        <details open><summary>已保存的说明</summary><MarkdownContent :content="conflict.text" /></details>
        <button type="button" class="btn" @click="acknowledgeConflict">保留草稿，按当前版本继续</button>
      </div>
      <p v-if="error" class="inline-alert warning" role="alert">{{ error }}</p>
      <div class="filter-actions">
        <button type="button" class="btn primary" :disabled="!dirty || saving || !!conflict || draft.length > 10000" @click="save">{{ saving ? '保存中…' : '保存说明' }}</button>
        <button type="button" class="btn" :disabled="saving" @click="cancel">取消编辑</button>
      </div>
    </template>
    <MarkdownContent v-else :content="description?.text ?? fallback" />
    <AiAnalysis v-if="showGenerator && description?.can_edit && canViewCode" :key="description.code_version"
      kind="description" title="AI 说明草稿" :context="{ pid }" start-on-mount>
      <template #actions="{ answer }">
        <button type="button" class="btn" :disabled="saving || answer.length > 10000" @click="useAiDraft(answer)">使用这份草稿</button>
        <p v-if="answer.length > 10000" class="hint">草稿超过 10000 字，可复制需要的部分到说明正文。</p>
      </template>
    </AiAnalysis>
  </section>
</template>

<script setup>
import { nextTick, ref, useId, watch } from 'vue';
import { api } from '../api';
import { useUnsavedChanges } from '../composables/useUnsavedChanges';
import AiAnalysis from './AiAnalysis.vue';
import MarkdownContent from './MarkdownContent.vue';

const props = defineProps({
  pid: { type: String, required: true },
  description: Object,
  fallback: { type: String, default: '' },
  canViewCode: Boolean,
  confirm: { type: Function, required: true },
});
const emit = defineEmits(['saved']);
const editing = ref(false), saving = ref(false), showGenerator = ref(false);
const editor = ref(null), draft = ref(''), error = ref(''), conflict = ref(null);
const inputId = useId();
const { dirty, saved } = useUnsavedChanges(() => draft.value, () => editing.value);
let base;

async function startEditing() {
  if (!props.description?.can_edit) return;
  if (!editing.value) {
    base = props.description;
    draft.value = base.text;
    saved();
    editing.value = true;
  }
  await nextTick();
  editor.value?.focus();
}

async function useAiDraft(answer) {
  if (dirty.value && draft.value !== answer && !await props.confirm({
    title: '替换正在编辑的说明？', message: '编辑框将使用这份 AI 草稿。', confirmText: '使用草稿', cancelText: '继续编辑',
  })) return;
  await startEditing();
  draft.value = answer;
  showGenerator.value = false;
}

function finishEditing() {
  editing.value = false;
  showGenerator.value = false;
  conflict.value = null;
  error.value = '';
  saved();
}

async function cancel() {
  if (dirty.value && !await props.confirm({
    title: '放弃未保存的说明？', message: '已保存的任务说明仍可在详情中查看。', confirmText: '放弃修改', cancelText: '继续编辑',
  })) return;
  finishEditing();
}

function acknowledgeConflict() {
  base = conflict.value;
  conflict.value = null;
}

async function save() {
  if (saving.value || !dirty.value || conflict.value) return;
  saving.value = true;
  error.value = '';
  try {
    // Persist against the revision first opened by the author, even after a detail refresh.
    const result = await api.saveTaskDescription({ pid: props.pid, text: draft.value, revision: base.revision, code_version: base.code_version });
    emit('saved', result, props.pid);
    finishEditing();
  } catch (reason) {
    if (reason.code === 'HTTP_409') {
      try {
        conflict.value = await api.taskDescription(props.pid);
        emit('saved', conflict.value, props.pid);
      } catch (refreshError) {
        error.value = `读取当前版本失败，草稿已保留。 ${refreshError.message}`;
      }
    } else error.value = reason.message;
  } finally {
    saving.value = false;
  }
}

watch(() => props.description?.can_edit, allowed => { if (!allowed) finishEditing(); });

// Only poll tasks eligible for their first description; stop after a few reads if AI is offline.
watch(() => props.description?.initial_pending, (pending, _, onCleanup) => {
  if (!pending) return;
  let active = true, timer;
  const delays = [10000, 20000, 30000, 60000, 60000];
  function check(index) {
    if (!active || index >= delays.length) return;
    timer = setTimeout(async () => {
      if (!document.hidden && !editing.value) {
        try {
          const result = await api.taskDescription(props.pid);
          if (active && !editing.value && !result.initial_pending) {
            emit('saved', result, props.pid);
            return;
          }
        } catch { /* Refreshing the detail manually will retry. */ }
      }
      check(index + 1);
    }, delays[index]);
  }
  check(0);
  onCleanup(() => { active = false; clearTimeout(timer); });
}, { immediate: true });
</script>

<style scoped>
.task-description{padding:0 0 20px;margin-bottom:20px;border-bottom:1px solid var(--line)}
.description-head,.description-head>div{display:flex;align-items:center;flex-wrap:wrap;gap:10px}
.description-head{justify-content:space-between;margin-bottom:12px}
.description-head h4{margin:0}
.description-head .btn{min-height:32px;padding:4px 10px}
.description-input{display:block;width:100%;resize:vertical;line-height:1.65;margin:6px 0 10px}
.task-description details{margin:10px 0}
.task-description .ai-analysis{margin-top:14px}
</style>
