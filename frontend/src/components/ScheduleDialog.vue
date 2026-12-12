<template>
  <ModalShell
    :open="open"
    :label="`任务配置：${task?.name || task?.id || '-'}`"
    panel-class="schedule-modal"
    drawer
    @close="requestClose"
  >
    <header class="modal-head">
      <div class="schedule-title">
        <h3 :title="task?.name || task?.id">任务配置：{{ task?.name || task?.id || '-' }}</h3>
        <p class="modal-subtitle">
          <template v-if="schedule">{{ firstConfiguration ? '首次配置' : '配置版本 ' + form.version }} · </template>北京时间（UTC+8）
        </p>
      </div>
      <nav v-if="schedule" class="schedule-links" aria-label="配置分区">
        <button type="button" :disabled="loading || saving" @click="jumpTo('.schedule-overview')">任务设置</button>
        <button type="button" :disabled="loading || saving" @click="jumpTo('.schedule-editor')">调度规则</button>
        <button type="button" :disabled="loading || saving" @click="jumpTo('.schedule-preview')">执行预览</button>
      </nav>
      <button class="btn icon-only" type="button" title="关闭" aria-label="关闭" :disabled="saving" @click="requestClose">×</button>
    </header>

    <div class="modal-body schedule-body">
      <LoadingStatus
        :active="loading || saving"
        :label="saving ? '正在保存配置…' : '正在读取配置…'"
        compact
      />
      <div v-if="error" class="inline-alert danger schedule-error" role="alert">
        <div>
          <strong>{{ !schedule || errorStage === 'load' ? '配置加载失败' : '配置保存失败' }}</strong>
          <span>{{ error }}</span>
          <span v-if="errorStage === 'conflict'">草稿已保留。请先核对变更，再重新加载最新版本。</span>
        </div>
        <button
          class="btn"
          type="button"
          :disabled="saving || loading"
          @click="$emit('reload', { dirty: changes.length > 0 })"
        >
          重新加载配置
        </button>
      </div>

      <form
        v-if="schedule"
        class="schedule-form"
        @submit.prevent="submit"
        :aria-busy="loading || saving"
        :inert="loading || saving"
      >
        <div ref="layout" class="schedule-layout">
          <ScheduleTaskSettings
            :key="task?.id"
            :form="form"
            :errors="settingErrors"
            :main-file-options="schedule.main_file_options || []"
            :owner-directory="ownerDirectory"
            :owner-labels="ownerLabels"
            :legacy-owner="baseline.owner_ids?.length ? '' : baseline.owner"
            :saving="saving"
            @load-owners="loadOwners"
          />
          <ScheduleTimingEditor :key="`rule-${task?.id}-${form.version}`" :form="form" :issue="ruleIssue">
            <SchedulePreview
              :enabled="form.enabled"
              :rule="scheduleRuleText(form)"
              :problem="problem"
              :preview="preview"
              :preview-loading="previewPending || previewLoading"
              :preview-error="previewError"
              @retry="requestPreview"
            />
          </ScheduleTimingEditor>
          <section v-if="changes.length" class="schedule-change-review" tabindex="-1" aria-label="保存前变更摘要">
            <strong>本次将修改 {{ changes.length }} 项</strong>
            <dl>
              <div v-for="change in changes" :key="change.key">
                <dt>{{ change.label }}</dt>
                <dd>
                  <span class="muted">{{ change.before }}</span>
                  <span class="review-arrow" aria-label="改为">→</span>
                  <strong>{{ change.after }}</strong>
                </dd>
              </div>
            </dl>
          </section>
        </div>

        <footer class="confirm-footer schedule-footer" :class="{ 'has-issue': firstIssue }">
          <div class="schedule-feedback" role="status">
            <button v-if="firstIssue" class="fix-rule" type="button" @click="focusIssue">
              {{ settingErrors[firstIssue.id] ? '检查任务设置' : '检查调度规则' }}
            </button>
            <button v-else-if="previewError" class="fix-rule" type="button" @click="jumpTo('.schedule-preview')">预览失败</button>
            <button v-else-if="changes.length" type="button" @click="jumpTo('.schedule-change-review')">
              查看 {{ changes.length }} 项变更
            </button>
            <span v-else>{{ firstConfiguration ? '可以保存当前默认配置。' : '尚未修改配置。' }}</span>
            <span v-if="changes.length || firstIssue" class="feedback-note">
              {{ firstIssue?.message || (previewError ? '请核对规则或重新预览' : form.enabled ? '保存后将按此规则自动调度' : '自动调度关闭，仅可手动触发') }}
            </span>
          </div>
          <button class="btn" type="button" @click="requestClose">取消</button>
          <button
            class="btn primary"
            type="submit"
            :disabled="!canSave"
          >
            {{ saving ? '保存中...' : '保存配置' }}
          </button>
        </footer>
      </form>
    </div>
  </ModalShell>
</template>

<script setup>
import ModalShell from './ModalShell.vue';
import { api } from '../api.js';
import { timestamp } from '../timebase.js';
import { computed, onUnmounted, reactive, ref, watch } from 'vue';
import {
  resetScheduleForm, defaultScheduleForm as defaultForm, familyForType, scheduleRule,
  scheduleRuleText, scheduleRuleIssue, scheduleSettingErrors, scheduleDraft,
} from '../scheduleForm.js';
import ScheduleTaskSettings from './ScheduleTaskSettings.vue';
import ScheduleTimingEditor from './ScheduleTimingEditor.vue';
import SchedulePreview from './SchedulePreview.vue';
import LoadingStatus from './LoadingStatus.vue';

const props = defineProps({
  open: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
  saving: { type: Boolean, default: false },
  error: { type: String, default: '' },
  errorStage: { type: String, default: '' },
  preview: { type: Array, default: () => [] },
  previewLoading: { type: Boolean, default: false },
  previewError: { type: String, default: '' },
  task: { type: Object, default: null },
  schedule: { type: Object, default: null },
});

const emit = defineEmits(['close', 'save', 'preview', 'reload']);

const form = reactive(defaultForm());
const baseline = ref({});
const layout = ref(null);
const ownerDirectory = reactive({ data: null, loading: false, error: false });
let ownerRequest = 0;
const ownerLabels = computed(() => {
  const savedNames = String(baseline.value.owner || '').split('、');
  const labels = new Map((baseline.value.owner_ids || []).map((id, index) => (
    [id, savedNames[index] || '已保存的负责人']
  )));
  for (const person of ownerDirectory.data?.items || []) {
    labels.set(person.id, person.label);
  }
  return labels;
});
const fieldLabels = {
  enabled: '自动调度', task_name: '任务名称', main_file: '执行入口',
  max_instances: '同时执行上限', timeout_seconds: '超时（秒）', owner_ids: '负责人',
  owner_email_on_success: '成功时发送输出', owner_email_on_failure: '失败或超时时发送错误信息',
  memory_mb: '内存（MiB）', cpu_seconds: 'CPU 时间（秒）', file_mb: '单文件（MiB）',
  misfire_grace_seconds: '延迟容忍（秒）',
};
function displayChange(key, value) {
  if (key === 'enabled') return value ? '启用' : '关闭';
  if (key === 'owner_email_on_success' || key === 'owner_email_on_failure') {
    return value ? '发送' : '关闭';
  }
  if (key === 'owner_ids') {
    return value?.map(id => ownerLabels.value.get(id) || '已选负责人').join('、') || '未选择';
  }
  return value == null || value === '' ? '未填写' : String(value);
}

const ruleKey = computed(() => JSON.stringify(scheduleRule(form)));
// A one-off time can pass while the editor is open, even without another edit.
const now = ref(Date.now());
watch(
  () => props.open && form.schedule_type === 'once_at' && form.run_datetime,
  (value, _, onCleanup) => {
    if (!value || typeof window === 'undefined') return;
    let timer;
    function checkTime() {
      now.value = Date.now();
      const delay = timestamp(value) - now.value;
      if (delay > 0) timer = window.setTimeout(checkTime, Math.min(delay, 2_147_483_647));
    }
    checkTime();
    onCleanup(() => window.clearTimeout(timer));
  },
  { immediate: true },
);
// 预览只校验当前调度规则。资源等设置错误阻止保存，但不干扰有效的预览。
const ruleIssue = computed(() => scheduleRuleIssue(form, now.value));
const problem = computed(() => ruleIssue.value?.message || '');
const settingErrors = computed(() => scheduleSettingErrors(form));
const firstIssue = computed(() => {
  const id = Object.keys(settingErrors.value)[0];
  return id ? { id, message: settingErrors.value[id] } : ruleIssue.value;
});
const changes = computed(() => {
  const saved = baseline.value;
  const draft = scheduleDraft(form, saved);
  const items = Object.entries(fieldLabels)
    .filter(([key]) => JSON.stringify(draft[key]) !== JSON.stringify(saved[key]))
    .map(([key, label]) => ({
      key, label, before: displayChange(key, saved[key]), after: displayChange(key, draft[key]),
    }));
  if (ruleKey.value !== JSON.stringify(scheduleRule(saved))) {
    items.push({
      key: 'rule', label: '调度规则', before: scheduleRuleText(saved) || '未设置',
      after: problem.value || scheduleRuleText(form),
    });
  }
  return items;
});
const firstConfiguration = computed(() => Boolean(props.schedule)
  && props.schedule.source !== 'database'
  && !props.schedule.configured
  && Number(props.schedule.version ?? props.schedule.form?.version ?? 0) === 0);
const canSave = computed(() => props.open && props.schedule && !props.loading
  && !props.saving && !firstIssue.value && props.errorStage !== 'conflict'
  && (firstConfiguration.value || changes.value.length > 0));
function requestClose() {
  if (!props.saving) emit('close', { dirty: changes.value.length > 0 });
}

function jumpTo(selector) {
  const section = layout.value?.querySelector(selector);
  section?.focus({ preventScroll: true });
  section?.scrollIntoView({ block: 'start' });
}

function focusIssue() {
  const field = layout.value?.querySelector('#' + firstIssue.value.id);
  if (!field) return;
  const details = field.closest('details');
  if (details) details.open = true;
  field.focus({ preventScroll: true });
  field.scrollIntoView({ block: 'center' });
}

watch([() => props.open, () => props.task?.id], () => {
  ownerRequest += 1;
  Object.assign(ownerDirectory, { data: null, loading: false, error: false });
});

async function loadOwners() {
  const pid = props.task?.id;
  if (!props.open || !pid || ownerDirectory.loading || ownerDirectory.data) return;
  const sequence = ++ownerRequest;
  ownerDirectory.loading = true;
  ownerDirectory.error = false;
  try {
    const data = await api.taskOwners(pid);
    if (sequence === ownerRequest) ownerDirectory.data = data;
  } catch {
    if (sequence === ownerRequest) ownerDirectory.error = true;
  } finally {
    if (sequence === ownerRequest) ownerDirectory.loading = false;
  }
}

watch(
  () => props.schedule,
  (schedule) => {
    resetScheduleForm(form, defaultForm(), schedule?.form || {});
    form.schedule_family = familyForType(form.schedule_type);
    baseline.value = JSON.parse(JSON.stringify(form));
    if (layout.value) layout.value.scrollTop = 0;
  },
  { immediate: true },
);

const previewPending = ref(false);
function requestPreview() {
  if (props.open && props.schedule && !props.loading && !props.saving && !problem.value) {
    emit('preview', JSON.parse(ruleKey.value));
  }
}

// Invalidate the previous response as soon as a rule changes, before the debounce.
watch(
  [ruleKey, () => props.schedule, () => props.task?.id, () => props.open, () => props.loading || props.saving],
  ([key, schedule, pid, open, busy], [previousKey, previousSchedule, previousPid, , wasBusy], onCleanup) => {
    if (!open || busy || !schedule || schedule !== previousSchedule || pid !== previousPid) return;
    // A failed reload/save can interrupt the timer without replacing the draft.
    if (key === previousKey && !(wasBusy && !props.preview.length && !props.previewError)) return;
    emit('preview', null);
    if (problem.value) return;
    previewPending.value = true;
    const timer = window.setTimeout(() => {
      previewPending.value = false;
      requestPreview();
    }, 350);
    onCleanup(() => {
      window.clearTimeout(timer);
      previewPending.value = false;
    });
  },
  // Let the schedule watcher reset every field before comparing with the previous session.
  { flush: 'post' },
);

onUnmounted(() => { ownerRequest += 1; });

function submit() {
  now.value = Date.now();
  if (firstIssue.value) return focusIssue();
  if (!canSave.value) return;
  emit('save', JSON.parse(JSON.stringify(scheduleDraft(form, baseline.value))));
}
</script>

<style scoped>
.schedule-title { min-width: 0; flex: 1; }
.schedule-title h3 { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.schedule-links { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
.schedule-links button, .schedule-feedback button {
  font: inherit; font-weight: 600; border: 0; background: transparent; border-radius: 6px;
  color: var(--muted-strong); padding: 8px 12px;
}
.schedule-links button:hover, .schedule-feedback button { color: var(--brand-strong); background: var(--brand-soft); }
.schedule-error {
  display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap;
  max-height: 35%; overflow: auto; overflow-wrap: anywhere; margin: 6px 12px 0;
}
.schedule-error span { display: block; }
.schedule-error > div { flex: 1 1 320px; min-width: 0; }
.schedule-feedback { display: flex; align-items: center; gap: 12px; margin-right: auto; font-size: 13px; color: var(--muted); }
.schedule-feedback button:hover { text-decoration: underline; }
.schedule-feedback .fix-rule { flex: none; color: var(--danger); background: var(--danger-soft); }
.schedule-layout :deep(input[aria-invalid="true"]) { border-color: var(--danger); }
.schedule-layout :deep(input[aria-invalid="true"]:focus) { outline: 2px solid var(--danger); outline-offset: 1px; }
.schedule-change-review {
  border: 1px solid var(--line); border-radius: var(--radius); padding: 14px 16px;
  background: var(--panel-soft); overflow-wrap: anywhere;
}
.schedule-change-review dl { display: grid; gap: 10px; margin: 12px 0 0; }
.schedule-change-review dl > div { display: grid; grid-template-columns: 160px minmax(0, 1fr); gap: 12px; }
.schedule-change-review dd { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr); gap: 12px; margin: 0; }
.schedule-change-review dt { color: var(--muted-strong); }
.review-arrow, .schedule-change-review dd strong { color: var(--brand-strong); }
@media (max-width: 700px) {
  .schedule-links { gap: 0; }
  .schedule-links button { padding: 8px; font-size: 12px; }
  .feedback-note { display: none; }
  .schedule-footer.has-issue { flex-wrap: wrap; }
  .has-issue .schedule-feedback { flex: 1 1 100%; gap: 8px; }
  .has-issue .feedback-note { display: block; overflow-wrap: anywhere; }
  .schedule-change-review dl > div { grid-template-columns: 1fr; gap: 4px; }
}
@media (max-width: 560px) {
  .schedule-modal .modal-head { flex-wrap: wrap; }
  .schedule-links { order: 1; width: 100%; justify-content: space-between; }
  .schedule-footer { gap: 6px; }
  .schedule-feedback { font-size: 12px; }
  .schedule-footer .btn, .schedule-feedback button { padding-inline: 8px; }
  .schedule-change-review dd { grid-template-columns: auto minmax(0, 1fr); gap: 4px 8px; }
  .schedule-change-review dd .muted { grid-column: 1 / -1; }
}
@media (max-height: 480px) {
  .schedule-links, .modal-subtitle { display: none; }
  .has-issue .schedule-feedback { flex: auto; }
  .has-issue .feedback-note { display: none; }
}
</style>
