import { test, expect } from '@playwright/test';

async function login(page, hash) {
  await page.goto('/#' + hash);
  await page.getByLabel('用户名', { exact: true }).fill('admin');
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await expect(page.locator('.app-shell')).toBeVisible();
}

const box = locator => locator.boundingBox();

test('execution history keeps a focused table on desktop and mobile', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('workflow_scheduler_theme', 'light'));
  const record = {
    id: 'acceptance__slow',
    logid: 'fixture-log',
    name: '执行记录示例',
    group_name: '验收组',
    folder_name: 'slow',
    state: '成功',
    times: '1',
    starttime: '2026-11-18 07:28:58.462213',
    datetime: '2026-11-18 07:28:59.769494',
  };
  let holdRefresh;
  await page.route('**/api/taskinfo/taskLogs*', async route => {
    await holdRefresh;
    await route.fulfill({ json: { code: 20000, data: { data: [record], total: 1 } } });
  });
  await page.route('**/api/taskinfo/taskLogDetail*', route => route.fulfill({
    json: { code: 20000, data: '执行详情验收' },
  }));
  await page.setViewportSize({ width: 1440, height: 900 });
  await login(page, 'taskLogs');

  const workspace = page.locator('.execution-records-pane');
  const panel = workspace.getByRole('region', { name: '执行记录', exact: true });
  const filters = panel.locator('.record-filters');
  const progress = panel.locator('.table-progress');
  const table = workspace.getByRole('table', { name: '执行记录' });
  const row = table.getByRole('row').filter({ hasText: record.name });
  const detail = row.getByRole('button', { name: '详情', exact: true });
  await expect(table.getByRole('columnheader')).toHaveText(['任务名称', '状态', '结束时间', '耗时', '操作']);
  await expect(row.getByRole('cell', { name: '2026-11-18 07:28:59', exact: true })).toBeVisible();
  await expect(row.getByRole('cell', { name: /^1(?: 秒)?$/ })).toBeVisible();
  await expect(workspace.getByText('显示列', { exact: true })).toHaveCount(0);
  await expect(detail).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await expect(panel).toHaveCSS('overflow', 'clip');
  const sidebarBox = await box(page.locator('.sidebar'));
  const topbarBox = await box(page.locator('.topbar'));
  const tabsBox = await box(page.locator('.matrix-workspace-tabs'));
  const recordsBox = await box(panel);
  expect(tabsBox.x - (sidebarBox.x + sidebarBox.width)).toBe(5);
  expect(tabsBox.y - (topbarBox.y + topbarBox.height)).toBe(5);
  expect(recordsBox.x).toBe(tabsBox.x);
  expect(recordsBox.y - (tabsBox.y + tabsBox.height)).toBe(6);
  await expect(panel).toHaveCSS('border-top-left-radius', '8px');
  await expect(filters.getByLabel('任务名称', { exact:true })).toHaveCSS('border-top-left-radius', '5px');
  const seam = async () => {
    const formBounds = await box(filters);
    return (await box(table)).y - (formBounds.y + formBounds.height);
  };
  expect(Math.abs(await seam())).toBeLessThan(1);
  let releaseRefresh;
  holdRefresh = new Promise(resolve => { releaseRefresh = resolve; });
  try {
    await filters.getByRole('button', { name: '搜索', exact: true }).click();
    await expect(progress).toHaveClass(/is-loading/);
    await expect(progress.getByRole('status')).toHaveText('正在更新执行记录…');
    const indicator = await box(progress.locator('.loading-bar'));
    expect(indicator.height).toBeGreaterThan(0);
    expect(Math.abs(indicator.y - (await box(table)).y)).toBeLessThan(1);
    expect(Math.abs(await seam())).toBeLessThan(1);
  } finally {
    releaseRefresh();
    holdRefresh = undefined;
  }
  await expect(progress).toHaveAttribute('aria-busy', 'false');

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(row.getByText('成功', { exact: true })).toBeVisible();
  await expect(row.getByText(/2026-11-18 07:28:59/)).toBeVisible();
  await expect(row).not.toContainText('.769494');
  await expect(row).not.toContainText('验收组');
  await expect(detail).toBeInViewport();
  expect(Math.abs(await seam())).toBeLessThan(1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  const detailRequest = page.waitForRequest(request => new URL(request.url()).pathname.endsWith('/taskLogDetail'));
  await detail.click();
  await expect(page.getByRole('dialog')).toContainText('执行详情验收');
  expect(new URL((await detailRequest).url()).searchParams.get('end_time')).toBe(record.datetime);
  await page.keyboard.press('Escape');
  await expect(detail).toBeFocused();
});

test('execution history keeps essential filters visible and supports archive searches', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const requests = [];
  page.on('request', request => requests.push(new URL(request.url()).pathname));
  await page.route('**/api/taskinfo/taskLogs?**', route => route.fulfill({
    json: { code: 20000, data: { data: [], total: 0 } },
  }));
  await login(page, 'taskLogs');
  const form = page.locator('.filter-grid.logs');
  const name = form.getByLabel('任务名称', { exact: true });
  const state = form.getByLabel('执行状态', { exact: true });
  const start = form.getByLabel('开始日期', { exact: true });
  const end = form.getByLabel('结束日期', { exact: true });
  const scope = form.getByLabel('查询范围', { exact: true });
  const taskId = form.getByLabel('任务编号', { exact: true });
  const search = form.getByRole('button', { name: '搜索', exact: true });
  const clear = form.getByRole('button', { name: '清空', exact: true });
  await expect(form).toBeVisible();
  await expect(scope).toBeHidden();
  await expect(taskId).toBeHidden();
  await expect(page.getByRole('group', { name: '快捷日期范围' })).toHaveCount(0);
  for (const width of [1440, 1024, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 1000 });
    for (const control of [name, state, start, end, search, clear]) {
      await expect(control).toBeVisible();
      const bounds = await box(control);
      expect(bounds.x).toBeGreaterThanOrEqual(0);
      expect(bounds.x + bounds.width).toBeLessThanOrEqual(width);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }

  await form.getByText('更多筛选', { exact: true }).click();
  await scope.selectOption('archive');
  await taskId.fill('acceptance__slow');
  await name.fill('验收');
  await state.selectOption('失败');
  await start.fill('2026-11-17');
  await end.fill('2026-11-18');
  const matchRequest = predicate => page.waitForRequest(request => {
    const url = new URL(request.url());
    return url.pathname === '/api/taskinfo/taskLogs' && predicate(url.searchParams);
  });
  const archiveRequest = matchRequest(params => params.get('scope') === 'archive');
  await search.click();
  const params = new URL((await archiveRequest).url()).searchParams;
  expect(params.get('taskid')).toBe('acceptance__slow');
  expect(params.get('taskname')).toBe('验收');
  expect(params.get('taskstate')).toBe('失败');
  expect(params.getAll('datetimeval[]')).toEqual(['2026-11-17', '2026-11-18']);
  await expect(page).toHaveURL(/scope=archive/);
  await expect(page.getByRole('group', { name: '当前筛选' })).toHaveCount(0);

  const onlineRequest = matchRequest(params => params.get('scope') === 'online' && !params.has('taskid'));
  await clear.click();
  const reset = new URL((await onlineRequest).url()).searchParams;
  expect(reset.has('taskname')).toBe(false);
  expect(reset.has('taskstate')).toBe(false);
  await expect(name).toBeEmpty();
  await expect(state).toHaveValue('');
  expect(requests).not.toContain('/api/taskinfo/taskids');
});

test('removing an applied log filter preserves drafts and the exact matrix interval', async ({ page }) => {
  const from = '2026-11-18 07:00:00.000001', to = '2026-11-18 07:59:59.999999';
  const queries = [];
  await page.route('**/api/taskinfo/taskLogs?**', route => {
    const params = new URL(route.request().url()).searchParams;
    queries.push(params);
    const first = params.get('currentPage') === '1';
    return route.fulfill({ json: { code: 20000, data: {
      data: [{ id: 'job', name: '原名称', state: '失败', datetime: '2026-11-18 07:30:00' }],
      has_more: first, next_cursor: first ? 'next' : '',
    } } });
  });
  await login(page, 'matrix?' + new URLSearchParams({
    tab: 'logs', taskid: 'job', taskname: '原名称', state: '失败', scope: 'all',
    start: '2026-11-18', end: '2026-11-18', from, to,
  }));
  const form = page.getByRole('search', { name: '筛选执行记录' });
  const name = form.getByLabel('任务名称', { exact: true });
  const state = form.getByLabel('执行状态');
  await page.getByRole('button', { name: '下一页', exact: true }).click();
  await expect.poll(() => queries.at(-1)?.get('cursor')).toBe('next');
  await name.fill('尚未提交');
  await state.selectOption('成功');
  await form.getByRole('button', { name: '移除筛选 名称 · 原名称' }).click();
  await expect.poll(() => queries.at(-1)?.has('taskname')).toBe(false);
  const query = queries.at(-1);
  expect(query.get('currentPage')).toBe('1');
  expect(query.has('cursor')).toBe(false);
  expect(query.get('taskstate')).toBe('失败');
  expect(query.get('taskid')).toBe('job');
  expect(query.get('scope')).toBe('all');
  expect(query.getAll('datetimeval[]')).toEqual([from, to]);
  const route = new URLSearchParams(new URL(page.url()).hash.split('?')[1]);
  expect(route.has('taskname')).toBe(false);
  expect(route.get('to')).toBe(to);
  await expect(name).toHaveValue('尚未提交');
  await expect(state).toHaveValue('成功');
  const reads = queries.length;
  await form.getByRole('button', { name: '撤销修改' }).click();
  await expect(name).toBeEmpty();
  await expect(state).toHaveValue('失败');
  await expect(form).not.toContainText('筛选条件尚未应用');
  expect(queries).toHaveLength(reads);
});

test('log date validation rejects reversed dates and includes the entire last day', async ({ page }) => {
  const ranges = [];
  await page.route('**/api/taskinfo/taskLogs?**', route => {
    ranges.push(new URL(route.request().url()).searchParams.getAll('datetimeval[]'));
    return route.fulfill({ json: { code: 20000, data: { data: [], total: 0 } } });
  });
  await login(page, 'taskLogs?scope=archive&start=2026-01-01&end=2026-01-02');
  const form = page.getByRole('search', { name: '筛选执行记录' });
  const end = form.getByLabel('结束日期');
  const search = form.getByRole('button', { name: '搜索', exact: true });
  await expect.poll(() => ranges.length).toBe(1);
  await end.fill('2025-12-31');
  await expect(form.getByRole('alert')).toContainText('结束日期不能早于开始日期');
  await expect(search).toBeDisabled();
  await end.fill('2026-04-04');
  await expect(form.getByRole('alert')).toContainText('93 天');
  await expect(search).toBeDisabled();
  await form.getByLabel('任务名称', { exact: true }).press('Enter');
  await end.fill('2026-04-03');
  await expect(form.getByRole('alert')).toHaveCount(0);
  await search.click();
  await expect.poll(() => ranges).toEqual([['2026-01-01', '2026-01-02'], ['2026-01-01', '2026-04-03']]);
});

test('platform settings loading feedback stays compact and preserves navigation position', async ({ page }) => {
  const requests = [];
  page.on('request', request => requests.push(new URL(request.url()).pathname));
  await login(page, 'admin?section=audit');
  const panel = page.locator('.admin-panel');
  const loading = panel.locator(':scope > .loading-status');
  const navigation = panel.getByRole('navigation', { name: '平台设置分组' });
  await expect(loading).toHaveAttribute('aria-busy', 'false');
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 1000 });
    const head = await box(panel);
    const before = await box(navigation);
    expect((await box(loading)).height).toBeLessThanOrEqual(4);
    expect(before.y - head.y).toBeLessThanOrEqual(24);
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    await page.route('**/api/admin/audit', async route => {
      await gate;
      await route.continue();
    });
    await panel.locator('.settings-heading').getByRole('button', { name: '刷新', exact: true }).click();
    await expect(loading).toHaveAttribute('aria-busy', 'true');
    await expect(loading.getByRole('status')).toHaveText('正在更新审计记录…');
    const during = await box(navigation);
    expect(Math.abs(during.y - before.y)).toBeLessThan(1);
    release();
    await expect(loading).toHaveAttribute('aria-busy', 'false');
    await page.unroute('**/api/admin/audit');
    const after = await box(navigation);
    expect(Math.abs(after.y - before.y)).toBeLessThan(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
  expect(requests).not.toContain('/api/admin/users');
  expect(requests).not.toContain('/api/admin/runtime');
  expect(requests).not.toContain('/api/admin/operational/policy/dispatch');
});
