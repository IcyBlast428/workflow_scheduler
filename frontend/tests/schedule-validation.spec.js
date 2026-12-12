import {test, expect} from '@playwright/test';

const pid = 'acceptance__slow';

async function openEditor(page, settings = {}) {
  const previews = [], writes = [];
  const form = {
    version:7, task_name:'校验用例', main_file:'main.py', enabled:true, schedule_type:'daily_fixed',
    fixed_time:'09:00', max_instances:2, timeout_seconds:60, memory_mb:256, misfire_grace_seconds:30,
    ...settings,
  };
  await page.route('**/api/taskinfo/schedule**', route => {
    const request = route.request();
    const ok = data => route.fulfill({json:{code:20000, data}});
    if (request.method() === 'GET') {
      return ok({pid, version:7, source:'database', configured:true, form, main_file_options:['main.py']});
    }
    if (request.method() === 'POST') {
      const rule = request.postDataJSON();
      previews.push(rule);
      return ok({preview:[{date:'2030-01-01', time:'10:30:00', datetime:'2030-01-01 10:30:00'}]});
    }
    if (request.method() === 'PUT') {
      writes.push(request.postDataJSON());
      return ok({pid, enabled:true, application:{status:'applied'}});
    }
    return route.abort();
  });
  await page.goto('/#tasks');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button', {name:'登录', exact:true}).click();
  const row = page.locator('.task-table tbody tr').filter({hasText:pid});
  await row.getByRole('button', {name:'更多', exact:true}).click();
  await page.locator('.action-menu').getByRole('button', {name:'配置', exact:true}).click();
  const dialog = page.locator('.schedule-modal');
  await expect(dialog.locator('#task-name')).toHaveValue('校验用例');
  return {dialog, previews, writes, save:dialog.getByRole('button', {name:'保存配置', exact:true})};
}

test('settings feedback opens collapsed limits, preserves the draft and keeps timing previews independent', async ({page}) => {
  const {dialog, save, previews, writes} = await openEditor(page);
  await page.setViewportSize({width:320, height:568});
  const summary = dialog.locator('.resource-settings summary');
  const memory = dialog.locator('#task-memory');
  const grace = dialog.locator('#task-misfire');
  const fix = dialog.getByRole('button', {name:'检查任务设置', exact:true});
  await summary.click();
  await memory.clear();
  await grace.fill('0');
  await expect(memory).toHaveAttribute('aria-invalid', 'true');
  await expect(memory).toHaveAccessibleDescription(/非负整数/);
  await expect(grace).toHaveAccessibleDescription(/正整数/);
  await summary.click();
  await expect(summary).toContainText('2 项需要修正');
  await expect(memory).toBeHidden();
  await dialog.locator('#fixed-time').fill('10:30');
  await expect(dialog.locator('.preview-time')).toContainText('10:30:00');
  expect(previews).toEqual([{pid, schedule_type:'daily_fixed', fixed_time:'10:30'}]);
  await expect(save).toBeDisabled();
  await expect(save).toBeInViewport();
  await expect(dialog.locator('.feedback-note')).toBeVisible();
  await fix.press('Enter');
  await expect(memory).toBeFocused();
  await expect(memory).toBeInViewport();
  await memory.fill('0');
  await expect(memory).not.toHaveAttribute('aria-invalid', 'true');
  await fix.click();
  await expect(grace).toBeFocused();
  expect(await dialog.locator('.schedule-layout').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({path:'test-results/schedule-validation-mobile.png'});
  await dialog.getByRole('button', {name:'取消', exact:true}).click();
  await page.locator('.confirm-modal').getByRole('button', {name:'继续编辑', exact:true}).click();
  await expect(grace).toHaveValue('0');
  await expect(save).toBeDisabled();
  expect(writes).toHaveLength(0);
  await grace.fill('120');
  await expect(save).toBeEnabled();
  await save.click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toMatchObject({pid, version:7, memory_mb:0, misfire_grace_seconds:120, fixed_time:'10:30'});
});

test('settings validate stored lengths and integer limits but allow defaults and nested entries', async ({page}) => {
  const {dialog, save, previews, writes} = await openEditor(page);
  const name = dialog.locator('#task-name');
  const entry = dialog.locator('#main-file');
  const fix = dialog.getByRole('button', {name:'检查任务设置', exact:true});
  await name.fill('报'.repeat(201));
  await expect(name).toHaveAccessibleDescription(/200/);
  await name.fill('报'.repeat(200));
  await dialog.locator('.entry-override summary').click();
  await entry.fill('a'.repeat(498) + '.py');
  await dialog.locator('.entry-override summary').click();
  await fix.click();
  await expect(entry).toBeFocused();
  await expect(entry).toHaveAccessibleDescription(/500/);
  await entry.fill('jobs/nested.py');
  await dialog.locator('#timeout-seconds').fill('2147483648');
  await expect(save).toBeDisabled();
  await expect(dialog.locator('#timeout-seconds')).toHaveAccessibleDescription(/2147483647/);
  await dialog.locator('#timeout-seconds').clear();
  await dialog.locator('#max-instances').fill('1.5');
  await expect(save).toBeDisabled();
  await dialog.locator('#max-instances').clear();
  await expect(dialog).toContainText('留空时将按 1 保存');
  await expect(dialog).toContainText('留空时将按 0 保存');
  await expect(save).toBeEnabled();
  expect(previews).toEqual([]);
  expect(writes).toEqual([]);
  await save.click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toMatchObject({max_instances:1, timeout_seconds:0, main_file:'jobs/nested.py'});
});

test('clearing an already default limit avoids a redundant version and discard prompt', async ({page}) => {
  const {dialog, save, writes} = await openEditor(page, {max_instances:1, timeout_seconds:0});
  await dialog.locator('#max-instances').clear();
  await dialog.locator('#timeout-seconds').clear();
  await expect(dialog).toContainText('尚未修改配置');
  await expect(dialog.getByLabel('保存前变更摘要')).toHaveCount(0);
  await expect(save).toBeDisabled();
  await dialog.getByRole('button', {name:'取消', exact:true}).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  expect(writes).toHaveLength(0);
});

test('only the active rule blocks saving and the error action focuses its precise field', async ({page}) => {
  const {dialog, save, writes} = await openEditor(page);
  const fix = dialog.getByRole('button', {name:'检查调度规则', exact:true});
  const type = dialog.locator('#schedule-type');
  await type.selectOption('daily_times');
  await dialog.getByRole('button', {name:'添加时间点', exact:true}).click();
  const second = dialog.locator('#daily-time-1');
  await expect(second).toBeFocused();
  await expect(second).toHaveAccessibleDescription(/空白时间点/);
  await fix.click();
  await expect(second).toBeFocused();
  await dialog.getByRole('button', {name:'删除时间点 2'}).click();
  await expect(dialog.locator('#daily-time-0')).toBeFocused();
  await dialog.getByRole('button', {name:/时间窗口/}).click();
  await dialog.locator('#window-end').fill('07:00');
  await fix.click();
  await expect(dialog.locator('#window-end')).toBeFocused();
  await expect(dialog.locator('#window-end')).toHaveAccessibleDescription(/晚于开始时间/);
  await dialog.getByRole('button', {name:/高级规则/}).click();
  await dialog.locator('#cron-weekday').clear();
  await expect(save).toBeDisabled();
  await fix.click();
  await expect(dialog.locator('#cron-weekday')).toBeFocused();
  await dialog.locator('#cron-weekday').fill('mon-fri');
  await expect(save).toBeEnabled();
  await dialog.getByRole('button', {name:/时间窗口/}).click();
  await expect(dialog.locator('#window-end')).toHaveValue('07:00');
  await expect(save).toBeDisabled();
  await dialog.getByRole('button', {name:/高级规则/}).click();
  await save.click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toMatchObject({pid, version:7, schedule_type:'custom_cron', cron_day_of_week:'mon-fri', window_end:'18:15'});
});
