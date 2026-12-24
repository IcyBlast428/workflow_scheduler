import { test, expect } from '@playwright/test';

const endpoint = '**/api/taskinfo/schedule**';
const pid = 'acceptance__slow';

function preview(time) {
  const date = '2030-01-01';
  return [{ date, time, datetime: date + ' ' + time }];
}

function savedSchedule(route) {
  return route.fulfill({ json: { code: 20000, data: {
    pid, version: 7, configured: true, source: 'database',
    form: { version: 7, enabled: true, task_name: '已保存', schedule_type: 'daily_fixed', fixed_time: '09:00' },
    preview: preview('09:00:00'),
  } } });
}

async function openSchedule(page) {
  await page.goto('/#tasks');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  const row = page.locator('.task-table tbody tr').filter({ hasText: pid });
  await row.getByRole('button', { name: '更多', exact: true }).click();
  await page.locator('.action-menu').getByRole('button', { name: '配置', exact: true }).click();
  const dialog = page.locator('.schedule-modal');
  await expect(dialog.getByLabel('任务名称', { exact: true })).toHaveValue('已保存');
  return dialog;
}

test('a pending save locks edits and a failed conflict reload keeps the draft', async ({ page }) => {
  let reads = 0, releaseSave;
  const writes = [];
  await page.route(endpoint, async route => {
    const request = route.request();
    if (request.method() === 'GET') {
      if (++reads === 1) return savedSchedule(route);
      return route.fulfill({ status: 503, json: { code: 100, message: '读取暂时不可用' } });
    }
    if (request.method() === 'POST') return route.fulfill({ json: { code: 20000, data: { preview: [] } } });
    writes.push(request.postDataJSON());
    await new Promise(resolve => { releaseSave = resolve; });
    // Schedule.put also returns version conflicts as HTTP 200 with a business error.
    return route.fulfill({ json: { code: 100, message: '配置已被其他操作修改，请重新打开配置后保存。' } });
  });
  const dialog = await openSchedule(page);
  const form = dialog.locator('.schedule-form');
  const name = dialog.getByLabel('任务名称', { exact: true });
  await name.fill('保留我的草稿');
  await dialog.getByRole('button', { name: '保存配置', exact: true }).click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toMatchObject({ pid, version: 7, task_name: '保留我的草稿' });
  await expect(form).toHaveAttribute('inert', '');
  await page.keyboard.press('Escape');
  await expect(dialog).toBeVisible();
  releaseSave();
  await expect(dialog).toContainText('配置保存失败');
  await expect(dialog).toContainText('配置已被其他操作修改');
  await expect(form).not.toHaveAttribute('inert', '');
  await expect(name).toHaveValue('保留我的草稿');
  const reload = dialog.getByRole('button', { name: '重新加载配置', exact: true });
  await reload.click();
  await page.getByRole('button', { name: '继续编辑', exact: true }).click();
  await expect(reload).toBeFocused();
  await expect(name).toHaveValue('保留我的草稿');
  expect(reads).toBe(1);
  await reload.click();
  await page.getByRole('button', { name: '放弃修改并重新加载', exact: true }).click();
  await expect(dialog).toContainText('配置加载失败');
  await expect(dialog).toContainText('读取暂时不可用');
  await expect(form).not.toHaveAttribute('inert', '');
  await expect(name).toHaveValue('保留我的草稿');
  await name.fill('继续修改草稿');
  await expect(dialog.getByLabel('保存前变更摘要')).toContainText('继续修改草稿');
  expect(reads).toBe(2);
  expect(writes).toHaveLength(1);
});

test('time edits invalidate late previews immediately and closing cancels the debounce', async ({ page }) => {
  await page.clock.install();
  const times = [];
  let releasePreview;
  await page.route(endpoint, async route => {
    if (route.request().method() === 'GET') return savedSchedule(route);
    const time = route.request().postDataJSON().fixed_time;
    times.push(time);
    if (time === '10:00') await new Promise(resolve => { releasePreview = resolve; });
    return route.fulfill({ json: { code: 20000, data: { preview: preview(time + ':00') } } });
  });
  const dialog = await openSchedule(page);
  await page.clock.pauseAt(new Date(Date.now() + 1000));
  const result = dialog.locator('.preview-time');
  const time = dialog.locator('#fixed-time');
  await dialog.getByLabel('任务名称', { exact: true }).fill('仅修改名称');
  await page.clock.runFor(350);
  await expect(result).toContainText('09:00:00');
  expect(times).toEqual([]);

  await time.fill('10:00');
  await expect(result).toHaveCount(0);
  await page.clock.runFor(350);
  await expect.poll(() => times).toEqual(['10:00']);
  await time.fill('11:00');
  const pending = page.waitForResponse(endpoint);
  releasePreview();
  await (await pending).finished();
  await page.clock.runFor(349);
  await expect(result).toHaveCount(0);
  expect(times).toEqual(['10:00']);
  await page.clock.runFor(1);
  await expect(result).toContainText('11:00:00');

  await dialog.locator('#schedule-type').selectOption('once_at');
  await expect(dialog.getByRole('button', { name: '保存配置' })).toBeEnabled();
  await dialog.locator('#run-datetime').fill('2000-01-01T08:00');
  await expect(dialog.getByRole('button', { name: '保存配置' })).toBeDisabled();
  await expect(dialog.locator('.preview-problem')).toContainText('单次执行时间已过');
  await dialog.locator('#schedule-type').selectOption('daily_fixed');
  await time.fill('12:00');
  await dialog.getByRole('button', { name: '取消', exact: true }).click();
  await page.getByRole('button', { name: '放弃修改', exact: true }).click();
  // Advance the frozen clock for Vue's leave transition and the pending debounce.
  await page.clock.runFor(350);
  await expect(dialog).toBeHidden();
  expect(times).toEqual(['10:00', '11:00']);
});

test('rule validation, preset switching, mobile navigation and disabled previews stay in sync', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 935 });
  await page.addInitScript(() => localStorage.setItem('workflow_scheduler_theme', 'light'));
  const previews = [];
  await page.route(endpoint, route => {
    if (route.request().method() === 'GET') return savedSchedule(route);
    expect(route.request().method()).toBe('POST');
    const data = route.request().postDataJSON();
    previews.push(data);
    const items = Array.from({ length: 8 }, (_, i) => preview('09:' + String(10 + 5 * i) + ':00')[0]);
    return route.fulfill({ json: { code: 20000, data: { preview: items } } });
  });
  const dialog = await openSchedule(page);
  const save = dialog.getByRole('button', { name: '保存配置' });
  const panel = dialog.getByRole('region', { name: '未来执行时间' });
  const type = dialog.locator('#schedule-type');
  await dialog.getByLabel('启用自动调度').uncheck();
  await dialog.locator('.resource-settings summary').click();
  await expect(dialog.locator('#task-memory')).toBeVisible();
  await dialog.locator('.resource-settings summary').click();
  await type.selectOption('once_at');
  await dialog.locator('#run-datetime').clear();
  await expect(panel).toContainText('请选择单次执行时间');
  await expect(save).toBeDisabled();
  await dialog.getByRole('button', { name: /时间窗口/ }).click();
  await dialog.locator('#window-end').fill('07:30');
  await expect(panel).toContainText('结束时间须晚于开始时间');
  await expect(save).toBeDisabled();
  await dialog.getByRole('button', { name: /周期间隔/ }).click();
  await type.selectOption('interval_minutes');
  await dialog.getByRole('button', { name: '5 分钟', exact: true }).click();
  await dialog.getByRole('button', { name: /时间窗口/ }).click();
  await expect(save).toBeDisabled();
  await dialog.getByRole('button', { name: /周期间隔/ }).click();
  await expect(type).toHaveValue('interval_minutes');
  await expect(dialog.locator('#interval-minutes')).toHaveValue('5');
  await expect(save).toBeEnabled();
  await expect(panel.locator('.preview-time')).toHaveCount(5);
  await expect(panel).toContainText('仅预览');
  expect(previews.at(-1)).toEqual({ pid, schedule_type: 'interval_minutes', interval_minutes: 5 });
  await page.screenshot({ path: 'test-results/schedule-editor.png' });
  await panel.getByRole('button', { name: '查看全部 8 次' }).click();
  await expect(panel.locator('.preview-time')).toHaveCount(8);
  await page.setViewportSize({ width: 320, height: 568 });
  await expect(dialog.getByRole('button', {name:/^(任务设置|调度规则|执行预览)$/})).toHaveCount(0);
  await panel.locator('.preview-time').first().scrollIntoViewIfNeeded();
  await expect(panel.locator('.preview-time').first()).toBeInViewport();
  await dialog.locator('.rule-heading').scrollIntoViewIfNeeded();
  await expect(dialog.locator('.rule-heading')).toBeInViewport();
  await expect(save).toBeInViewport();
  const layout = dialog.locator('.schedule-layout');
  expect(await layout.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: 'test-results/schedule-mobile.png' });
  await dialog.locator('#task-name').scrollIntoViewIfNeeded();
  await expect(dialog.locator('#task-name')).toBeInViewport();
});
