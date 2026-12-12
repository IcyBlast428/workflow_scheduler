import { expect, test } from '@playwright/test';

const summary = { total: 10, running: 3, paused: 2, stopped: 4, invalid: 1, pending: 2, failed_jobs: 3 };
const reply = value => ({ json: { code: 20000, data: { summary: value, cpu_timeline: {} } } });

async function login(page) {
  await page.goto('/#dashboard');
  await page.getByLabel('用户名', { exact: true }).fill('admin');
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await expect(page.locator('.dashboard-summary')).toHaveAttribute('aria-busy', 'false');
}

test('schedule distribution counts each task once and links to enabled schedules', async ({ page }) => {
  await page.route('**/api/taskinfo/dashboard*', route => route.fulfill(reply(summary)));
  await login(page);
  const chart = page.getByRole('region', { name: '调度状态分布' });
  await expect(chart.locator('dt')).toHaveText(['调度已启用', '已暂停', '未启用或已停止', '配置异常']);
  await expect(chart.locator('dd span')).toHaveText(['30%', '20%', '40%', '10%']);
  await expect(chart.locator('.ring strong')).toHaveText('10');
  await expect(page.locator('.metric-card strong')).toHaveText(['10', '2', '3', '1']);
  const enabled = page.waitForRequest(request => {
    const url = new URL(request.url());
    return url.pathname === '/api/taskinfo/state' && url.searchParams.get('status') === 'enabled';
  });
  await chart.getByRole('button', { name: '查看已启用任务' }).click();
  await enabled;
  await expect(page.getByLabel('任务状态', { exact: true })).toHaveValue('enabled');
  await page.reload();
  await expect(page.getByLabel('任务状态', { exact: true })).toHaveValue('enabled');
});

test('refresh retains the last snapshot, tolerates partial counts, and keeps mobile focus', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 760 });
  let release;
  const delayed = new Promise(resolve => { release = resolve; });
  let reads = 0;
  await page.route('**/api/taskinfo/dashboard*', async route => {
    reads += 1;
    if (reads === 2) {
      await delayed;
      return route.fulfill(reply({ ...summary, paused: undefined }));
    }
    return route.fulfill(reply({ ...summary, running: 0, stopped: 7 }));
  });
  await login(page);
  const refresh = page.getByRole('button', { name: '刷新总览' });
  const all = page.getByRole('button', { name: '查看全部任务', exact: true });
  await expect(all).toBeVisible();
  await refresh.click();
  try {
    await expect(refresh).toBeDisabled();
    await expect(all).toBeVisible();
  } finally {
    release();
  }
  await expect(refresh).toBeEnabled();
  await expect(page.getByRole('region', { name: '调度状态分布' })).toHaveCount(0);
  await expect(page.getByRole('region', { name: '资源使用' })).toBeVisible();
  const menu = page.getByRole('button', { name: '菜单', exact: true });
  await menu.click();
  await page.getByRole('button', { name: '任务列表', exact: true }).press('Escape');
  await expect(menu).toBeFocused();
  await expect(menu).toHaveAttribute('aria-expanded', 'false');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});
