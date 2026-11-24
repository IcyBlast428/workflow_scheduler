<template>
<div class="schedule-overview">
  <div class="runtime-card">
    <label class="toggle-row">
      <input v-model="form.enabled" type="checkbox" />
      <span>
        <strong>启用自动调度</strong>
        <small
          >关闭后任务保持停止状态，但仍可在列表中手动触发。</small
        >
      </span>
    </label>
    <div class="schedule-grid">
      <div class="form-row">
        <label for="task-name">任务名称</label>
        <input
          id="task-name"
          v-model.trim="form.task_name"
          class="input"
          placeholder="展示名称"
        />
      </div>
      <div class="form-row">
        <span class="field-label">当前执行入口</span><code class="entry-summary">{{ form.main_file || '沿用发布入口' }}</code>
        <details class="entry-override"><summary>高级：覆盖执行入口</summary><p class="hint">通常在代码发布时设置。仅在已发布文件中切换入口；此项不会安装依赖或发布新代码。</p><label for="main-file">入口文件</label>
        <input
          id="main-file"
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
      </div>
      <div class="form-row">
        <label for="max-instances">同时执行上限</label>
        <input
          id="max-instances"
          v-model.number="form.max_instances"
          class="input"
          type="number"
          min="1"
        />
      </div>
      <div class="form-row">
        <label for="timeout-seconds">超时秒数</label>
        <input
          id="timeout-seconds"
          v-model.number="form.timeout_seconds"
          class="input"
          type="number"
          min="0"
        />
      </div>
    </div>
  </div>

  <section class="runtime-card schedule-metadata">
    <strong>负责人、说明与执行资源</strong>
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
      <div class="form-row">
        <label for="task-description">任务说明</label
        ><textarea
          id="task-description"
          v-model="form.description"
          class="input"
          maxlength="10000"
          rows="1"
        ></textarea>
      </div>
      <fieldset class="owner-email form-row wide" :disabled="saving || !form.owner_ids.length">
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
      <div class="form-row">
        <label for="task-memory">内存地址空间上限（MiB）</label
        ><input
          id="task-memory"
          v-model.number="form.memory_mb"
          class="input"
          type="number"
          min="0"
        />
      </div>
      <div class="form-row">
        <label for="task-cpu">CPU 时间上限（秒）</label
        ><input
          id="task-cpu"
          v-model.number="form.cpu_seconds"
          class="input"
          type="number"
          min="0"
        />
      </div>
      <div class="form-row">
        <label for="task-file">单文件大小上限（MiB）</label
        ><input
          id="task-file"
          v-model.number="form.file_mb"
          class="input"
          type="number"
          min="0"
        />
      </div>
      <div class="form-row">
        <label for="task-misfire">调度延迟容忍（秒）</label
        ><input
          id="task-misfire"
          v-model.number="form.misfire_grace_seconds"
          class="input"
          type="number"
          min="1"
        />
      </div>
    </div>
    <p class="hint">
      资源上限填 0 表示不限，由 Linux
      执行。服务中断后的任务可确认业务数据后手动补跑。
    </p>
  </section>
</div>
</template>
<script setup>
import ScheduleOwnerPicker from './ScheduleOwnerPicker.vue';

// All sections edit the same draft; saving, dirty checks and resets belong to ScheduleDialog.
const props = defineProps({
  form: { type: Object, required: true },
  mainFileOptions: { type: Array, default: () => [] },
  ownerDirectory: { type: Object, required: true },
  ownerLabels: { type: Map, required: true },
  legacyOwner: { type: String, default: '' },
  saving: Boolean,
});
defineEmits(['load-owners']);

function updateOwners(ids) {
  props.form.owner_ids = ids;
  if (ids.length === 0) {
    props.form.owner_email_on_success = false;
    props.form.owner_email_on_failure = false;
  }
}
</script>
<style scoped>
.entry-summary{display:block;padding:10px 12px;min-height:40px;background:var(--panel-soft);border-radius:6px;overflow-wrap:anywhere}.entry-override{margin-top:8px}.entry-override summary{cursor:pointer;color:var(--muted);font-size:13px}.entry-override .hint{line-height:1.6}.field-label{min-height:20px;line-height:20px;font-weight:600}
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
