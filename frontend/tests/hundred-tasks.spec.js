import { test, expect } from '@playwright/test';

const date = '2026-11-04';
const catalog = Array.from({ length: 100 }, (_, index) => {
  const n = index + 1;
  const long = [1, 51, 100].includes(n);
  const suffix = String(n).padStart(3, '0');
  return {
    id: (long ? 'regionalfinancialreconciliationproduction'.repeat(3) : 'orders') + suffix,
    name: '第' + suffix + '项 · ' + (long ? '跨区域门店每日交易流水核对与账务回执归档'.repeat(3) : '门店订单增量同步'),
    group_name: '区域' + String(Math.ceil(n / 10)).padStart(2, '0') + ' · 跨境结算及销售数据同步与历史账目归档',
    tags: ['日终', '自动核对'], schedule_configured: true, schedule_enabled: true, state: 'true',
    max_instances: 2, running_instances: 0, next_run_time: '2026-11-05 00:30:00',
    last_status: n === 100 ? 1 : 0,
  };
});
const last = catalog.at(-1);
const tasks = catalog.map(row => ({ pid: row.id, name: row.name, group: row.group_name, configured: true, enabled: true }));
function record(index, slot = 0) {
  const task = tasks[index];
  const runId = (100 * index + slot + 1).toString(16).padStart(32, '0');
  const hour = String(index === 99 ? 23 : index % 24).padStart(2, '0');
  const time = date + ' ' + hour + ':' + (50 - slot) + ':00';
  return {
    key: runId + '@' + time, pid: task.pid, run_id: runId, count: 1, scope: 'all',
    status: task.pid === last.id && !slot ? 'failed' : 'success',
    time, start_time: time, end_time: time, query_start: time, query_end: time,
  };
}

async function mockWorkspace(page) {
  const fixtures = {
    '/api/user/info': { name: 'admin', roles: ['admin'], csrf_token: 'ui-test-token' },
    '/api/user/ready': { ready: true }, '/api/user/health': { status: 'ok' },
    '/api/ai/status': { status: 'disabled' }, '/api/ai/result': { status: 'missing' },
    '/api/taskinfo/groups': [...new Set(tasks.map(task => task.group))],
    '/api/taskinfo/events': { task_revision: 'stable', logs: { revision: 1 } },
    '/api/taskinfo/taskLogs': { data: [], total: 0, has_more: false },
    '/api/taskinfo/matrix': {
      tasks, date, server_time: date + ' 23:59:59', records: tasks.map((_, i) => record(i)),
      active: [], pending: [], warnings: [], total_executions: tasks.length, aggregated: false, cursor: 'day-1',
    },
  };
  await page.route('**/api/**', route => {
    const { pathname, searchParams: query } = new URL(route.request().url());
    const reply = data => route.fulfill({ json: { code: 20000, data } });
    if (pathname === '/api/taskinfo/state') {
      const size = Number(query.get('pagesize'));
      const offset = (Number(query.get('currentPage')) - 1) * size;
      const rows = catalog.filter(row => row.name.includes(query.get('taskname') || ''));
      return reply({ items: rows.slice(offset, offset + size), total: rows.length });
    }
    if (pathname === '/api/taskinfo/matrix-recent') {
      const limit = Number(query.get('limit'));
      const cursor = 'recent-' + limit;
      const incremental = query.get('cursor') === cursor;
      return reply({
        cursor, limit, incremental, server_time: date + ' 23:59:59', removed: [],
        tasks: incremental ? [] : tasks.map((task, i) => ({
          ...task, records: Array.from({ length: limit }, (_, j) => record(i, j)),
        })),
      });
    }
    return reply(fixtures[pathname] || {});
  });
  await page.addInitScript(() => localStorage.setItem('wfs:task-table:v1:admin', JSON.stringify({ columns: ['group'] })));
}

async function capture(page, name) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  await page.screenshot({ path: 'test-results/hundred-' + page.viewportSize().width + '-' + name + '.png' });
}

for (const [width, height] of [[1366, 900], [820, 1000], [390, 844]]) {
  test('100 tasks remain reachable across task views and matrices at ' + width + 'px', async ({ page }) => {
    await page.setViewportSize({ width, height });
    await mockWorkspace(page);
    await page.goto('/#tasks');
    await expect(page.locator('.result-count')).toHaveText('100 个任务');
    await page.locator('.pagination select').selectOption('50');
    await expect(page.locator('.task-table tbody tr')).toHaveCount(50);
    await page.getByRole('button', { name: '下一页', exact: true }).click();
    await expect(page.locator('.task-row-id').last()).toHaveText(last.id);
    const views = page.getByRole('group', { name: '任务视图' });
    for (const [label, selector, shot] of [
      ['列表', '.task-table tbody tr', 'list'], ['卡片', '.task-card', 'cards'], ['网格', '.task-grid-item', 'grid'],
    ]) {
      await views.getByRole('button', { name: label, exact: true }).click();
      const rows = page.locator(selector);
      await expect(rows).toHaveCount(50);
      const item = rows.last();
      await expect(item.locator('.task-name-link')).toHaveAttribute('title', last.name);
      await page.evaluate(() => window.scrollTo(0, 0));
      await capture(page, shot);
      if (label === '列表' && width === 820) {
        // Sticky cells can cover their neighbours without causing document overflow.
        const cells = await rows.first().locator('td:visible').evaluateAll(items =>
          items.map(item => {
            const { left, right } = item.getBoundingClientRect();
            return { left, right };
          }));
        expect(cells.length).toBeGreaterThanOrEqual(5);
        for (let i = 1; i < cells.length; i++) {
          expect(cells[i - 1].right).toBeLessThanOrEqual(cells[i].left + 1);
        }
      }
      await item.getByRole('button', { name: '手动执行', exact: true }).click({ trial: true });
      await item.getByRole('button', { name: '更多', exact: true }).click();
      const menu = page.locator('.action-menu');
      await expect(menu.getByRole('button', { name: '配置', exact: true })).toBeInViewport();
      await page.keyboard.press('Escape');
      await expect(menu).toBeHidden();
    }
    const search = page.locator('#taskname');
    await search.fill('第100项');
    await search.press('Enter');
    const match = page.locator('.task-grid-item');
    await expect(match).toHaveCount(1);
    await expect(match).toContainText(last.name);
    await match.getByRole('button', { name: '更多', exact: true }).click();
    await page.locator('.action-menu').getByRole('button', { name: '近 7 天执行记录' }).click();
    await expect(page.getByLabel('任务编号', { exact: true })).toHaveValue(last.id);

    const tabs = page.getByRole('navigation', { name: '任务执行分栏' });
    await tabs.getByRole('button', { name: '最近结果' }).click();
    const recent = page.locator('.recent-executions');
    await expect(recent.locator('.recent-total')).toContainText('100 个任务');
    const column = recent.locator('[data-task="' + last.id + '"]');
    await expect(column).toHaveCount(0);
    await recent.locator('.failure-row').filter({ hasText: last.name }).click();
    const newest = column.locator('.recent-cell[data-slot="1"]');
    await expect(newest).toBeFocused();
    await expect(newest).toHaveClass(/failed/);
    await newest.click({ trial: true });
    await capture(page, 'recent');

    await tabs.getByRole('button', { name: '当日轨迹' }).click();
    const timeline = page.locator('.matrix-page');
    await expect(timeline.locator('[data-metric="completed"] dd')).toHaveText('100');
    await timeline.getByRole('button', { name: '下一页', exact: true }).click();
    const finalRow = timeline.locator('.heatmap-table tbody tr[data-pid="' + last.id + '"]');
    await finalRow.locator('.heatmap-cell[data-hour="23"]').click();
    await expect(timeline.getByLabel('选择任务', { exact: true })).toHaveValue(last.id);
    await expect(timeline.locator('.matrix-record-list .chosen')).toContainText('23:50:00');
    await timeline.getByRole('button', { name: '查看原始日志', exact: true }).click({ trial: true });
    await capture(page, 'timeline');
  });
}
