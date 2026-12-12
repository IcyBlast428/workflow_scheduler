import { expect, test } from '@playwright/test';

const alerts = '/#admin?section=runtime&panel=alerts';
const longId = 'Daily_100_' + 'SOUTH_REGION_'.repeat(12);
const params = page => new URLSearchParams(new URL(page.url()).hash.split('?')[1]);

async function notifications(page) {
  const rows = Array.from({ length: 100 }, (_, index) => ({
    id: 'notification-' + (index + 1), pid: index === 99 ? longId : 'daily_' + (index + 1),
    status: ['unknown', 'sending', 'pending', 'failed'][index % 4],
    created_at: '2026-12-09 23:30:00', channel: index % 2 ? 'email' : 'sms',
    message: index === 99 ? '业务数据核对'.repeat(20) : '日报执行通知', resolution: {},
  }));
  const state = { rows, writes: [], reads: [], legacy: false, failRead: false, failWrite: false };
  await page.route('**/api/**', async route => {
    const request = route.request(), { pathname, searchParams } = new URL(request.url());
    const reply = data => route.fulfill({ json: { code: 20000, data } });
    const fail = () => route.fulfill({ status: 503, json: { code: 50300, message: '服务不可用' } });
    if (pathname === '/api/user/info') return reply({ name: 'admin', roles: ['admin'], csrf_token: 'ui-test-token' });
    if (pathname === '/api/user/ready') return reply({ ready: true });
    if (pathname === '/api/user/health') return reply({ status: 'ok' });
    if (pathname === '/api/taskinfo/taskLogs') return reply({ data: [], total: 0 });
    if (pathname === '/api/admin/runtime') {
      return reply({ alerts: { unknown: rows.filter(row => row.status === 'unknown').length } });
    }
    if (pathname !== '/api/admin/operational/notifications') return reply({});
    if (request.method() === 'POST') {
      const { id, outcome, note } = request.postDataJSON();
      state.writes.push({ id, outcome, note });
      await state.writeGate;
      if (state.failWrite) return fail();
      const row = rows.find(item => item.id === id);
      row.resolution = { transport_status: row.status, actor: 'admin', at: '2026-12-10 08:00:00', outcome, note };
      row.status = 'resolved_not_sent';
      return reply(row.resolution);
    }
    const filter = Object.fromEntries(searchParams);
    state.reads.push(filter);
    if (state.failRead) return fail();
    if (state.legacy) return reply(rows);
    const { pid, query, status } = filter;
    const found = rows.filter(row => (!pid || row.pid === pid)
      && (!query || row.pid.toLowerCase().includes(query.toLowerCase()))
      && (!status || (status === 'resolved' ? row.status.startsWith('resolved_') : row.status === status)));
    const current = Math.min(Number(filter.page), Math.max(1, Math.ceil(found.length / 10)));
    return reply({ items: found.slice((current - 1) * 10, current * 10), total: found.length, page: current, page_size: 10 });
  });
  return state;
}

test('通知支持按状态、任务关联与编号筛选，百条长名在手机上可查看', async ({ page }) => {
  const state = await notifications(page);
  await page.goto(alerts + '&taskid=daily_1');
  const panel = page.locator('.notification-review'), rows = panel.locator('.notification-row');
  await expect(panel.locator('summary')).toBeFocused();
  await expect(rows).toHaveCount(1);
  expect(state.reads.at(-1)).toEqual({ pid: 'daily_1', page: '1' });
  await panel.getByRole('button', { name: '解除关联筛选' }).click();
  await panel.getByLabel('通知分页页码').selectOption('10');
  await expect(rows.last()).toContainText(longId);
  expect(params(page).get('page')).toBe('10');
  await page.screenshot({ path: 'test-results/notification-review.png' });
  await panel.getByRole('searchbox').fill('daily_100');
  await panel.getByRole('searchbox').press('Enter');
  await expect(rows).toHaveCount(1);
  expect(state.reads.at(-1)).toEqual({ page: '1', query: 'daily_100' });
  await page.setViewportSize({ width: 390, height: 844 });
  await rows.locator('.review-row').click();
  await expect(rows.locator('.review-detail')).toContainText(longId);
  await rows.locator('.review-detail').scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: 'test-results/notification-mobile.png' });
  await rows.getByRole('button', { name: '执行记录' }).click();
  await expect(page).toHaveURL(/#matrix\?/);
  expect(Object.fromEntries(params(page))).toMatchObject({
    tab: 'logs', taskid: longId, scope: 'all', start: '2026-12-09', end: '2026-12-09',
  });
  await page.goBack();
  await expect(panel.getByRole('searchbox')).toHaveValue('daily_100');
  await page.getByRole('group', { name: '按状态查看通知' }).getByRole('button', { name: /待发告警/ }).click();
  await expect(panel.getByLabel('通知状态')).toHaveValue('pending');
  await expect(rows.first()).toContainText('待发送');
  await rows.first().locator('.review-row').click();
  await expect(panel.locator('.resolution-form')).toHaveCount(0);
});

test('未核实不默认已送达，刷新、翻页和取消离开保留草稿，保存成功后不重复提交', async ({ page }) => {
  const state = await notifications(page);
  await page.goto(alerts + '&status=unknown');
  const panel = page.locator('.notification-review'), form = panel.locator('.resolution-form');
  await panel.locator('.review-row').first().click();
  const submit = form.locator('button[type=submit]');
  await expect(form.locator('select')).toHaveValue('');
  await form.locator('textarea').fill('  已查网关  ');
  await expect(submit).toBeDisabled();
  await form.locator('select').selectOption('confirmed_not_sent');
  await panel.getByRole('button', { name: '下一页' }).click();
  await panel.getByRole('button', { name: '上一页' }).click();
  await panel.getByRole('button', { name: '平台事件' }).click();
  await page.getByRole('button', { name: '继续编辑' }).click();
  await panel.getByRole('button', { name: '刷新通知' }).click();
  await expect(submit).toBeEnabled();
  await expect(form.locator('textarea')).toHaveValue('  已查网关  ');
  let release;
  state.writeGate = new Promise(resolve => { release = resolve; });
  await submit.click();
  await expect(submit).toBeDisabled();
  await form.evaluate(node => node.requestSubmit());
  state.failRead = true;
  release();
  await expect(panel.getByRole('alert')).toContainText('读取通知失败');
  await expect(panel.locator('.feedback')).toContainText('核对结果已保存');
  await expect(panel.locator('.resolution')).toContainText('已查网关');
  await expect(form).toHaveCount(0);
  expect(state.writes).toEqual([{ id: 'notification-1', outcome: 'confirmed_not_sent', note: '已查网关' }]);
  await expect(page.getByRole('group', { name: '按状态查看通知' }).getByRole('button', { name: /待核对/ })).toContainText('24');
  state.failRead = false;
  await panel.getByLabel('通知状态').selectOption('resolved');
  await expect(panel.locator('.review-row')).toContainText('人工确认未送达');
  expect(params(page).get('status')).toBe('resolved');
});

test('旧接口标明筛选范围，提交结果未知时刷新前禁止再提交', async ({ page }) => {
  const state = await notifications(page);
  state.legacy = state.failWrite = true;
  await page.goto(alerts + '&status=failed&query=DAILY_100');
  const panel = page.locator('.notification-review'), form = panel.locator('.resolution-form');
  await expect(panel).toContainText('旧版接口最多返回 100 条通知');
  await panel.locator('.review-row').click();
  await form.locator('select').selectOption('dismissed');
  await form.locator('textarea').fill('已人工处理');
  const submit = form.locator('button[type=submit]');
  await submit.click();
  await expect(panel.getByRole('alert')).toContainText('保存结果未确认');
  await expect(submit).toBeDisabled();
  await panel.getByRole('button', { name: '刷新通知' }).click();
  await expect(submit).toBeEnabled();
  await expect(form.locator('textarea')).toHaveValue('已人工处理');
  expect(state.writes).toHaveLength(1);
});
