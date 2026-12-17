import { test, expect } from '@playwright/test';

function task(index, statuses) {
  const pid = 'sync-' + index;
  const records = statuses.map((status, i) => ({
    pid, key: pid + '/' + i, status, time: '2026-12-01 11:' + String(59 - i).padStart(2, '0') + ':00',
  }));
  return { pid, name: '数据同步任务 ' + index, group: '组 ' + Math.floor(index / 10), records };
}

async function openRecent(page, tasks) {
  await page.route('**/api/taskinfo/matrix-recent?*', route => route.fulfill({
    json: { code: 20000, data: { tasks, limit: 10, cursor: '1' } },
  }));
  await page.goto('/#matrix?tab=recent');
  await page.getByLabel('用户名', { exact: true }).fill('admin');
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  const chart = page.locator('.recent-executions');
  await expect(chart.locator('.recent-scroll')).toBeVisible();
  return chart;
}

test('failure ranking finds offscreen results and keyboard navigation crosses virtual groups', async ({ page }) => {
  await page.setViewportSize({width: 1400, height: 960});
  const tasks = Array.from({length: 140}, (_, i) => task(i, ['success', 'success', 'success']));
  tasks[1] = task(1, ['failed', 'cancelled', 'skipped']);
  tasks[138] = task(138, []);
  tasks[139] = task(139, ['success', 'timed_out', 'failed']);
  const chart = await openRecent(page, tasks);
  const last = chart.locator('[data-task="sync-139"]');
  await page.getByRole('button', {name:'亮色主题', exact:true}).click();
  await expect(last).toHaveCount(0);
  await expect(chart.locator('.recent-total')).toContainText('140 个任务 · 417 次执行');
  await expect(chart.locator('.recent-legend')).toContainText('失败 / 超时 3');
  await expect(chart.locator('.failure-row').first()).toContainText('数据同步任务 139');
  await chart.locator('.failure-row').first().click();
  const target = last.locator('[data-slot="2"]');
  await expect(target).toBeFocused();
  await expect(target).toBeInViewport();
  await expect(page.locator('.execution-modal')).toHaveCount(0);
  const tip = page.locator('.matrix-tooltip');
  await expect(tip).toContainText('超时或资源终止');
  await expect(tip).toContainText('2026-12-01 11:58:00');
  await page.screenshot({path:'test-results/recent-failure-focus.png', fullPage:true});
  await page.keyboard.press('Escape');
  await expect(tip).toHaveCount(0);
  await page.keyboard.press('ArrowUp');
  await expect(last.locator('[data-slot="3"]')).toBeFocused();
  await page.keyboard.press('Home');
  await expect(chart.locator('[data-task="sync-0"] [data-slot="3"]')).toBeFocused();
  await page.keyboard.press('End');
  await expect(last.locator('[data-slot="3"]')).toBeFocused();
  await page.keyboard.press('ArrowLeft');
  await expect(chart.locator('[data-task="sync-138"] .recent-task-name')).toBeFocused();
  await chart.getByLabel('仅看有失败或超时的任务').check();
  await expect(chart.locator('.recent-task')).toHaveCount(2);
  await expect(chart.getByRole('region', {name: '最近一次执行'})).toBeVisible();
  await expect(chart.locator('.latest-row').last()).toContainText('成功');
  await expect(chart.locator('.latest-row').first()).toContainText('脚本失败');
  await expect(chart.locator('.recent-total')).toContainText('2 个任务 · 6 次执行');
  await expect(chart.locator('.recent-legend')).toContainText('其他 2');
  const search = chart.getByRole('searchbox');
  await search.fill('SYNC-139');
  await expect(chart.locator('.recent-task')).toHaveCount(1);
  await chart.getByLabel('最近执行分类').selectOption('组 0');
  await expect(chart.locator('.empty-state')).toContainText('没有符合筛选条件的任务');
  await chart.getByRole('button', {name:'清空筛选'}).click();
  await expect(chart.locator('.recent-total')).toContainText('140 个任务');
  await expect(chart.locator('[data-task="sync-0"]')).toBeInViewport();
});

test('a second buffered response builds on the first without moving the focused cell', async ({ page }) => {
  await page.clock.install();
  const chart = await openRecent(page, [task(0, ['success']), task(1, ['success'])]);
  const cell = chart.locator('[data-task="sync-0"] [data-slot="1"]');
  await cell.focus();
  const cursors = [];
  await page.route('**/api/taskinfo/matrix-recent?*', route => {
    cursors.push(new URL(route.request().url()).searchParams.get('cursor'));
    return route.fulfill({ json: { code: 20000, data: {
      cursor: String(cursors.length + 1), incremental: true, limit: 10, removed: [],
      tasks: [task(cursors.length - 1, ['failed'])],
    } } });
  });
  async function refresh() {
    const done = page.waitForResponse('**/api/taskinfo/matrix-recent?*');
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('wfs:matrix-refresh', {detail:{silent:true}})));
    await done;
  }
  await refresh();
  const update = chart.getByRole('button', {name: '有新的执行结果 · 更新图表'});
  await expect(update).toBeVisible();
  await refresh();
  expect(cursors).toEqual(['1', '2']);
  await expect(cell).toBeFocused();
  await expect(cell).toHaveClass(/success/);
  await update.click();
  await expect(chart.locator('.recent-cell.failed')).toHaveCount(2);
  expect(cursors).toEqual(['1', '2']);
});

test('small screens keep the rank column visible and previews within the viewport', async ({page}) => {
  await page.setViewportSize({width: 390, height: 844});
  const tasks = Array.from({length: 16}, (_, i) => task(i, ['success', 'failed', 'success']));
  tasks[15].name = '外部数据同步与校验任务'.repeat(8);
  const chart = await openRecent(page, tasks);
  const scroll = chart.locator('.recent-scroll');
  await chart.getByRole('button', { name: '下一页失败任务' }).click();
  await expect(chart.locator('.failure-row').first()).toContainText('数据同步任务 5');
  await scroll.evaluate(el => { el.scrollLeft = el.scrollWidth; });
  await expect(chart.locator('.recent-ranks')).toBeInViewport();
  const latest = chart.locator('[data-task="sync-15"] [data-slot="1"]');
  await latest.hover();
  const tip = page.locator('.matrix-tooltip');
  await expect(tip).toContainText('最近第 1 次');
  const bounds = await tip.boundingBox();
  expect(bounds.x).toBeGreaterThanOrEqual(0);
  expect(bounds.x + bounds.width).toBeLessThan(390);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({path:'test-results/recent-preview-mobile.png', fullPage:true});
  await chart.getByRole('searchbox').fill('校验');
  await expect(tip).toHaveCount(0);
  await expect(chart.locator('.recent-task')).toHaveCount(1);
  await expect(chart.locator('.failure-row')).toHaveCount(1);
});

test('all 1000 tasks contribute to counts and failure navigation while offscreen columns stay unmounted', async ({page}) => {
  await page.setViewportSize({width:1280, height:900});
  const tasks = Array.from({length:1000}, (_, i) => task(i, Array(10).fill('success')));
  tasks[999].records[9].status = 'failed';
  const chart = await openRecent(page, tasks);
  await expect(chart.locator('.recent-total')).toContainText(/1000 个任务 · 10,?000 次执行/);
  await expect(chart.locator('.recent-legend')).toContainText('失败 / 超时 1');
  expect(await chart.locator('.recent-cell').count()).toBeLessThan(400);
  await chart.locator('.failure-row').click();
  const failed = chart.locator('[data-task="sync-999"] [data-slot="10"]');
  await expect(failed).toBeFocused();
  await expect(failed).toBeInViewport();
  const box = await failed.boundingBox();
  const header = await chart.locator('.recent-group h3').last().boundingBox();
  expect(box.y).toBeGreaterThanOrEqual(header.y + header.height);
  expect(await chart.locator('.recent-cell').count()).toBeLessThan(400);
});

test('horizontal results keep virtual rows, sort across groups and remember orientation', async ({page}) => {
  const tasks = Array.from({length:500}, (_, i) => task(i, ['success']));
  tasks[20] = task(20, ['success','failed','failed']);
  tasks[499] = task(499, ['timed_out','success']);
  tasks[100] = task(100, []);
  const chart = await openRecent(page, tasks);
  await chart.getByRole('button', { name:'横向' }).click();
  expect(await chart.locator('.recent-task').count()).toBeLessThan(35);
  await chart.locator('.failure-row').last().click();
  const failed = chart.locator('[data-task="sync-499"] [data-slot="1"]');
  await expect(failed).toBeFocused();
  await expect(failed).toBeInViewport();
  await page.keyboard.press('ArrowLeft');
  await expect(chart.locator('[data-task="sync-499"] [data-slot="2"]')).toBeFocused();
  await page.keyboard.press('ArrowUp');
  await expect(chart.locator('[data-task="sync-498"] [data-slot="1"]')).toBeFocused();
  await chart.getByLabel('隐藏全部成功').check();
  await expect(chart.locator('.recent-task')).toHaveCount(3);
  const sort = chart.getByLabel('执行结果排序');
  await sort.selectOption('streak');
  await expect(chart.locator('.recent-task').first()).toHaveAttribute('data-task', 'sync-499');
  await sort.selectOption('rate');
  await expect(chart.locator('.recent-task').first()).toHaveAttribute('data-task', 'sync-20');
  await expect(chart.locator('.recent-task').last()).toHaveAttribute('data-task', 'sync-100');
  await page.setViewportSize({width: 390,height:844});
  await page.reload();
  await expect(chart.locator('.recent-scroll.horizontal')).toBeVisible();
  await expect(chart.locator('[data-task="sync-0"] [data-slot="1"]')).toBeInViewport();
});
