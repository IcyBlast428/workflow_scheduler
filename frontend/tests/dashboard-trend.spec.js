import { expect, test } from '@playwright/test';

function fixture() {
  return Array.from({ length: 24 }, (_, index) => ({
    hour: new Date(Date.UTC(2026, 10, 17, index + 2)).toISOString().slice(0, 19).replace('T', ' '),
    success: index === 21 ? 13 : index === 22 ? 0 : 2,
    failed: index === 21 ? 3 : 0,
    other: index === 20 ? 1 : 0,
  }));
}

async function openTrend(page, trend) {
  const success = data => ({ json: { code: 20000, data } });
  await page.route('**/api/taskinfo/dashboard*', route => route.fulfill(success({
    summary: { total: 3, running: 2, paused: 1, stopped: 0, invalid: 0, pending: 0, failed_jobs: 1 },
    cpu_timeline: {},
    insights: { trend },
  })));
  await page.route('**/api/taskinfo/taskLogs*', route => route.fulfill(success({ data: [], total: 0 })));
  await page.goto('/#dashboard');
  await page.getByLabel('用户名', { exact: true }).fill('admin');
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  const trendPanel = page.getByRole('region', { name: '执行趋势', exact: true });
  await expect(trendPanel).toBeVisible();
  return trendPanel;
}

async function expectHourLogs(page, activate) {
  const logs = page.waitForRequest(request => new URL(request.url()).pathname === '/api/taskinfo/taskLogs');
  await activate();
  const expected = ['2026-11-17 23:00:00', '2026-11-17 23:59:59.999999'];
  const query = new URL((await logs).url()).searchParams;
  expect(query.getAll('datetimeval[]')).toEqual(expected);
  expect(query.get('scope')).toBe('all');
  const [view, params] = new URL(page.url()).hash.split('?');
  expect(view).toBe('#matrix');
  expect(Object.fromEntries(new URLSearchParams(params))).toMatchObject({
    tab: 'logs', scope: 'all', from: expected[0], to: expected[1],
  });
}

test('hourly trend shows totals, keyboard inspection and exact end-time filters at midnight', async ({ page }) => {
  const panel = await openTrend(page, fixture());
  await expect(panel).toContainText('按结束时间统计');
  await expect(panel).toContainText('本小时未结束');
  await expect(panel.locator('dt')).toHaveText(['成功', '失败', '其他']);
  await expect(panel.locator('dd')).toHaveText(['57', '3', '1']);
  const bars = panel.getByRole('group', { name: /按小时查看执行记录/ }).getByRole('button');
  const detail = panel.getByRole('group', { name: '选中时段' });
  await expect(bars).toHaveCount(24);
  await bars.nth(20).hover();
  await expect(detail).toContainText('其他 1');
  await bars.nth(20).press('Home');
  await expect(bars.first()).toBeFocused();
  await bars.first().press('End');
  await expect(bars.last()).toBeFocused();
  await expect(detail).toContainText('11/18 01:00 至今');
  await bars.last().press('ArrowLeft');
  await expect(bars.nth(22)).toBeFocused();
  await expect(bars.nth(22)).toBeDisabled();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/#dashboard$/);
  await page.keyboard.press('ArrowLeft');
  await expect(bars.nth(21)).toBeFocused();
  await expect(detail).toContainText('失败 3');
  await expectHourLogs(page, () => page.keyboard.press('Enter'));
});

test.describe('touch trend review', () => {
  test.use({ hasTouch: true, viewport: { width: 360, height: 780 } });
  test('touch controls retain the inspected hour across refresh without horizontal scrolling', async ({ page }) => {
    const trend = fixture();
    const panel = await openTrend(page, trend);
    await expect(page.getByText('暂时无法读取异常任务')).toBeVisible();
    await expect(panel.locator('.fold-chart')).toHaveAttribute('aria-expanded', 'true');
    const previous = panel.getByRole('button', { name: '上一个小时' });
    await previous.tap();
    await expect(panel.getByRole('button', { name: '暂无记录', exact: true })).toBeDisabled();
    await previous.tap();
    const detail = panel.getByRole('group', { name: '选中时段' });
    await expect(detail).toContainText('11/17 23:00');
    trend[21].failed = 4;
    await page.getByRole('button', { name: '刷新总览' }).tap();
    await expect(detail).toContainText('失败 4');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await expectHourLogs(page, () => panel.getByRole('button', { name: '查看记录', exact: true }).tap());
  });
});

test('a quiet day uses a compact empty state without a blank plot', async ({ page }) => {
  const hours = fixture().map(({ hour }) => ({ hour, success: 0, failed: 0, other: 0 }));
  const panel = await openTrend(page, hours);
  await expect(panel).toContainText('暂无已结束的执行记录');
  await expect(panel.getByRole('group', {name: '趋势范围'}).getByRole('button')).toHaveCount(3);
  await expect(panel.getByRole('button', {name:'查看记录'})).toHaveCount(0);
  await expect(panel.locator('.trend-chart')).toHaveCount(0);
});

test('daily trends keep gaps, expose the success rate and open a full business day', async ({ page }) => {
  const panel = await openTrend(page, fixture());
  const requested = [];
  await page.route('**/api/taskinfo/dashboard?trend_days=*', route => {
    const days = Number(new URL(route.request().url()).searchParams.get('trend_days'));
    requested.push(days);
    const trend = Array.from({length:days}, (_, i) => ({
      hour: new Date(Date.UTC(2026, 11, 33 - days + i)).toISOString().slice(0, 10) + ' 00:00:00',
      success: i === 2 ? 0 : 3, failed: i === 2 ? 0 : 1, other: 2,
    }));
    return route.fulfill({json:{code:20000, data: { days, trend }}});
  });
  const bars = panel.locator('.trend-hour');
  await panel.getByText('7 天', {exact:true}).click();
  await expect(bars).toHaveCount(7);
  await expect(panel.locator('.rate-key')).toContainText('75.0%');
  await expect(panel.locator('.rate-line i')).toHaveCount(6);
  await expect(panel.locator('.rate-line path')).toHaveAttribute('d', /M.*M/);
  await bars.nth(2).hover();
  await expect(panel.locator('.trend-detail')).toContainText('成功率 —');
  await panel.locator('.rate-key').click();
  await expect(panel.locator('.rate-line')).toHaveCount(0);
  await page.setViewportSize({width:360, height:780});
  await panel.getByText('30 天', {exact:true}).click();
  await expect(bars).toHaveCount(30);
  expect(requested).toEqual([7, 30]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  const request = page.waitForRequest('**/api/taskinfo/taskLogs?**');
  await bars.nth(28).click();
  expect(new URL((await request).url()).searchParams.getAll('datetimeval[]')).toEqual([
    '2026-12-31 00:00:00', '2026-12-31 23:59:59.999999',
  ]);
});

test('a failed daily read leaves hourly history available', async ({page}) => {
  const panel = await openTrend(page, fixture());
  await page.route('**/api/taskinfo/dashboard?trend_days=*', route => route.abort());
  await panel.getByText('30 天', {exact:true}).click();
  await expect(panel.getByRole('alert')).toContainText('暂不可用');
  await panel.getByText('24 小时', {exact:true}).click();
  await expect(panel.locator('.trend-hour')).toHaveCount(24);
});
