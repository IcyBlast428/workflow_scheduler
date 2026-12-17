import { expect, test } from '@playwright/test';
import { displayDateTime } from '../src/timebase.js';

test('resource plots break at missing samples and preserve a selected surge when collapsed', async ({ page }) => {
  const first = Date.now() - 100000;
  const samples = Array.from({ length: 10 }, (_, i) => ({
    time: displayDateTime(new Date(first + (i < 4 ? i : i + 8) * 5000).toISOString()),
    cpu: i % 2 ? 77 : 19,
    memory: i === 6 ? null : 32 + i,
    gap_before: i === 4,
  }));
  const surges = [9, 7, 5, 1].map(i => ({
    ...samples[i], metric: 'cpu', from: samples[i - 1].time, before: 19, after: 77,
  }));
  const success = data => ({ code: 20000, data });
  await page.route('**/api/taskinfo/dashboard*', route => route.fulfill({ json: success({
    summary: { total: 1, pending: 0, failed_jobs: 0, invalid: 0 },
    cpu_timeline: { current: 77, current_memory: 41, samples, surges, sample_interval_seconds: 5 },
  }) }));
  let lookups = 0;
  await page.route('**/api/taskinfo/resource-peak?**', route => {
    lookups++;
    return route.fulfill({ json: success({ items: [], truncated: false }) });
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/#dashboard');
  await page.getByLabel('用户名', { exact: true }).fill('admin');
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();

  const panel = page.getByRole('region', { name: '资源使用', exact: true });
  const choices = panel.getByRole('button', { name: /CPU.*个百分点/ });
  await expect(choices).toHaveCount(3);
  const plots = await panel.getByRole('slider').evaluateAll(nodes => nodes.map(node => ({
    left: node.getBoundingClientRect().left,
    width: node.getBoundingClientRect().width,
    lines: node.querySelector('.plot-line').getAttribute('d').split('M').length - 1,
    areas: node.querySelector('.plot-area').getAttribute('d').split('Z').length - 1,
  })));
  expect(plots).toHaveLength(2);
  expect(plots[0]).toMatchObject({ lines: 2, areas: 2 });
  expect(plots[1]).toEqual({ ...plots[0], lines: 3, areas: 3 });
  await expect(panel.locator('.peak-flag')).toHaveCount(2);
  await expect.poll(() => lookups).toBe(1);
  await panel.getByRole('slider').first().hover({position:{x:20,y:50}});
  await expect(panel.locator('.plot-value')).toHaveCount(2);
  const times = await panel.locator('.plot-value').allTextContents();
  expect(times[0].slice(0,8)).toBe(times[1].slice(0,8));
  await panel.getByRole('heading', {name:'资源使用'}).hover();
  await expect(panel.locator('.plot-value')).toHaveCount(0);
  expect(lookups).toBe(1);
  const rowPositions = await choices.evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().top));
  expect(new Set(rowPositions).size).toBe(1);

  await page.setViewportSize({ width: 390, height: 844 });
  await panel.getByRole('button', { name: '展开全部 4 条' }).click();
  await expect(choices).toHaveCount(4);
  const older = panel.getByRole('button', { name: new RegExp(surges[3].time.slice(11)) });
  await older.click();
  await panel.getByRole('button', { name: '收起', exact: true }).click();
  await expect(choices).toHaveCount(3);
  await expect(older).toHaveAttribute('aria-pressed', 'true');
  expect(await panel.locator('.surge-choices').evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});
