import assert from 'node:assert/strict';
import {
  defaultScheduleForm, resetScheduleForm, scheduleDraft, scheduleRequest,
  scheduleRule, scheduleRuleProblem, scheduleRuleText, typeOptions,
} from '../src/scheduleForm.js';

const defaults={ version:0, enabled:false, task_name:'', main_file:'main.py', interval_minutes:1 };
const form={};
resetScheduleForm(form,defaults,{pid:'first',updated_by:'previous',version:7,task_name:'first task',interval_minutes:8});
assert.equal(form.version,7);
assert.equal('pid' in form,false);
// Reproduce the old stale-field condition, then open another unconfigured task.
form.pid='first';form.updated_by='previous';form.unrelated='old';
resetScheduleForm(form,defaults,{version:0,main_file:'second.py'});
assert.deepEqual(form,{...defaults,main_file:'second.py'});
form.enabled=true;form.interval_minutes=3;
assert.equal(scheduleRequest('second',{...form,pid:'first'}).pid,'second');
assert.equal(scheduleRequest('second',form).version,0);
resetScheduleForm(form,defaults,{version:9,enabled:true,interval_minutes:5});
assert.equal(scheduleRequest('second',form).version,9,'Existing versions must remain intact for conflict checks');
console.log('Cross-task form reset, request identity and configuration version regression passed.');
const saved = {daily_times: ['05:05', '06:55']};
resetScheduleForm(form, {daily_times: ['09:00']}, saved);
form.daily_times[0] = '07:00';
assert.deepEqual(saved.daily_times, ['05:05', '06:55'], 'Editing a draft must not mutate the loaded schedule');


const original = { ...defaultScheduleForm(), version: 3, owner_ids: ['contact-a'], task_name: '报表' };
const edited = {
  ...original, schedule_type: 'weekly_fixed', weekday: 'mon-fri', fixed_time: '07:30',
  interval_minutes: 15, daily_times: [''], window_end: '02:00',
};
assert.deepEqual(scheduleRule(edited), { schedule_type: 'weekly_fixed', weekday: 'mon-fri', fixed_time: '07:30' });
assert.equal(scheduleRuleText(edited), '周一至周五 07:30');
assert.equal(scheduleRuleProblem(edited), '');
const submitted = scheduleDraft(edited, original);
const blankLimits = { ...edited, max_instances: '', timeout_seconds: '' };
const normalized = scheduleDraft(blankLimits, { ...original, max_instances: 4, timeout_seconds: 120 });
assert.equal(normalized.max_instances, 1);
assert.equal(normalized.timeout_seconds, 0);
assert.equal(blankLimits.max_instances, '', 'Reviewing a change should not overwrite the input draft');
assert.equal(blankLimits.timeout_seconds, '');
assert.deepEqual(submitted, { ...original, schedule_type: 'weekly_fixed', weekday: 'mon-fri', fixed_time: '07:30' });
assert.equal(edited.interval_minutes, 15);
assert.equal(scheduleRuleText({ schedule_type: 'daily_times', daily_times: ['09:30', '06:15', '09:30'] }), '每天 06:15、09:30');
assert.match(scheduleRuleProblem({ ...edited, schedule_type: 'window_minutes' }), /结束时间/);
assert.match(scheduleRuleProblem({ ...edited, schedule_type: 'daily_times' }), /空白时间点/);
assert.match(scheduleRuleProblem({ ...edited, schedule_type: 'interval_minutes', interval_minutes: 1.5 }), /正整数/);
assert.match(scheduleRuleProblem({ ...edited, schedule_type: 'monthly_fixed', month_day: 32 }), /1 至 31/);
const once = { ...original, schedule_type: 'once_at', run_datetime: '2030-02-01T08:00' };
const at = Date.parse('2030-02-01T00:00:00Z');
assert.equal(scheduleRuleProblem(once, at - 1), '');
assert.match(scheduleRuleProblem(once, at), /北京时间/);
for (const option of Object.values(typeOptions).flat()) {
  const rule = scheduleRule({ ...once, schedule_type: option.value });
  assert.ok(scheduleRuleText(rule), option.value);
  assert.equal(scheduleRuleProblem(rule, at - 1), '', option.value);
}
console.log('Schedule summaries, active fields and Beijing-time validation passed.');
