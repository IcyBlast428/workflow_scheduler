import { test, expect } from '@playwright/test';

const today = '2026-11-04';
const task = (pid, name, group) => ({ pid, name, group, configured: true, enabled: true });
const tasks = [
  task('ledger', '每日账目核对', '财务'),
  task('orders', '订单状态同步', '同步'),
  task('stores', '门店信息同步', '同步'),
];

// A half-hour bucket ends at the next boundary. Log searches include the last microsecond.
function bucket(pid, date, slot, status, counts) {
  const time = minutes => new Date(Date.parse(date + 'T00:00:00Z') + minutes * 60000)
    .toISOString().slice(0, 19).replace('T', ' ');
  const start = slot * 30;
  return {
    pid, key: pid + '@' + slot, run_id: '', status, time: time(start + 27),
    start_time: time(start), end_time: time(start + 30),
    query_start: time(start), query_end: time(start + 29).slice(0, 16) + ':59.999999',
    failed: 0, cancelled: 0, ...counts,
  };
}

async function openTimeline(page, snapshot) {
  await page.route(/\/api\/taskinfo\/matrix(?:\?|$)/, route => {
    const date = new URL(route.request().url()).searchParams.get('date') || today;
    const sample = snapshot(date);
    if (!sample) return route.fulfill({ status: 503, json: { code: 100, message: '暂时无法读取轨迹' } });
    const data = {
      date, server_time: today + ' 23:59:59', cursor: date, tasks, active: [], pending: [],
      warnings: [], aggregated: true, bucket_minutes: 30,
      total_executions: sample.records.reduce((total, record) => total + record.count, 0),
      ...sample,
    };
    return route.fulfill({ json: { code: 20000, data } });
  });
  await page.goto('/#matrix?tab=timeline');
  await page.getByLabel('用户名', { exact: true }).fill('admin');
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await expect(page.locator('.matrix-summary')).toBeVisible();
  return page.locator('.matrix-page');
}

async function expectMetrics(matrix, expected) {
  for (const [key, value] of Object.entries(expected)) {
    await expect(matrix.locator('.matrix-summary [data-metric="' + key + '"] dd'))
      .toHaveText(new RegExp('^' + value + '(?:\\D|$)'));
  }
}

test('timeline restores mobile filters and 3D emphasis independently of the selected task', async ({page}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const matrix = await openTimeline(page, () => ({ records: [] }));
  const toggle = matrix.locator('.matrix-filter-toggle');
  const mode = matrix.getByLabel('矩阵视图', { exact: true });
  const task = matrix.getByLabel('选择任务', { exact: true });
  const emphasis = matrix.getByLabel('突出所选任务');
  await toggle.click();
  await mode.selectOption('3d');
  await task.selectOption('ledger');
  await emphasis.check();
  await page.reload();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(mode).toHaveValue('3d');
  await task.selectOption('orders');
  await expect(emphasis).toBeChecked();
});

test('hourly anomalies, representative records and navigation follow the current filters', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const matrix = await openTimeline(page, date => ({
    records: [
      bucket('ledger', date, 18, 'failed', { count: 10, success: 5, failed: 2, timed_out: 1, skipped: 2, cancelled: 1 }),
      bucket('ledger', date, 19, 'success', { count: 3, success: 3 }),
      bucket('orders', date, 18, 'timed_out', { count: 2, success: 1, failed: 1, timed_out: 1 }),
    ],
    active: [{ key: 'live', pid: 'stores', status: 'running', count: 1, time: date + ' 23:59:59', start_time: date + ' 23:50:00' }],
  }));
  const hour = matrix.locator('.heatmap-hour[data-hour="9"] [data-count]');
  const selected = matrix.getByRole('combobox', { name: /选择任务/ });
  await expectMetrics(matrix, { completed: 15, running: 1, abnormal: 5, affected: 2 });
  await expect(hour).toHaveAttribute('data-count', '5');
  const cell = matrix.locator('tr[data-pid="ledger"] .heatmap-cell[data-hour="9"][data-status="failed"]');
  await expect(cell).toHaveText('13');
  await cell.focus();
  await expect(page.getByRole('tooltip')).toContainText('13 条记录，4 次异常');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('tooltip')).toHaveCount(0);
  await cell.click();
  await expect(cell).toHaveAttribute('aria-pressed', 'true');
  await expect(selected).toHaveValue('ledger');
  await expect(matrix.locator('.matrix-record-list .chosen')).toContainText('09:27');
  await expect(matrix.locator('.matrix-current[aria-label="所选记录"]')).toContainText('查看该时间段日志');
  await page.screenshot({ path: 'test-results/timeline-interactions.png', fullPage: true });

  await matrix.getByLabel('分类', { exact: true }).selectOption('财务');
  await expectMetrics(matrix, { completed: 13, running: 0, abnormal: 4, affected: 1 });
  await expect(hour).toHaveAttribute('data-count', '4');
  await matrix.getByLabel('时间', { exact: true }).selectOption('60');
  await expectMetrics(matrix, { completed: 0, abnormal: 0, affected: 0 });
  await matrix.getByRole('button', { name: '清空筛选' }).click();
  await matrix.getByLabel('仅看异常').check();
  await expect(matrix.locator('.heatmap-table tbody tr[data-pid]')).toHaveCount(2);
  await expect(cell).toHaveText('4');
  await expect(matrix.locator('tr[data-pid="stores"]')).toHaveCount(0);
  const locate = matrix.getByRole('button', { name: '定位异常任务' });
  await locate.click();
  const first = await selected.inputValue();
  await locate.click();
  expect([first, await selected.inputValue()].sort()).toEqual(['ledger', 'orders']);
  await locate.click();
  await expect(selected).toHaveValue(first);
});

test('same-key buckets never carry selection across days and a midnight end stays on the queried date', async ({ page }) => {
  const previous = '2026-11-03';
  const matrix = await openTimeline(page, date => date === '2026-11-02' ? null : {
    records: [bucket('ledger', date, 47, 'success', { count: date === today ? 2 : 3, success: date === today ? 2 : 3 })],
  });
  const day = matrix.locator('#matrix-filters input[type="date"]');
  const cell = matrix.locator('tr[data-pid="ledger"] .heatmap-cell[data-hour="23"]');
  await cell.click();
  await expect(cell).toHaveAttribute('aria-pressed', 'true');
  await day.fill(previous);
  await expectMetrics(matrix, { completed: 3 });
  await expect(matrix.locator('.heatmap-cell[aria-pressed="true"]')).toHaveCount(0);
  await expect(matrix.locator('.matrix-record-list .chosen')).toHaveCount(0);
  await day.fill('2026-11-02');
  await expect(matrix.getByRole('alert')).toContainText('当前显示 ' + previous);
  await expectMetrics(matrix, { completed: 3 });

  await page.route('**/api/taskinfo/taskLogs?**', route => route.fulfill({ json: { code: 20000, data: { data: [], total: 0 } } }));
  await cell.click();
  const logs = page.waitForRequest('**/api/taskinfo/taskLogs?**');
  await matrix.getByRole('button', { name: '查看该时间段日志', exact: true }).click();
  const params = new URL((await logs).url()).searchParams;
  expect(params.get('taskid')).toBe('ledger');
  expect(params.getAll('datetimeval[]')).toEqual([previous + ' 23:30:00', previous + ' 23:59:59.999999']);
  const route = new URLSearchParams(new URL(page.url()).hash.split('?')[1]);
  expect(route.get('start')).toBe(previous);
  expect(route.get('end')).toBe(previous);
});

test('mobile timeline pages 50 tasks at a time and searches all names and IDs', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const many = Array.from({ length: 52 }, (_, i) => task('batch-' + String(i + 1).padStart(3, '0'), '同步任务 ' + (i + 1), '数据同步'));
  many[51].name = '每日汇率归档与账目复核';
  const matrix = await openTimeline(page, date => ({
    tasks: many,
    records: [
      bucket('batch-051', date, 18, 'success', { count: 3, success: 3 }),
      bucket('batch-052', date, 18, 'failed', { count: 2, success: 1, failed: 1 }),
    ],
  }));
  const rows = matrix.locator('.heatmap-table tbody tr[data-pid]');
  await page.getByRole('button', {name:'亮色主题', exact:true}).click();
  await expect(rows).toHaveCount(50);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await matrix.getByRole('button', { name: '下一页', exact: true }).click();
  await expect(rows).toHaveCount(2);
  await expect(rows.last()).toHaveAttribute('data-pid', 'batch-052');
  await matrix.getByRole('button', { name: '上一页', exact: true }).click();
  await expect(rows).toHaveCount(50);
  await matrix.getByRole('button', { name: '筛选', exact: true }).click();
  const search = matrix.getByRole('searchbox', { name: '搜索任务' });
  await search.fill('BATCH-051');
  await expect(rows).toHaveCount(1);
  await expect(rows).toHaveAttribute('data-pid', 'batch-051');
  await search.fill('汇率归档');
  await expect(rows).toHaveCount(1);
  await expect(rows).toHaveAttribute('data-pid', 'batch-052');
  await expectMetrics(matrix, { completed: 2, abnormal: 1, affected: 1 });
  await matrix.getByRole('button', { name: '定位异常任务' }).click();
  await expect(rows.locator('.heatmap-cell[aria-pressed="true"]')).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: 'test-results/timeline-mobile.png', fullPage: true });
});
