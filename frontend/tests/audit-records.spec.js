import { expect, test } from '@playwright/test';

const records = Array.from({ length: 100 }, (_, i) => ({
  actor: i === 99 ? 'RegionalOperator'.repeat(5) : 'user_' + (i + 1),
  action: i === 99 ? 'package_publish' : '/api/taskinfo/schedule',
  target: i === 99 ? 'FinanceReconciliation'.repeat(8) : '日报处理任务_' + (i + 1),
  outcome: i % 2 ? 'failed' : 'success', created_at: '2026-12-10 13:15:00+08:00',
  details: 'INTERNAL_DETAILS_ONLY',
}));

async function open(page, state) {
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const reply = data => route.fulfill({ json: { code: 20000, data } });
    if (pathname === '/api/user/info') return reply({ name: 'admin', roles: ['admin'], csrf_token: 'ui-test-token' });
    if (pathname === '/api/user/ready') return reply({ ready: true });
    if (pathname === '/api/user/health') return reply({ status: 'ok' });
    if (pathname === '/api/admin/audit') {
      if (state.error) return route.fulfill({ status: 503, json: { code: 50300, message: '审计查询暂不可用' } });
      return reply(state.rows);
    }
    return reply({});
  });
  await page.goto('/#admin?section=audit');
  return page.getByRole('region', { name: '最近 100 条操作记录' });
}

test('最近百条审计记录可翻页，按操作者、对象、中英文操作及结果查找，屏幕不溢出', async ({ page }) => {
  const panel = await open(page, { rows: records });
  const rows = panel.locator('tbody tr');
  await expect(rows).toHaveCount(10);
  await panel.getByLabel('审计记录分页页码').selectOption('10');
  await expect(rows.last()).toContainText('发布任务版本');
  await expect(panel).not.toContainText('INTERNAL_DETAILS_ONLY');
  for (const width of [1366, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await rows.last().scrollIntoViewIfNeeded();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect(await panel.locator('table').evaluate(table => table.scrollWidth <= table.clientWidth + 1)).toBe(true);
    if (width === 390) {
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({ path: 'test-results/audit-390.png' });
    }
  }
  const query = panel.getByRole('searchbox');
  for (const term of ['regionaloperator', 'FinanceRec', 'PACKAGE_PUBLISH', '发布任务版本']) {
    await query.fill(term);
    await expect(rows).toHaveCount(1);
    await expect(rows.first()).toContainText(records[99].actor);
  }
  await panel.getByLabel('操作结果').selectOption('success');
  await expect(panel).toContainText('没有符合筛选条件');
  await query.clear();
  await expect(panel).toContainText('匹配 50 条');
  await panel.getByRole('button', { name: '清空筛选' }).click();
  await expect(rows.first()).toContainText('user_1');
  await query.fill('INTERNAL_DETAILS_ONLY');
  await expect(rows).toHaveCount(0);
});

test('读取失败与真实空集分开显示，刷新后保留旧结果并在总数缩减时修正页码', async ({ page }) => {
  const state = { rows: records, error: true };
  const panel = await open(page, state);
  const refresh = page.locator('.settings-heading').getByRole('button', { name: '刷新', exact: true });
  await expect(page.getByText('审计查询暂不可用')).toBeVisible();
  await expect(panel).not.toContainText('暂无操作记录');
  state.error = false;
  await refresh.click();
  const pager = panel.getByLabel('审计记录分页页码');
  await pager.selectOption('10');
  state.error = true;
  await refresh.click();
  await expect(panel).toContainText('上次读取的记录');
  await expect(panel).toContainText(records[99].target);
  state.error = false;
  state.rows = records.slice(0, 12);
  await refresh.click();
  await expect(pager).toHaveValue('2');
  await expect(panel.locator('tbody tr')).toHaveCount(2);
  state.rows = [];
  await refresh.click();
  await expect(panel).toContainText('暂无操作记录');
});
