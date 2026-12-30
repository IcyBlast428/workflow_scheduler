import { expect, test } from '@playwright/test';

const reply = data => ({ json: { code: 20000, data } });
const time = minute => new Date(Date.UTC(2026, 11, 24, 13, 32 + minute)).toISOString().slice(0, 19).replace('T', ' ');
const counts = [92,104,112,93,70,64,55,44,38,24,21,23,19,22,28,57,96,128,162,165,143,125,121,114];

function snapshot() {
  const failures = [
    { pid: 'orders', name: '订单增量同步', run_id: 'a'.repeat(32), last_status: 1, end_time: time(56) },
    { pid: 'stock', name: '库存快照', run_id: 'b'.repeat(32), last_status: -9, end_time: time(43), failed_times: 3 },
    { pid: 'archive', name: '日报归档', run_id: '', last_status: 1, end_time: '' },
  ];
  return {
    summary: { total: 128, running: 110, paused: 7, stopped: 11, invalid: 0, pending: 5, failed_jobs: 3 },
    insights: {
      as_of: time(60), activity: { active: 6, maximum: 20, waiting: 2 },
      failures, upcoming: [{ pid: 'sales', name: '销售汇总', next_run_time: time(68) }],
      recent: [failures[0], { pid: 'sales', name: '销售汇总', run_id: 'c'.repeat(32), last_status: 0, end_time: time(50) }],
      trend: counts.map((total, i) => {
        const failed = i === 23 ? 2 : 0;
        return { hour: time((i - 23) * 60 + 28), success: total - failed, failed, other: 0 };
      }),
    },
    cpu_timeline: {
      current: 32, current_memory: 56,
      samples: Array.from({ length: 61 }, (_, i) => ({
        time: time(i),
        cpu: i === 40 ? 92 : Math.round(30 + 4 * Math.sin(i) + 24 * Math.exp(-((i - 40) ** 2) / 4)),
        memory: i === 40 ? 68 : Math.round(56 + 2 * Math.cos(i / 2) + 10 * Math.exp(-((i - 40) ** 2) / 25)),
      })),
    },
  };
}

async function open(page, data = snapshot()) {
  const lookups = [];
  await page.route('**/api/taskinfo/dashboard*', route => route.fulfill(reply(data)));
  await page.route('**/api/taskinfo/resource-peak?**', route => {
    const at = new URL(route.request().url()).searchParams.get('at');
    lookups.push(at);
    const items = [['订单增量同步', 24, 56], ['库存快照', 32, 43], ['销售汇总', 38, 50]]
      .map(([task_name, start, end], i) => ({ task_name, run_id: String(i + 1).repeat(32), start_time: time(start), end_time: time(end) }))
      .filter(row => row.start_time <= at && row.end_time >= at);
    return route.fulfill(reply({ items }));
  });
  await page.goto('/admin/#dashboard');
  await page.getByLabel('用户名', { exact: true }).fill('admin');
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await expect(page.locator('.dashboard-summary')).toHaveAttribute('aria-busy', 'false');
  return lookups;
}

async function expectWorkspaceSpacing(page) {
  const layout = await page.locator('.dashboard-overview .surface-card:visible').evaluateAll(panels => {
    const shared = getComputedStyle(document.documentElement);
    const token = name => shared.getPropertyValue(name).trim();
    const [first, second, third, last, chart, bottom] = panels.map(panel => panel.getBoundingClientRect());
    const gaps = [second.left - first.right, chart.top - last.bottom, bottom.top - chart.bottom];
    if (third.top > first.top) gaps.push(third.top - first.bottom);
    return {
      inset: getComputedStyle(document.querySelector('.content')).padding,
      gaps,
      cards: panels.map(panel => {
        const style = getComputedStyle(panel);
        return { padding: style.padding, radius: style.borderRadius };
      }),
      pagePadding: token('--page-padding'),
      gap: parseFloat(token('--page-gap')),
      card: { padding: token('--panel-padding'), radius: token('--panel-radius') },
    };
  });
  expect(layout.inset).toBe(layout.pagePadding);
  expect(layout.cards).toEqual(Array(6).fill(layout.card));
  for (const gap of layout.gaps) expect(gap).toBeCloseTo(layout.gap, 1);
}

test('异常优先，手机首屏能直接查日志，刷新保留趋势展开与当前页签', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const data = snapshot();
  data.summary.failed_jobs = 4;
  data.insights.failures.push({ ...data.insights.failures[0], pid: 'fourth', name: '第四项异常' });
  data.insights.failures[0].name = '跨区域订单汇总和核对'.repeat(20);
  await open(page, data);
  const rows = page.locator('.failure-row');
  await expect(rows).toHaveCount(3);
  await expect(rows.first()).toBeInViewport({ ratio: 1 });
  await expect(rows.first().locator('.action')).toHaveText('查看日志');
  await expect(rows.first().locator('.action')).toBeInViewport({ ratio: 1 });
  await expect(page.locator('.execution-trend')).toBeHidden();
  await page.getByRole('button', { name: '再看 1 项异常' }).press('Enter');
  await expect(rows.last()).toContainText('第四项异常');
  const toggle = page.locator('.fold-chart');
  await toggle.press('Enter');
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(page.locator('.execution-trend')).toBeVisible();
  await page.getByRole('button', { name: '最近执行' }).click();
  const refreshed = page.waitForResponse('**/api/taskinfo/dashboard?*');
  await page.getByRole('button', { name: '刷新总览' }).click();
  await refreshed;
  await expect(page.getByRole('region', { name: '最近执行' })).toBeVisible();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await toggle.press('Space');
  await expect(page.locator('.execution-trend')).toBeHidden();
  await expect(toggle).toBeFocused();
  await page.getByRole('button', { name: '执行趋势', exact: true }).click();
  await expect(page.locator('.execution-trend')).toBeVisible();
});

test('没有异常时保持趋势优先，任务信息默认显示最近执行', async ({ page }) => {
  const data = snapshot();
  const failures = data.insights.failures;
  data.summary.failed_jobs = 0;
  data.insights.failures = [];
  await open(page, data);
  await expect(page.locator('.execution-trend')).toBeVisible();
  await expect(page.locator('.dashboard-summary + .dashboard-resources')).toBeVisible();
  await expect(page.getByRole('region', { name: '最近执行' })).toBeVisible();
  data.summary.failed_jobs = failures.length;
  data.insights.failures = failures;
  await page.getByRole('button', { name: '刷新总览' }).click();
  await expect(page.locator('.dashboard-summary + .dashboard-insights')).toBeVisible();
  await expect(page.locator('.failure-row')).toHaveCount(3);
});

test('overview switches between trends and a single time-aligned resource review, preserving selections', async ({ page }) => {
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', msg => { if (msg.type() === 'error' && !msg.text().includes('Failed to load resource')) errors.push(msg.text()); });
  await page.setViewportSize({ width: 1440, height: 900 });
  const lookups = await open(page);
  const resources = page.getByRole('button', { name: '资源使用', exact: true });
  const trend = page.getByRole('button', { name: '执行趋势', exact: true });
  const slider = page.getByRole('slider', { name: /CPU 和内存/ });
  const rows = page.locator('.resource-run');
  await expect(page.locator('.dashboard-summary .metric-card strong')).toHaveText(['1,248', '99.84%', '6 / 20', '2']);
  await expect(page.locator('.dashboard-insights .failure')).toHaveCount(3);
  await expect(page.locator('.dashboard-summary + .dashboard-insights')).toBeVisible();
  await expect(page.locator('.failure-row').nth(2)).toBeInViewport({ ratio: 1 });
  const actionEdges = await page.locator('.failure .action').evaluateAll(nodes =>
    nodes.map(node => node.getBoundingClientRect().right));
  expect(new Set(actionEdges).size).toBe(1);
  await expect(page.locator('.dashboard-overview .surface-card:visible')).toHaveCount(6);
  await expect(page.locator('.trend-axis span')).toHaveCount(24);
  await page.mouse.move(0, 0);
  await expectWorkspaceSpacing(page);
  await page.screenshot({ path: 'test-results/dashboard-trend.png', fullPage: true, animations: 'disabled' });
  await page.getByRole('button', { name: '最近执行' }).click();
  expect(lookups).toEqual([]);
  await resources.click();
  await expect(rows).toHaveCount(3);
  expect(lookups).toEqual([time(40)]);
  await expect(slider).toHaveAttribute('aria-valuetext', /14:12:00.*92.0%.*68.0%/);
  await page.screenshot({ path: 'test-results/dashboard-resources.png', fullPage: true, animations: 'disabled' });
  const plot = await slider.boundingBox();
  await page.mouse.move(plot.x + plot.width * 2 / 3, plot.y + 20);
  const tip = slider.locator('.plot-value');
  await expect(tip.locator('time')).toHaveText('14:12:00');
  const box = await tip.boundingBox();
  expect(box.x + box.width).toBeLessThan(plot.x + plot.width * 2 / 3);
  await page.mouse.down();
  await page.mouse.move(plot.x + plot.width / 2, plot.y + 80, { steps: 6 });
  await expect(tip.locator('time')).toHaveText('14:02:00');
  expect(lookups).toEqual([time(40)]);
  await page.mouse.up();
  await expect(rows).toHaveCount(1);
  expect(lookups).toEqual([time(40), time(30)]);
  await page.getByRole('button', { name: 'CPU 峰值' }).click();
  await expect(rows).toHaveCount(3);

  for (const width of [1440, 1024, 768, 761, 760, 701, 700, 390, 320]) {
    await page.setViewportSize({ width, height: 900 });
    await expectWorkspaceSpacing(page);
    const bounds = await page.locator('.dashboard-overview').evaluate(root => {
      const rect = selector => root.querySelector(selector).getBoundingClientRect();
      const cards = [...root.querySelectorAll('.dashboard-summary .metric-card')].map(n => n.getBoundingClientRect());
      const chart = rect('.dashboard-chart'), tasks = rect('.resource-results'), plot = rect('.resource-plot');
      const bars = [...root.querySelectorAll('.run-track')].map(n => n.getBoundingClientRect());
      const guide = rect('.resource-plot .plot-cursor').left;
      const first = rect('.run-bar');
      return {
        overflow: document.documentElement.scrollWidth > innerWidth,
        columns: cards.filter(box => box.y === cards[0].y).length,
        equal: cards.every(box => Math.abs(box.width - cards[0].width) < 1 && box.height === cards[0].height),
        edges: [chart, tasks].every(box => box.left === cards[0].left && Math.abs(box.right - cards.at(-1).right) < 1),
        axis: bars.every(box => Math.abs(box.left - plot.left) < 1 && Math.abs(box.width - plot.width) < 1),
        peak: Math.abs(guide - (plot.left + plot.width * 40 / 60)) < 1,
        duration: Math.abs(first.left - plot.left - plot.width * 24 / 60) < 1 &&
          Math.abs(first.width - plot.width * 32 / 60) < 1,
        cursors: [...root.querySelectorAll('.run-track .plot-cursor')].every(n => Math.abs(n.getBoundingClientRect().left - guide) < 1),
      };
    });
    expect(bounds, 'width ' + width).toEqual({ overflow: false, columns: width > 700 ? 4 : 2,
      equal: true, edges: true, axis: true, cursors: true, peak: true, duration: true });
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.mouse.move(0, 0);
  await page.screenshot({ path: 'test-results/dashboard-resources-mobile.png', fullPage: true, animations: 'disabled' });
  await slider.click();
  await expect(rows).toHaveCount(1);
  expect(lookups.at(-1)).toBe(time(30));
  await page.getByRole('button', { name: '刷新总览' }).click();
  await expect(resources).toHaveAttribute('aria-pressed', 'true');
  await expect(slider).toHaveAttribute('aria-valuenow', '30');
  await slider.press('Home');
  await expect(page.getByText('该时刻没有任务在运行。')).toBeVisible();
  await page.getByRole('button', { name: '清除选择' }).click();
  await expect(page.getByRole('region', { name: '最近执行' })).toBeVisible();
  await page.getByRole('button', { name: 'CPU 峰值' }).click();
  await expect(rows).toHaveCount(3);
  await trend.click();
  await expect(page.getByRole('region', { name: '最近执行' })).toBeVisible();
  await expect(page.locator('.resource-results')).toHaveCount(0);
  await page.getByRole('button', { name: '亮色主题' }).click();
  await page.getByRole('button', { name: '任务概况' }).click();
  await expect(page.locator('.task-counts strong')).toHaveText(['128', '5', '3', '0']);
  await expect(page.getByRole('region', { name: '调度状态分布' })).toBeVisible();
  await expectWorkspaceSpacing(page);
  await page.screenshot({ path: 'test-results/dashboard-counts-mobile.png', fullPage: true, animations: 'disabled' });
  expect(errors).toEqual([]);
});

test('missing resource samples and a single memory sample keep the other dashboard controls usable', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 730 });
  const data = snapshot();
  data.cpu_timeline = { current: null, current_memory: 60, samples: [] };
  data.insights.failures[1].name = 'db_update_daily_jobs_'.repeat(8);
  data.insights.trend.forEach(row => Object.assign(row, { success: 0, failed: 0, other: 1 }));
  const lookups = await open(page, data);
  await expect(page.locator('.dashboard-summary .metric-card strong')).toHaveText(['15', '—', '6 / 20', '2']);
  const alert = page.locator('.failure-row').nth(1);
  const limits = await alert.evaluate(row => {
    const rect = selector => row.querySelector(selector).getBoundingClientRect();
    return [rect('.identity').right <= rect('.action').left,
      rect('.description').right <= rect('.failure-actions').left,
      rect('time').right <= rect('.failure-actions').left];
  });
  expect(limits).toEqual([true, true, true]);
  await page.getByRole('button', { name: '资源使用' }).click();
  await expect(page.getByText('暂无资源采样')).toBeVisible();
  await expect(page.locator('.resource-current dd')).toHaveText(['—', '60.0%']);
  await expect(alert).toBeVisible();
  expect(lookups).toEqual([]);
  data.cpu_timeline.samples.push({ time: time(60), cpu: null, memory: 60 });
  await page.getByRole('button', { name: '刷新总览' }).click();
  await expect(page.getByRole('button', { name: 'CPU 峰值' })).toBeDisabled();
  await expect(page.getByRole('button', { name: '内存峰值' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.resource-axis span')).toHaveText(['14:32:00']);
  await expect(page.getByText('该时刻没有任务在运行。')).toBeVisible();
  expect(lookups).toEqual([time(60)]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole('button', { name: '今日执行' }).click();
  const params = new URLSearchParams(new URL(page.url()).hash.split('?')[1]);
  expect(Object.fromEntries(params)).toMatchObject({ tab: 'logs', scope: 'all',
    from: '2026-12-24 00:00:00', to: '2026-12-24 23:59:59.999999' });
});

test.describe('resource timeline on touch screens', () => {
  test.use({ hasTouch: true, viewport: { width: 390, height: 844 } });
  test('tapping a sample selects one instant and a failed lookup can be retried in place', async ({ page }) => {
    const lookups = await open(page);
    await page.getByRole('button', { name: '资源使用' }).tap();
    await expect(page.locator('.resource-run')).toHaveCount(3);
    await page.route('**/api/taskinfo/resource-peak?**', route => route.fulfill({
      status: 503, json: { message: '暂时无法读取运行任务' },
    }), { times: 1 });
    const slider = page.getByRole('slider', { name: /CPU 和内存/ });
    await slider.tap();
    await expect(page.getByRole('alert')).toContainText('暂时无法读取运行任务');
    await expect(page.locator('.resource-run')).toHaveCount(0);
    await page.getByRole('button', { name: '重试', exact: true }).tap();
    await expect(page.locator('.resource-run')).toHaveCount(1);
    expect(lookups).toEqual([time(40), time(30)]);
    await expect(slider).toHaveAttribute('aria-valuenow', '30');
    await page.getByRole('button', { name: '清除选择' }).tap();
    await expect(page.getByRole('region', { name: '异常任务' })).toBeVisible();
  });
});
