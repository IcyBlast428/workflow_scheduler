import { timestamp } from './timebase.js';

// A reused dialog must keep only editable fields belonging to the current task.
export function resetScheduleForm(target, defaults, source = {}) {
  for (const key of Object.keys(target)) delete target[key];
  for (const key of Object.keys(defaults)) {
    const value = Object.hasOwn(source, key) ? source[key] : defaults[key];
    target[key] = Array.isArray(value) ? [...value] : value;
  }
}

export function scheduleRequest(pid, form) {
  // Task identity comes from the dialog owner, never from saved JSON or form fields.
  return { ...form, pid };
}

export const familyOptions = [
  {
    id: 'interval',
    label: '周期间隔',
    description: '按分钟或小时循环',
  },
  {
    id: 'fixed',
    label: '固定时间',
    description: '按日、周、月指定时间',
  },
  {
    id: 'window',
    label: '时间窗口',
    description: '在区间内循环执行',
  },
  {
    id: 'advanced',
    label: '高级规则',
    description: '自定义 Cron 表达式',
  },
];

export const typeOptions = {
  interval: [
    { value: 'every_minute', label: '每分钟执行' },
    { value: 'every_hour', label: '每小时执行' },
    { value: 'interval_minutes', label: '每 N 分钟执行' },
    { value: 'interval_hours', label: '每 N 小时执行' },
  ],
  fixed: [
    { value: 'daily_fixed', label: '每天固定时间执行' },
    { value: 'daily_times', label: '每天多个时间点' },
    { value: 'weekly_fixed', label: '每周固定时间执行' },
    { value: 'monthly_fixed', label: '每月固定日期固定时间执行' },
    { value: 'monthly_last_day', label: '每月最后一天固定时间执行' },
    { value: 'once_at', label: '单次指定时间执行' },
  ],
  window: [{ value: 'window_minutes', label: '区间时间内按分钟执行' }],
  advanced: [{ value: 'custom_cron', label: '自定义 Cron' }],
};

export const weekdayOptions = [
  { value: 'mon', label: '周一' },
  { value: 'tue', label: '周二' },
  { value: 'wed', label: '周三' },
  { value: 'thu', label: '周四' },
  { value: 'fri', label: '周五' },
  { value: 'sat', label: '周六' },
  { value: 'sun', label: '周日' },
  { value: 'mon-fri', label: '工作日' },
];

export function defaultScheduleForm() {
  return {
    enabled: false,
    task_name: '',
    main_file: 'main.py',
    max_instances: 1,
    timeout_seconds: 0,
    version: 0,
    owner: '',
    owner_ids: [],
    owner_email_on_success: false,
    owner_email_on_failure: false,
    description: '',
    memory_mb: 0,
    cpu_seconds: 0,
    file_mb: 100,
    misfire_grace_seconds: 600,
    schedule_family: 'interval',
    schedule_type: 'every_minute',
    interval_minutes: 1,
    interval_hours: 1,
    fixed_time: '09:00',
    daily_times: ['09:00'],
    weekday: 'wed',
    month_day: 1,
    window_start: '09:30',
    window_end: '18:15',
    window_interval_minutes: 1,
    window_day_of_week: '*',
    run_datetime: '',
    cron_minute: '0',
    cron_hour: '9',
    cron_day: '*',
    cron_month: '*',
    cron_day_of_week: '*',
  };
}

export function familyForType(scheduleType) {
  return (
    familyOptions.find((family) =>
      (typeOptions[family.id] || []).some(
        (option) => option.value === scheduleType,
      ),
    )?.id || 'interval'
  );
}

// Only the fields used by the selected trigger affect its preview or change summary.
const ruleFields = {
  every_minute: [],
  every_hour: [],
  interval_minutes: ['interval_minutes'],
  interval_hours: ['interval_hours'],
  daily_fixed: ['fixed_time'],
  daily_times: ['daily_times'],
  weekly_fixed: ['weekday', 'fixed_time'],
  monthly_fixed: ['month_day', 'fixed_time'],
  monthly_last_day: ['fixed_time'],
  once_at: ['run_datetime'],
  window_minutes: ['window_day_of_week', 'window_start', 'window_end', 'window_interval_minutes'],
  custom_cron: ['cron_minute', 'cron_hour', 'cron_day', 'cron_month', 'cron_day_of_week'],
};

const timingFields = new Set(Object.values(ruleFields).flat());

export function scheduleRule(form) {
  const rule = { schedule_type: form.schedule_type };
  for (const key of ruleFields[form.schedule_type] || []) rule[key] = form[key];
  return rule;
}

// Keep edits to other strategies in the editor for switching back, never in the saved draft.
export function scheduleDraft(form, baseline) {
  const draft = { ...form };
  for (const field of timingFields) draft[field] = baseline[field];
  // Match the server's defaults in both the change summary and the saved payload.
  for (const { key, fallback } of runFields) {
    if (draft[key] === '') draft[key] = fallback;
  }
  return Object.assign(draft, scheduleRule(form));
}

function weekday(value) {
  if (value === '*') return '每天';
  if (value === 'mon-fri') return '周一至周五';
  const day = weekdayOptions.find(item => item.value === value);
  return day ? '每' + day.label : value;
}

export function scheduleRuleText(form = {}) {
  const time = form.fixed_time || '未设置';
  switch (form.schedule_type) {
    case 'every_minute': return '每分钟执行';
    case 'every_hour': return '每小时执行';
    case 'interval_minutes': return `每 ${form.interval_minutes || '—'} 分钟执行`;
    case 'interval_hours': return `每 ${form.interval_hours || '—'} 小时执行`;
    case 'daily_fixed': return `每天 ${time}`;
    case 'daily_times': return '每天 ' + [...new Set(form.daily_times || [])].sort().join('、');
    case 'weekly_fixed': return `${weekday(form.weekday)} ${time}`;
    case 'monthly_fixed': return `每月 ${form.month_day || '—'} 日 ${time}`;
    case 'monthly_last_day': return `每月最后一天 ${time}`;
    case 'once_at': return `${String(form.run_datetime || '未设置').replace('T', ' ')} 执行一次`;
    case 'window_minutes':
      return `${weekday(form.window_day_of_week)} ${form.window_start}–${form.window_end}，每 ${form.window_interval_minutes || '—'} 分钟执行`;
    case 'custom_cron':
      return 'Cron ' + ruleFields.custom_cron.map(key => form[key] || '—').join(' ');
    default: return '';
  }
}

export const runFields = [
  { id: 'max-instances', key: 'max_instances', label: '同时执行上限', min: 1, max: 2147483647, fallback: 1 },
  { id: 'timeout-seconds', key: 'timeout_seconds', label: '超时秒数', min: 0, max: 2147483647, fallback: 0 },
];
export const resourceFields = [
  { id: 'task-memory', key: 'memory_mb', label: '内存地址空间上限（MiB）', min: 0 },
  { id: 'task-cpu', key: 'cpu_seconds', label: 'CPU 时间上限（秒）', min: 0 },
  { id: 'task-file', key: 'file_mb', label: '单文件大小上限（MiB）', min: 0 },
  { id: 'task-misfire', key: 'misfire_grace_seconds', label: '调度延迟容忍（秒）', min: 1 },
];

function within(value, max = Number.MAX_SAFE_INTEGER, min = 1) {
  return value != null && String(value).trim() !== '' && Number.isInteger(Number(value)) && value >= min && value <= max;
}

// 保存时运行上限和超时允许留空并使用默认值，资源与延迟字段则必须填写整数。
export function scheduleSettingErrors(form) {
  const errors = {};
  if (Array.from(form.task_name || '').length > 200) errors['task-name'] = '任务名称不能超过 200 个字符。';
  if (Array.from(form.main_file || '').length > 500) errors['main-file'] = '执行入口不能超过 500 个字符。';
  for (const { id, key, label, min, max, fallback } of [...runFields, ...resourceFields]) {
    const value = form[key];
    if (fallback != null && (value == null || value === '')) continue;
    if (!within(value, max, min)) {
      const range = min ? '正整数' : '非负整数';
      errors[id] = max && value > max ? `${label}不能超过 ${max}。` : `${label}须为${range}。`;
    }
  }
  return errors;
}

export function scheduleRuleIssue(form, now = Date.now()) {
  const type = form.schedule_type;
  if (type === 'interval_minutes' && !within(form.interval_minutes)) return { id: 'interval-minutes', message: '间隔分钟须为正整数。' };
  if (type === 'interval_hours' && !within(form.interval_hours)) return { id: 'interval-hours', message: '间隔小时须为正整数。' };
  if (ruleFields[type]?.includes('fixed_time') && !form.fixed_time) return { id: 'fixed-time', message: '请选择执行时间。' };
  if (type === 'monthly_fixed' && !within(form.month_day, 31)) return { id: 'month-day', message: '每月日期须为 1 至 31 的整数。' };
  if (type === 'daily_times') {
    if (!form.daily_times?.length || form.daily_times.length > 48) {
      return { id: form.daily_times?.length ? 'daily-time-48' : 'add-daily-time', message: '每天可设置 1 至 48 个时间点。' };
    }
    const index = form.daily_times.findIndex(value => !value);
    if (index >= 0) return { id: `daily-time-${index}`, message: `请补齐或删除空白时间点（第 ${index + 1} 个）。` };
  }
  if (type === 'once_at') {
    const date = timestamp(form.run_datetime);
    if (!Number.isFinite(date)) return { id: 'run-datetime', message: '请选择单次执行时间。' };
    if (date <= now) return { id: 'run-datetime', message: '单次执行时间已过，请选择未来的北京时间。' };
  }
  if (type === 'window_minutes') {
    if (!form.window_start || !form.window_end) {
      return { id: !form.window_start ? 'window-start' : 'window-end', message: '请选择窗口的开始和结束时间。' };
    }
    if (form.window_start >= form.window_end) return { id: 'window-end', message: '结束时间须晚于开始时间，暂不支持跨天。' };
    if (!within(form.window_interval_minutes, 1440)) return { id: 'window-interval', message: '窗口间隔须为 1 至 1440 分钟的整数。' };
  }
  if (type === 'custom_cron') {
    const field = ruleFields.custom_cron.find(key => !String(form[key] ?? '').trim());
    if (field) return {
      id: field === 'cron_day_of_week' ? 'cron-weekday' : field.replace('_', '-'),
      message: '请填写全部 Cron 字段，不限制的字段填 *。',
    };
  }
  return null;
}

export function scheduleRuleProblem(form, now = Date.now()) {
  return scheduleRuleIssue(form, now)?.message || '';
}
