<template>
<div class="schedule-overview" tabindex="-1" role="group" aria-label="任务设置">
  <div class="runtime-card">
    <strong>运行设置</strong>
    <label class="toggle-row">
      <input v-model="form.enabled" type="checkbox" />
      <span>
        <strong>启用自动调度</strong>
        <small>{{ form.enabled ? '配置生效后，将按下方规则自动触发。' : '关闭后不会自动执行，仍可手动触发。' }}</small>
      </span>
    </label>
    <div class="schedule-grid">
      <div class="form-row">
        <label for="task-name">任务名称</label>
        <input
          id="task-name"
          v-bind="validation('task-name')"
          v-model.trim="form.task_name"
          class="input"
          placeholder="展示名称"
        />
        <small v-if="errors['task-name']" id="task-name-error" class="field-error">{{ errors['task-name'] }}</small>
      </div>
      <div class="form-row">
        <span class="field-label">当前执行入口</span><code class="entry-summary">{{ form.main_file || '沿用发布入口' }}</code>
        <details class="entry-override"><summary>高级：覆盖执行入口</summary><p class="hint">通常在代码发布时设置。仅可切换到已发布的文件。此项不会安装依赖或发布代码。</p><label for="main-file">入口文件</label>
        <input
          id="main-file"
          v-bind="validation('main-file')"
          v-model.trim="form.main_file"
          class="input"
          list="main-file-options"
          placeholder="main.py"
        />
        <datalist id="main-file-options">
          <option
            v-for="item in mainFileOptions"
            :key="item"
            :value="item"
          ></option>
        </datalist></details>
        <small v-if="errors['main-file']" id="main-file-error" class="field-error">{{ errors['main-file'] }}</small>
      </div>
      <div class="form-row" v-for="field in runFields" :key="field.id">
        <label :for="field.id">{{ field.label }}</label>
        <input
          :id="field.id"
          v-model.number="form[field.key]"
          class="input"
          type="number"
          :min="field.min"
          :max="field.max"
          v-bind="validation(field.id)"
        />
        <small v-if="errors[field.id]" class="field-error" :id="field.id + '-error'">{{ errors[field.id] }}</small>
        <small v-else-if="form[field.key] === ''" class="hint">留空时将按 {{ field.fallback }} 保存。</small>
      </div>
    </div>
  </div>

  <section class="runtime-card schedule-metadata">
    <strong>负责人和通知</strong>
    <div class="schedule-grid">
      <ScheduleOwnerPicker
        :model-value="form.owner_ids"
        :legacy-owner="legacyOwner"
        :directory="ownerDirectory"
        :owner-labels="ownerLabels"
        :disabled="saving"
        @load="$emit('load-owners')"
        @update:model-value="updateOwners"
      />
      <fieldset class="owner-email form-row" :disabled="saving || !form.owner_ids.length">
        <legend>负责人邮件</legend>
        <label class="checkbox-row">
          <input v-model="form.owner_email_on_success" type="checkbox" />
          执行成功时发送输出
        </label>
        <label class="checkbox-row">
          <input v-model="form.owner_email_on_failure" type="checkbox" />
          执行失败或超时时发送错误信息
        </label>
        <p v-if="!form.owner_ids.length" class="hint">选择负责人后可启用邮件通知。</p>
        <p v-else class="hint">保存后，正式执行的日志摘要会按选项发送给已选负责人。</p>
      </fieldset>
    </div>
    <details class="resource-settings">
      <summary>执行资源与延迟容忍<span>{{ resourceHint }}</span></summary>
      <div class="schedule-grid">
        <div class="form-row" v-for="field in resourceFields" :key="field.id">
          <label :for="field.id">{{ field.label }}</label>
          <input
            :id="field.id"
            v-model.number="form[field.key]"
            class="input"
            type="number"
            :min="field.min"
            required
            v-bind="validation(field.id)"
          />
          <small v-if="errors[field.id]" class="field-error" :id="field.id + '-error'">{{ errors[field.id] }}</small>
        </div>
      </div>
      <p class="hint">
        资源上限填 0 表示不限。服务中断后，可在确认业务数据后手动补跑。
      </p>
    </details>
  </section>
</div>
</template>
<script setup>
import { computed } from 'vue';
import { runFields, resourceFields } from '../scheduleForm.js';
import ScheduleOwnerPicker from './ScheduleOwnerPicker.vue';

// All sections edit the same draft; saving, dirty checks and resets belong to ScheduleDialog.
const props = defineProps({
  form: { type: Object, required: true },
  errors: { type: Object, default: () => ({}) },
  mainFileOptions: { type: Array, default: () => [] },
  ownerDirectory: { type: Object, required: true },
  ownerLabels: { type: Map, required: true },
  legacyOwner: { type: String, default: '' },
  saving: Boolean,
});
defineEmits(['load-owners']);

function validation(id) {
  return props.errors[id] ? { 'aria-invalid': 'true', 'aria-describedby': id + '-error' } : {};
}

const resourceHint = computed(() => {
  const invalid = resourceFields.filter(field => props.errors[field.id]);
  if (invalid.length) return `${invalid.length} 项需要修正`;
  const { memory_mb, cpu_seconds, file_mb, misfire_grace_seconds } = props.form;
  const limits = [
    memory_mb && `内存 ${memory_mb} MiB`,
    cpu_seconds && `CPU ${cpu_seconds} 秒`,
    file_mb && `单文件 ${file_mb} MiB`,
  ].filter(Boolean);
  return [...(limits.length ? limits : ['不限制资源']), `容忍 ${misfire_grace_seconds} 秒`].join(' · ');
});

function updateOwners(ids) {
  props.form.owner_ids = ids;
  if (ids.length === 0) {
    props.form.owner_email_on_success = false;
    props.form.owner_email_on_failure = false;
  }
}
</script>
<style scoped>
.field-error { color: var(--danger); font-size: 12px; line-height: 1.5; overflow-wrap: anywhere; }
.schedule-overview { align-items: stretch; }
@media (min-width: 981px) {
  .schedule-metadata > .schedule-grid { grid-template-columns: minmax(0, 0.85fr) minmax(0, 1.15fr); }
}
.runtime-card > strong { font-size: 14px; color: var(--ink-strong); }
.resource-settings { border-top: 1px solid var(--line); padding-top: 10px; }
.resource-settings summary { color: var(--brand-strong); cursor: pointer; font-weight: 600; line-height: 1.6; }
.resource-settings summary span { display: inline-block; margin-left: 8px; max-width: calc(100% - 8px); overflow-wrap: anywhere; color: var(--muted); font-size: 12px; font-weight: 400; }
.resource-settings .schedule-grid { margin-top: 12px; }
.resource-settings .hint { margin: 8px 0 0; font-size: 12px; }
.schedule-overview .form-row { min-width: 0; }

.entry-summary { display: block; padding: 10px 12px; min-height: 40px; background: var(--panel); border-radius: 6px; overflow-wrap: anywhere; }
.entry-override{margin-top:8px}.entry-override summary{cursor:pointer;color:var(--muted);font-size:13px}.entry-override .hint{line-height:1.6}.field-label{min-height:20px;line-height:20px;font-weight:600}
.owner-email {
  min-width: 0;
  gap: 4px;
  margin: 0;
  padding: 4px 12px 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
}
.owner-email legend { padding: 0 4px; color: var(--muted-strong); font-size: 13px; font-weight: 700; }
.owner-email .hint { margin: 4px 0 0; font-size: 12px; }
.owner-email:disabled .checkbox-row { color: var(--muted); cursor: default; }
</style>
