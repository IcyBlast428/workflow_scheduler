<template>
<section class="schedule-editor" aria-label="调度策略" tabindex="-1">
  <div class="rule-heading"><strong>调度规则</strong></div>
  <div class="schedule-family-list" role="group" aria-label="调度方式">
    <button
      v-for="family in familyOptions"
      :key="family.id"
      class="schedule-family"
      :class="{ active: form.schedule_family === family.id }"
      type="button"
      :aria-pressed="form.schedule_family === family.id"
      @click="selectFamily(family.id)"
    >
      <span aria-hidden="true"><svg viewBox="0 0 24 24"><path :d="familyIcons[family.id]" /></svg></span>
      <strong>{{ family.label }}</strong>
      <small>{{ family.description }}</small>
    </button>
  </div>

  <div class="rule-fields">

    <div class="form-row">
      <label for="schedule-type">策略类型</label>
      <select
        id="schedule-type"
        :value="form.schedule_type"
        @change="selectType($event.target.value)"
        class="select"
      >
        <option
          v-for="option in activeTypeOptions"
          :key="option.value"
          :value="option.value"
        >
          {{ option.label }}
        </option>
      </select>
    </div>

    <div
      v-if="['interval_minutes', 'interval_hours'].includes(form.schedule_type)"
      class="schedule-grid"
    >
      <div
        v-if="form.schedule_type === 'interval_minutes'"
        class="form-row"
      >
        <label for="interval-minutes">间隔分钟</label>
        <input
          id="interval-minutes"
          v-bind="validation('interval-minutes')"
          v-model.number="form.interval_minutes"
          class="input"
          type="number"
          min="1"
        />
      </div>
      <div
        v-if="form.schedule_type === 'interval_hours'"
        class="form-row"
      >
        <label for="interval-hours">间隔小时</label>
        <input
          id="interval-hours"
          v-bind="validation('interval-hours')"
          v-model.number="form.interval_hours"
          class="input"
          type="number"
          min="1"
        />
      </div>
      <div class="interval-presets" role="group" aria-label="常用间隔">
        <button
          v-for="value in form.schedule_type === 'interval_minutes' ? [5, 15, 30] : [2, 6, 12]"
          :key="value"
          class="btn"
          type="button"
          :aria-pressed="form[form.schedule_type] === value"
          @click="form[form.schedule_type] = value"
        >{{ value }} {{ form.schedule_type === 'interval_minutes' ? '分钟' : '小时' }}</button>
      </div>
    </div>

    <div
      v-if="
        form.schedule_family === 'fixed' &&
        form.schedule_type !== 'daily_times'
      "
      class="schedule-grid"
    >
      <div v-if="usesFixedTime" class="form-row">
        <label for="fixed-time">执行时间</label>
        <input
          id="fixed-time"
          v-bind="validation('fixed-time')"
          v-model="form.fixed_time"
          class="input"
          type="time"
        />
      </div>
      <div
        v-if="form.schedule_type === 'weekly_fixed'"
        class="form-row"
      >
        <label for="weekday">星期</label>
        <select id="weekday" v-model="form.weekday" class="select">
          <option
            v-for="option in weekdayOptions"
            :key="option.value"
            :value="option.value"
          >
            {{ option.label }}
          </option>
        </select>
      </div>
      <div
        v-if="form.schedule_type === 'monthly_fixed'"
        class="form-row"
      >
        <label for="month-day">每月日期</label>
        <input
          id="month-day"
          v-bind="validation('month-day')"
          v-model.number="form.month_day"
          class="input"
          type="number"
          min="1"
          max="31"
        />
      </div>
      <div
        v-if="form.schedule_type === 'once_at'"
        class="form-row wide"
      >
        <label for="run-datetime">执行时间</label>
        <input
          id="run-datetime"
          v-bind="validation('run-datetime')"
          v-model="form.run_datetime"
          class="input"
          type="datetime-local"
          step="1"
        />
      </div>
    </div>

    <div
      v-if="form.schedule_type === 'daily_times'"
      class="daily-times-editor"
    >
      <p class="hint">
        最多 48 个时间点，重复时间只执行一次。
      </p>
      <div class="daily-times-grid" ref="timeGrid">
        <div
          v-for="(_, index) in form.daily_times"
          :key="index"
          class="daily-time-row"
        >
          <div class="form-row">
            <label :for="`daily-time-${index}`"
              >时间点 {{ index + 1 }}</label
            >
            <input
              :id="`daily-time-${index}`"
              v-bind="validation(`daily-time-${index}`)"
              v-model="form.daily_times[index]"
              class="input"
              type="time"
              step="60"
              required
            />
          </div>
          <button
            class="btn"
            type="button"
            :aria-label="`删除时间点 ${index + 1}`"
            :disabled="form.daily_times.length === 1"
            @click="removeTime(index)"
          >
            删除
          </button>
        </div>
      </div>
      <button
        class="btn"
        type="button"
        :disabled="form.daily_times.length >= 48"
        id="add-daily-time"
        @click="addTime"
      >
        添加时间点
      </button>
    </div>

    <div v-if="form.schedule_family === 'window'" class="schedule-grid">
      <div class="form-row">
        <label for="window-start">开始时间</label>
        <input
          id="window-start"
          v-bind="validation('window-start')"
          v-model="form.window_start"
          class="input"
          type="time"
          step="60"
        />
      </div>
      <div class="form-row">
        <label for="window-end">结束时间</label>
        <input
          id="window-end"
          v-bind="validation('window-end')"
          v-model="form.window_end"
          class="input"
          type="time"
          step="60"
        />
      </div>
      <div class="form-row">
        <label for="window-interval">间隔分钟</label>
        <input
          id="window-interval"
          v-bind="validation('window-interval')"
          v-model.number="form.window_interval_minutes"
          class="input"
          type="number"
          min="1"
          max="1440"
        />
      </div>
      <div class="form-row">
        <label for="window-weekday">执行日</label>
        <select
          id="window-weekday"
          v-model="form.window_day_of_week"
          class="select"
        >
          <option value="*">每天</option>
          <option
            v-for="option in weekdayOptions"
            :key="option.value"
            :value="option.value"
          >
            {{ option.label }}
          </option>
        </select>
      </div>
    </div>

    <div
      v-if="form.schedule_family === 'advanced'"
      class="schedule-grid cron-grid"
    >
      <div class="form-row">
        <label for="cron-minute">分钟</label>
        <input
          id="cron-minute"
          v-bind="validation('cron-minute')"
          v-model.trim="form.cron_minute"
          class="input"
          placeholder="0, */5"
        />
      </div>
      <div class="form-row">
        <label for="cron-hour">小时</label>
        <input
          id="cron-hour"
          v-bind="validation('cron-hour')"
          v-model.trim="form.cron_hour"
          class="input"
          placeholder="9, 9-18"
        />
      </div>
      <div class="form-row">
        <label for="cron-day">日期</label>
        <input
          id="cron-day"
          v-bind="validation('cron-day')"
          v-model.trim="form.cron_day"
          class="input"
          placeholder="*, 1, last"
        />
      </div>
      <div class="form-row">
        <label for="cron-month">月份</label>
        <input
          id="cron-month"
          v-bind="validation('cron-month')"
          v-model.trim="form.cron_month"
          class="input"
          placeholder="*"
        />
      </div>
      <div class="form-row">
        <label for="cron-weekday">星期</label>
        <input
          id="cron-weekday"
          v-bind="validation('cron-weekday')"
          v-model.trim="form.cron_day_of_week"
          class="input"
          placeholder="*, wed, mon-fri"
        />
      </div>
    </div>
    <p v-if="form.schedule_type === 'custom_cron'" class="hint wide">
      依次填写分钟、小时、日期、月份和星期。用 * 表示不限，星期可填 mon-fri。
    </p>
    <p v-if="form.schedule_type === 'monthly_fixed' && form.month_day > 28" class="hint wide">
      不含该日期的月份将跳过。需要每月执行时，可选每月最后一天。
    </p>
  </div>
  <slot />
</section>
</template>
<script setup>
import { computed, nextTick, ref, toRef } from 'vue';
import { familyOptions, typeOptions, weekdayOptions } from '../scheduleForm.js';
import { businessDateTime } from '../timebase.js';

const props = defineProps({ form: { type: Object, required: true }, issue: Object });
const form = toRef(props, 'form');
function validation(id) {
  return props.issue?.id === id ? { 'aria-invalid': 'true', 'aria-describedby': 'schedule-rule-error' } : {};
}
const timeGrid = ref(null);
async function addTime() {
  const index = form.value.daily_times.push('') - 1;
  await nextTick();
  timeGrid.value?.querySelector(`#daily-time-${index}`)?.focus();
}
async function removeTime(index) {
  const times = form.value.daily_times;
  times.splice(index, 1);
  await nextTick();
  timeGrid.value?.querySelector(`#daily-time-${Math.min(index, times.length - 1)}`)?.focus();
}
const activeTypeOptions = computed(() => typeOptions[form.value.schedule_family] || typeOptions.interval);
const usesFixedTime = computed(() => ['daily_fixed', 'weekly_fixed', 'monthly_fixed', 'monthly_last_day'].includes(form.value.schedule_type));
const familyIcons = {
  interval: 'M21 12a9 9 0 1 1-3-6.7L21 8m0-5v5h-5M12 7v5l3 2',
  fixed: 'M4 5h16v16H4zM4 10h16M8 3v4m8-4v4m-8 7h2m4 0h2m-8 3h2',
  window: 'M4 5v14M20 5v14M4 12h16m-5-4 4 4-4 4',
  advanced: 'm7 7-5 5 5 5M17 7l5 5-5 5M14 4l-4 16',
};
const lastTypes = new Map();
function selectFamily(familyId) {
  if (familyId === form.value.schedule_family) return;
  lastTypes.set(form.value.schedule_family, form.value.schedule_type);
  form.value.schedule_family = familyId;
  selectType(lastTypes.get(familyId) || activeTypeOptions.value[0].value);
}
function selectType(type) {
  form.value.schedule_type = type;
  if (type === 'once_at' && !form.value.run_datetime) {
    form.value.run_datetime = businessDateTime(new Date(Date.now() + 5 * 60 * 1000));
  }
}
</script>

<style scoped>
.schedule-editor { scroll-margin-top: 10px; min-width: 0; gap: 12px; }
.rule-heading { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 12px; }
.rule-heading > strong { color: var(--ink-strong); font-size: 15px; }
.schedule-family { border-color: var(--line); background: var(--panel-soft); }
.schedule-family:hover { border-color: var(--line-strong); }
.schedule-family.active { border-color: var(--brand); background: var(--accent-soft); box-shadow: none; }
.schedule-family.active strong { color: var(--brand-strong); }
.schedule-family span { align-self: center; color: var(--muted-strong); background: transparent; }
.schedule-family.active span { color: var(--brand-strong); background: var(--brand-soft); }
.schedule-family svg { width: 19px; height: 19px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.schedule-family small { font-size: 12px; line-height: 1.5; }
.rule-fields { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2fr); align-items: start; gap: 12px; }
.rule-fields > *, .rule-fields .form-row { min-width: 0; }
.rule-fields .schedule-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.rule-fields .cron-grid { grid-template-columns: repeat(5, minmax(0, 1fr)); }
.rule-fields .hint { margin: 0; font-size: 12px; }
.rule-fields > .wide, .rule-fields > .daily-times-editor { grid-column: 1 / -1; }
.interval-presets { display: flex; align-self: end; flex-wrap: wrap; gap: 6px; }
.interval-presets .btn { padding-inline: 10px; }
.interval-presets [aria-pressed='true'] { border-color: var(--brand); background: var(--accent-soft); color: var(--brand-strong); }
@media (max-width: 840px) {
  .rule-fields { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 560px) {
  .schedule-family-list { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .schedule-family { padding: 8px; grid-template-columns: 20px minmax(0, 1fr); gap: 6px; align-items: center; }
  .schedule-family small { display: none; }
  .schedule-family span { width: 20px; height: 20px; grid-row: auto; }
  .rule-fields .cron-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 425px) {
  .rule-fields .schedule-grid:not(.cron-grid) { grid-template-columns: minmax(0, 1fr); }
}
</style>
