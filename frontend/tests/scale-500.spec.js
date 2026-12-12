import { test, expect } from '@playwright/test';

const day = '2026-12-10';
const catalog = Array.from({ length: 500 }, (_, index) => {
  const n = index + 1, suffix = String(n).padStart(3, '0');
  const long = [1, 100, 401, 491, 500].includes(n);
  return {
    id: (long ? 'regionalreconciliation'.repeat(7) : 'order_') + suffix,
    name: '第' + suffix + '项 · ' + (long ? '跨区域门店每日交易流水核对与账务归档'.repeat(4) : '门店销售数据同步'),
    group_name: '区域' + String(Math.ceil(n / 50)).padStart(2, '0') + ' · 每日汇率换算与跨境订单结算核对',
    tags: ['日终', '核对'], schedule_configured: true, schedule_enabled: true, state: 'true',
    max_instances: 2, running_instances: 0, next_run_time: '2026-12-11 06:00:00', last_status: n === 500 ? 1 : 0,
  };
});
const last = catalog.at(-1);
const tasks = catalog.map(row => ({ pid: row.id, name: row.name, group: row.group_name, configured: true, enabled: true }));
function record(index, slot = 0) {
  const run = (100 * index + slot + 1).toString(16).padStart(32, '0');
  const time = day + ' ' + String(index % 24).padStart(2, '0') + ':' + (50 - slot) + ':00';
  return {
    key: run + '@' + time, run_id: run, pid: tasks[index].pid, count: 1, scope: 'all',
    status: index === 499 && !slot ? 'failed' : 'success',
    time, start_time: time, end_time: time, query_start: time, query_end: time,
  };
}

async function mock(page) {
  const fixtures = {
    '/api/user/info': { name: 'admin', roles: ['admin'], csrf_token: 'ui-test-token' },
    '/api/user/ready': { ready: true }, '/api/user/health': { status: 'ok' },
    '/api/taskinfo/groups': [...new Set(tasks.map(task => task.group))],
    '/api/taskinfo/events': { task_revision: 'stable', logs: { revision: 1 } },
    '/api/taskinfo/taskLogs': { data: [], total: 0, has_more: false },
    '/api/taskinfo/matrix': {
      tasks, date: day, server_time: day + ' 23:59:59', records: tasks.map((_, index) => record(index)),
      active: [], pending: [], warnings: [], total_executions: tasks.length, aggregated: false, cursor: 'day-1',
    },
  };
  const requests = [];
  await page.route('**/api/**', route => {
    const { pathname, searchParams: query } = new URL(route.request().url());
    const reply = data => route.fulfill({ json: { code: 20000, data } });
    if (pathname === '/api/taskinfo/state') {
      const { currentPage, pagesize, taskgroup, taskid = '', taskname = '', status } = Object.fromEntries(query);
      const rows = catalog.filter(row => row.name.includes(taskname) && row.id.includes(taskid)
        && (!taskgroup || taskgroup === row.group_name) && (status !== 'failed' || row.last_status === 1));
      const start = (currentPage - 1) * pagesize;
      requests.push({ page: Number(currentPage), size: Number(pagesize), total: rows.length });
      return reply({ items: rows.slice(start, start + Number(pagesize)), total: rows.length });
    }
    if (pathname === '/api/taskinfo/matrix-recent') {
      const limit = Number(query.get('limit')), cursor = 'recent-' + limit;
      const incremental = query.get('cursor') === cursor;
      return reply({
        limit, cursor, incremental, server_time: day + ' 23:59:59', removed: [],
        tasks: incremental ? [] : tasks.map((task, i) => ({
          ...task, records: Array.from({ length: limit }, (_, slot) => record(i, slot)),
        })),
      });
    }
    return reply(fixtures[pathname] || {});
  });
  return requests;
}

async function readLayout(page, readings, name, fields, screenshot = false) {
  const metrics = await page.evaluate(() => ({
    viewport: document.documentElement.clientWidth, content: document.documentElement.scrollWidth,
  }));
  readings.push({ name, ...metrics, ...fields });
  expect(metrics.content, name).toBeLessThanOrEqual(metrics.viewport);
  if (screenshot) await page.screenshot({ path: 'test-results/scale-' + page.viewportSize().width + '-' + name + '.png' });
}

async function menuId(page, row) {
  // Grid items expose their full task ID through the accessible favourite action.
  await row.getByRole('button', { name: '更多', exact: true }).click();
  const menu = page.locator('.action-menu');
  await expect(menu.getByRole('button', { name: '配置', exact: true })).toBeInViewport();
  const name = await menu.locator('.favorite-button').getAttribute('aria-label');
  await page.keyboard.press('Escape');
  await expect(menu).toBeHidden();
  return name.replace(/^收藏任务 /, '');
}

test('跳页控件适配窄屏和亮色主题，保留跨页勾选及筛选草稿', async ({ page }) => {
  const requests = await mock(page);
  await page.addInitScript(() => localStorage.setItem('workflow_scheduler_theme', 'light'));
  await page.goto('/#tasks');
  const pager = page.getByRole('navigation', { name: '任务分页' });
  const field = pager.getByLabel('跳至任务页码');
  const link = page.getByRole('button', { name: /^跳至任务分页/ });
  const lane = page.locator('.list-control-lane');
  await expect(link).toBeVisible();
  for (const width of [320, 360, 390, 601, 820, 1024, 1366]) {
    await page.setViewportSize({ width, height:840 });
    await link.click();
    await expect(field).toBeFocused();
    for (const region of [pager, lane]) {
      expect(await region.evaluate(node => node.scrollWidth <= node.clientWidth + 1), String(width)).toBe(true);
    }
    await expect(pager.getByRole('button', { name:'跳转' })).toBeInViewport();
    const buttons = await pager.locator('.pagination-controls > button').evaluateAll(nodes =>
      nodes.map(node => node.getBoundingClientRect().top));
    expect(buttons[0]).toBe(buttons[1]);
    if (width === 320 || width === 1366) {
      await page.screenshot({ path:'test-results/scale-' + width + '-pager.png' });
    }
  }
  for (const invalid of ['0', '-1', '1.5', '1e1', '']) {
    await field.fill(invalid);
    await field.press('Enter');
    await expect(field).toHaveAttribute('aria-invalid', 'true');
    await expect(field).toHaveAccessibleDescription(/1 到 50/);
  }
  expect(requests.every(r => r.page === 1)).toBe(true);
  await field.press('Escape');
  await page.locator('#taskname').fill('未提交的搜索');
  const checkbox = page.getByRole('checkbox', { name:'选择任务 order_002', exact:true });
  await checkbox.check();
  await field.fill('25');
  await pager.getByRole('button', { name:'跳转' }).click();
  await expect(page.locator('.task-row-id').first()).toHaveText(catalog[240].id);
  await expect(page.locator('.selection-count')).toContainText('其他页 1 项');
  await expect(page.locator('#taskname')).toHaveValue('未提交的搜索');
  await field.fill('1');
  await field.press('Enter');
  await expect(checkbox).toBeChecked();
});

for (const [width, height] of [[1366, 900], [390, 844]]) {
  test('500 tasks · 三种视图直达末页、筛选及执行定位 ' + width + 'px', async ({ page }, testInfo) => {
    test.setTimeout(75000);
    const readings = [];
    await page.setViewportSize({ width, height });
    const requests = await mock(page);
    await page.goto('/#tasks');
    const count = page.locator('.result-count'), pager = page.getByRole('navigation', { name: '任务分页' });
    const field = pager.getByLabel('跳至任务页码');
    const jump = async number => {
      await field.fill(String(number));
      await field.press('Enter');
    };
    await expect(count).toHaveText('500 个任务');
    await page.getByRole('button', { name: /^跳至任务分页/ }).click();
    await expect(field).toBeFocused();
    await jump(51);
    await expect(pager.getByRole('alert')).toContainText('1 到 50');
    await field.press('Escape');
    await expect(field).toHaveValue('1');
    expect(requests.some(request => request.page === 51)).toBe(false);
    await jump(50);
    const listIds = page.locator('.task-row-id');
    await expect(listIds.last()).toHaveText(last.id);
    await expect(listIds.first()).toHaveText(catalog[490].id);
    await expect(page.locator('.task-table .task-name-link').first()).toBeInViewport();
    expect(requests.at(-1)).toEqual({ page: 50, size: 10, total: 500 });
    await readLayout(page, readings, 'page-50', { rows: await listIds.count(), last: await listIds.last().textContent() }, true);
    await pager.locator('select').selectOption('100');
    await expect(listIds.first()).toHaveText(catalog[0].id);
    const views = page.getByRole('group', { name: '任务视图' });
    for (const [label, selector, name, idSelector] of [
      ['列表', '.task-table tbody tr', 'list', '.task-row-id'],
      ['卡片', '.task-card', 'cards', '.task-card-id'],
      ['网格', '.task-grid-item', 'grid', null],
    ]) {
      await views.getByRole('button', { name: label, exact: true }).click();
      const rows = page.locator(selector);
      const identify = row => idSelector ? row.locator(idSelector).textContent() : menuId(page, row);
      await expect(rows).toHaveCount(100);
      if (name !== 'list') await jump(1);
      await expect(rows.first().locator('.task-name-link')).toHaveAttribute('title', catalog[0].name);
      const first = await identify(rows.first());
      expect(first).toBe(catalog[0].id);
      await jump(5);
      await expect(rows.last().locator('.task-name-link')).toHaveAttribute('title', last.name);
      await expect(pager.getByRole('button', { name: '下一页' })).toBeDisabled();
      await pager.getByRole('button', { name: '上一页' }).click();
      await expect(rows.first().locator('.task-name-link')).toHaveAttribute('title', catalog[300].name);
      await pager.getByRole('button', { name: '下一页' }).click();
      await expect(rows.last().locator('.task-name-link')).toHaveAttribute('title', last.name);
      const names = await rows.locator('.task-name-link').evaluateAll(nodes => nodes.map(node => node.title));
      expect(names).toEqual(catalog.slice(400).map(row => row.name));
      const final = await identify(rows.last());
      expect(final).toBe(last.id);
      await rows.last().getByRole('button', { name: '手动执行', exact: true }).click({ trial: true });
      await page.evaluate(() => window.scrollTo(0, 0));
      await readLayout(page, readings, name, { rows: names.length, first, last: final }, true);
    }
    const search = page.getByRole('search', { name: '筛选任务' });
    await search.locator('#taskname').fill('第500项');
    await search.locator('#taskname').press('Enter');
    await expect(count).toHaveText('1 个任务');
    expect(requests.at(-1).page).toBe(1);
    await search.getByRole('button', { name: '清空', exact: true }).click();
    await expect(count).toHaveText('500 个任务');
    await search.getByRole('button', { name: /更多筛选/ }).click();
    await search.getByLabel('任务分组').selectOption(last.group_name);
    await expect(count).toHaveText('50 个任务');
    await search.locator('#taskid').fill(last.id);
    await search.locator('#taskid').press('Enter');
    const match = page.locator('.task-grid-item');
    await expect(match).toHaveCount(1);
    await expect(match).toContainText(last.name);
    const contained = await search.evaluate(form => {
      const bounds = form.getBoundingClientRect();
      return [...form.querySelectorAll('input, select, button')].every(node => {
        const rect = node.getBoundingClientRect();
        return !rect.width || (rect.left >= bounds.left && rect.right <= bounds.right);
      });
    });
    expect(contained, '筛选框、长 ID 和已应用条件都在筛选面板内').toBe(true);
    await readLayout(page, readings, 'filtered', { count: await count.innerText() }, true);
    await match.getByRole('button', { name: '更多', exact: true }).click();
    await page.locator('.action-menu').getByRole('button', { name: '近 7 天执行记录' }).click();
    await expect(page.getByLabel('任务编号', { exact: true })).toHaveValue(last.id);

    const tabs = page.getByRole('navigation', { name: '任务执行分栏' });
    await tabs.getByRole('button', { name: '最近结果' }).click();
    const recent = page.locator('.recent-executions');
    await expect(recent.locator('.recent-total')).toContainText('500 个任务');
    await recent.locator('.failure-row').filter({ hasText: last.name }).click();
    const cell = recent.locator('[data-task="' + last.id + '"] .recent-cell[data-slot="1"]');
    await expect(cell).toBeFocused();
    await expect(cell).toHaveClass(/failed/);
    await cell.click({ trial: true });
    await readLayout(page, readings, 'recent', {
      count: await recent.locator('.recent-total').innerText(), renderedColumns: await recent.locator('[data-task]').count(),
    }, true);
    await tabs.getByRole('button', { name: '当日轨迹' }).click();
    const timeline = page.locator('.matrix-page');
    await expect(timeline.locator('[data-metric="completed"] dd')).toHaveText('500');
    await expect(timeline.locator('[data-metric="affected"] dd')).toHaveText('1');
    await timeline.getByRole('button', { name: '定位异常任务' }).click();
    const heatmap = timeline.locator('.heatmap-table tbody tr[data-pid]');
    await expect(heatmap).toHaveCount(50);
    await expect(timeline.getByLabel('选择任务', { exact: true })).toHaveValue(last.id);
    await expect(heatmap.locator('.heatmap-cell[aria-pressed="true"]')).toBeInViewport();
    await expect(timeline.locator('.matrix-record-list .chosen')).toContainText('19:50:00');
    await readLayout(page, readings, 'timeline', {
      completed: await timeline.locator('[data-metric="completed"] dd').innerText(),
      renderedRows: await heatmap.count(), selected: await timeline.getByLabel('选择任务', { exact: true }).inputValue(),
    }, true);
    await testInfo.attach('scale-' + width + '.json', {
      body: JSON.stringify({ readings, requests }, null, 2), contentType: 'application/json',
    });
    console.log('scale-' + width, readings.map(r => r.name + ' ' + r.content + '/' + r.viewport).join(', '));
  });
}
