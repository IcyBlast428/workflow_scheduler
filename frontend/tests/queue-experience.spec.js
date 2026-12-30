import { expect, test } from '@playwright/test';

const longName = '跨区域订单汇总' + '与库存同步校验'.repeat(16);
const asOf = '2026-12-09 13:00:00.234567';
const requests = Array.from({ length: 100 }, (_, index) => {
  const status = index < 32 ? 'pending' : index < 42 ? 'unknown' : index < 60 ? 'expired' : 'accepted';
  return {
    id: 'scheduled:' + String(index).padStart(32, '0'),
    pid: index === 0 ? 'orders' : 'orders-' + 'team-'.repeat(12) + index,
    task_name: longName + index, kind: 'scheduled', status,
    created_at: index >= 44 && index < 60 ? '2026-12-07 12:00:00' : '2026-12-09 12:00:00.123456',
    expires_at: '2026-12-09 12:10:00',
    wait_seconds: status === 'pending' ? 141 : null,
    message: status === 'pending' ? '等待分组名额。'.repeat(18) : '执行器返回的状态需要核实。',
    run_id: status === 'accepted' ? index.toString(16).padStart(32, '0') : '',
  };
});

async function openQueue(page, routeFilter = '') {
  const api = { reads: [], writes: [], hold: null, fail: false, asOf, requests };
  await page.route('**/api/**', async route => {
    const { pathname, searchParams } = new URL(route.request().url());
    const reply = data => route.fulfill({ json: { code: 20000, data } });
    if (pathname === '/api/admin/operational/dispatch') {
      const params = Object.fromEntries(searchParams);
      api.reads.push(params);
      const hold = api.hold;
      api.hold = null;
      if (hold) await hold;
      if (api.fail) return route.fulfill({ status: 503, json: { code: 50300, message: '暂时无法刷新' } });
      const { query = '', pid, status } = params;
      const matches = api.requests.filter(row => (!pid || row.pid === pid) && (!status || row.status === status)
        && (!params.window_end || row.created_at.startsWith('2026-12-09'))
        && (row.task_name.includes(query) || row.pid.includes(query)));
      const pageNumber = Math.max(1, Math.min(Number(params.page), Math.ceil(matches.length / 25)));
      return reply({
        counts: { pending: 32, unknown: 10, expired: 2 }, as_of: api.asOf, active: 3, max_active: 4,
        oldest_wait_seconds: 141, cpu_percent: 42, memory_percent: 56,
        total: matches.length, page: pageNumber, page_size: 25,
        items: matches.slice((pageNumber - 1) * 25, pageNumber * 25),
      });
    }
    if (pathname === '/api/admin/operational/requests') api.writes.push(route.request().postDataJSON());
    const fixtures = {
      '/api/user/info': { name: 'admin', roles: ['admin'], csrf_token: 'test' },
      '/api/user/ready': { ready: true },
      '/api/user/health': { status: 'ok' },
    };
    return reply(fixtures[pathname] || {});
  });
  await page.goto('/#matrix?tab=queue' + routeFilter);
  const queue = page.getByRole('region', { name: '执行队列', exact: true });
  const rows = queue.locator('.queue-table tbody tr');
  await expect(rows.first()).toBeVisible();
  const button = name => queue.getByRole('button', { name, exact: true });
  return { api, queue, rows, button };
}

test('long request names fit desktop, tablet and phone and quick filters distinguish global from retained totals', async ({ page }) => {
  const { queue, rows, button, api } = await openQueue(page);
  await expect(rows).toHaveCount(25);
  await expect(queue.locator('.queue-context')).toContainText('共 100 条');
  for (const width of [1366, 820, 390, 320]) {
    const height = width === 1366 ? 768 : 844;
    await page.setViewportSize({ width, height });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect(await queue.locator('.queue-scroll').evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
    await expect(rows.first().locator('.task-name-link')).toHaveText(longName + '0');
    await expect(rows.first().locator('.queue-state')).toContainText('等待派发');
    await expect(rows.nth(width === 1366 ? 3 : 0)).toBeInViewport({ ratio: 0.99 });
    await expect(rows.first().locator('.queue-investigate')).toBeInViewport({ ratio: 1 });
    await page.screenshot({ path: 'test-results/queue-' + width + '.png', fullPage: true });
  }
  const expand = rows.first().getByRole('button', { name: '关联排查' });
  await expand.click();
  const related = rows.first().getByRole('group', { name: '关联排查' });
  await expect(related.getByRole('button')).toHaveText(['执行记录', '平台事件', '通知告警']);
  await related.getByRole('button').first().press('Escape');
  await expect(expand).toBeFocused();
  await expect(related).toHaveCount(0);
  await button('下一页').click();
  await expect(rows.first()).toHaveAttribute('data-request', requests[25].id);
  await button('筛选待人工核对').click();
  await expect(rows).toHaveCount(10);
  expect(api.reads.at(-1)).toMatchObject({ page: '1', status: 'unknown', capacity: '1' });
  await button('筛选等待超时').click();
  await expect(rows).toHaveCount(2);
  expect(api.reads.at(-1).window_end).toBe(asOf);
  await expect(button('筛选等待超时').locator('strong')).toHaveText('2');
  await expect(queue.locator('.queue-context')).toContainText('共 2 条');
  await expect(queue.locator('.queue-context')).toContainText('2026-12-08 13:00:00 至 2026-12-09 13:00:00');
  await expect(page).toHaveURL(/window_end=/);
  await button('查看全部留存记录').click();
  await expect(rows).toHaveCount(18);
  await expect(button('筛选等待超时')).toHaveAttribute('aria-pressed', 'false');
  expect(api.reads.at(-1)).not.toHaveProperty('window_end');
  await expect(page).not.toHaveURL(/window_end=/);
  await expect(queue.locator('.queue-context')).toContainText('共 18 条');
  expect(api.writes).toEqual([]);
});

test('exact task ID and text filters are independent, pagination uses the server page and refresh preserves edits', async ({ page }) => {
  const { queue, api, rows, button } = await openQueue(page, '&taskid=orders&query=orders&status=pending&page=9');
  await expect(rows).toHaveCount(1);
  await expect(queue.locator('.exact-filter')).toContainText('orders');
  const query = queue.getByLabel('任务名称或 ID');
  await expect(query).toHaveValue('orders');
  await expect(queue.getByLabel('请求状态')).toHaveValue('pending');
  await expect.poll(() => new URLSearchParams(new URL(page.url()).hash.split('?')[1]).get('page') || '1').toBe('1');
  await button('移除任务 ID 筛选').click();
  await expect(rows).toHaveCount(25);
  expect(api.reads.at(-1)).toMatchObject({ query: 'orders', status: 'pending', page: '1' });
  expect(api.reads.at(-1)).not.toHaveProperty('pid');
  await button('下一页').click();
  await expect(rows).toHaveCount(7);
  await query.fill('尚未提交的查询');
  const read = page.waitForResponse('**/api/admin/operational/dispatch?*');
  await button('刷新队列').click();
  await read;
  await expect(query).toHaveValue('尚未提交的查询');
  await expect(queue).toContainText('筛选条件尚未应用');
  expect(api.reads.at(-1)).toMatchObject({ query: 'orders', status: 'pending', page: '2' });
  await button('清空筛选').click();
  await expect(query).toHaveValue('');
  await expect(rows).toHaveCount(25);
  await expect(queue.locator('.queue-context')).toContainText('共 100 条');
});

test('late polling cannot replace a search, a failed refresh keeps the last result and review suspends polling', async ({ page }) => {
  await page.clock.install();
  const { queue, api, rows, button } = await openQueue(page);
  let release;
  api.hold = new Promise(resolve => { release = resolve; });
  await page.clock.fastForward(5001);
  await expect.poll(() => api.hold === null).toBe(true);
  try {
    await button('筛选待人工核对').click();
    await expect(rows).toHaveCount(10);
  } finally {
    const oldRead = page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname === '/api/admin/operational/dispatch' && !url.searchParams.has('status');
    });
    release();
    await (await oldRead).finished();
  }
  await page.clock.runFor(100);
  await expect(rows).toHaveCount(10);
  api.fail = true;
  await button('刷新队列').click();
  await expect(queue.getByRole('alert')).toContainText('仍显示上次成功读取的结果');
  await expect(rows).toHaveCount(10);
  await expect(button('核对执行').first()).toBeDisabled();
  api.fail = false;
  await button('重试读取').click();
  await button('核对执行').first().click();
  const review = page.getByRole('dialog', { name: '核对执行' }).getByRole('form', { name: '核对派发请求' });
  await expect(review).toBeVisible();
  await expect(review).toContainText(requests[32].id);
  await expect(review.locator('input')).toBeFocused();
  const before = api.reads.length;
  await page.clock.fastForward(10001);
  expect(api.reads).toHaveLength(before);
  await review.getByRole('button', { name: '收起', exact: true }).click();
  await expect(button('核对执行').first()).toBeFocused();
  await expect.poll(() => api.reads.length).toBeGreaterThan(before);
  expect(api.writes).toEqual([]);
});

test('a global shortcut preserves task scope and typing and keeps the clicked interval through refresh and reload', async ({ page }) => {
  const { queue, rows, button, api } = await openQueue(page, '&taskid=' + requests[42].pid);
  const query = queue.getByLabel('任务名称或 ID');
  await query.fill('尚未提交');
  await button('筛选等待超时').press('Enter');
  await expect(queue.locator('.queue-context')).toContainText('上方为全局统计');
  await expect(queue.locator('.queue-context')).toContainText('共 1 条');
  await expect(queue.locator('.draft-hint')).toBeVisible();
  await expect(query).toHaveValue('尚未提交');
  await expect(page).toHaveURL(/window_end=/);
  expect(api.reads.at(-1)).toMatchObject({ pid: requests[42].pid, status: 'expired', window_end: asOf });
  expect(api.reads.at(-1)).not.toHaveProperty('query');
  api.asOf = '2026-12-09 14:15:00';
  await button('移除任务 ID 筛选').click();
  await expect(rows).toHaveCount(2);
  await button('刷新队列').click();
  await expect(button('刷新队列')).toBeEnabled();
  expect(api.reads.at(-1).window_end).toBe(asOf);
  await page.reload();
  await expect(rows).toHaveCount(2);
  expect(api.reads.at(-1).window_end).toBe(asOf);
  await queue.getByLabel('请求状态').selectOption('pending');
  await button('查询').click();
  await expect(rows).toHaveCount(25);
  expect(api.reads.at(-1)).not.toHaveProperty('window_end');
  expect(api.writes).toEqual([]);
});

test('polling keeps a keyboard investigation on its request until collapse or an explicit refresh', async ({ page }) => {
  await page.clock.install();
  const { queue, rows, button, api } = await openQueue(page);
  const expand = rows.first().getByRole('button', { name: '关联排查' });
  await expand.press('Enter');
  const history = rows.first().getByRole('button', { name: '执行记录' });
  await history.focus();
  api.requests = requests.slice(1);
  await page.clock.fastForward(5001);
  await expect(button('有更新，刷新')).toBeVisible();
  await expect(history).toBeFocused();
  await expect(rows.first()).toHaveAttribute('data-request', requests[0].id);
  await history.press('Escape');
  await expect(expand).toBeFocused();
  const input = queue.getByLabel('任务名称或 ID');
  await input.fill('临时草稿');
  await page.clock.fastForward(5001);
  await expect(rows.first()).toHaveAttribute('data-request', requests[1].id);
  await expect(input).toBeFocused();
  await expect(input).toHaveValue('临时草稿');
  await expect(button('刷新队列')).toBeVisible();
  expect(api.writes).toEqual([]);
});
