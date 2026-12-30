import { expect, test } from '@playwright/test';

const reply = data => ({ json: { code: 20000, data } });
const sample = (id, fields = {}) => ({
  id, name: id, group_name: '验收示例', schedule_configured: true, schedule_enabled: true,
  state: 'true', max_instances: 2, running_instances: 0, next_run_time: '2026-12-20 15:20:00',
  last_status: 0, ...fields,
});
const tasks = [
  sample('acceptance__slow', { name: '每日销售汇总', tags: ['日报', '数据仓库', '华南', '合并'] }),
  sample('job-2', { name: '订单增量同步', last_status: -9, pending: true, running_instances: 1, tags: ['订单'] }),
  sample('job-3', { name: '月末结算', state: 'pause', last_status: -1, next_run_time: '' }),
  sample('job-4', { name: '归档检查', state: 'invalid', config_error: '配置文件缺失', last_status: null, next_run_time: '' }),
  sample('job-5', { name: '导入历史快照', schedule_configured: false, state: 'false', next_run_time: '' }),
];
async function login(page, user = 'admin', hash = 'tasks') {
  await page.goto('/#' + hash);
  await page.getByLabel('用户名', { exact: true }).fill(user);
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await expect(page.locator('.app-shell')).toBeVisible();
}
async function mockTasks(page, rows = tasks) {
  const queries = [];
  await page.route('**/api/taskinfo/state?*', route => {
    const query = new URL(route.request().url()).searchParams;
    queries.push(query);
    const ids = query.getAll('ids[]');
    const size = Number(query.get('pagesize'));
    const offset = (Number(query.get('currentPage')) - 1) * size;
    const matched = rows.filter(row => (!ids.length || ids.includes(row.id))
      && (!query.get('tag') || row.tags?.includes(query.get('tag')))
      && (!query.get('taskname') || row.name.includes(query.get('taskname')))
      && (query.get('status') !== 'paused' || row.state === 'pause')
      && (query.get('status') !== 'streak' || row.failed_times >= 2)
      && (query.get('status') !== 'enabled' || row.state === 'true'));
    return route.fulfill(reply({ items: matched.slice(offset, offset + size), total: matched.length }));
  });
  return queries;
}
const view = (page, label) => page.getByRole('group', { name: '任务视图' }).getByRole('button', { name: label, exact: true });
const status = page => page.getByLabel('任务状态', { exact: true });
const fits = page => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);

test('quick filters preserve drafts and named filters restore the applied query', async ({ page }) => {
  const queries = await mockTasks(page, [...tasks, sample('job-6', { failed_times: 3, last_status: 1 })]);
  await login(page);
  const quick = page.getByRole('group', { name: '快捷筛选' });
  const search = page.locator('#taskname');
  await search.fill('结算');
  await quick.getByText('连续失败').click();
  await expect(page.locator('.task-table .latest .streak')).toHaveText('连败 3 次');
  await expect(search).toHaveValue('结算');
  await quick.getByText('已暂停').click();
  await search.press('Enter');
  await expect(page.locator('.task-row-id')).toHaveText('job-3');
  await page.getByRole('button', { name: '常用筛选' }).click();
  await page.getByLabel('筛选名称').fill('暂停的结算任务');
  await page.getByRole('button', { name: '保存当前筛选' }).click();
  await quick.getByText('全部任务').click();
  await expect(page.locator('.task-row-id')).toHaveCount(6);
  await page.reload();
  await expect(page.getByRole('button', { name: /常用筛选/ })).toHaveAttribute('aria-expanded', 'true');
  await page.getByRole('button', { name: '暂停的结算任务', exact: true }).click();
  await expect(page.locator('.task-row-id')).toHaveText('job-3');
  expect(Object.fromEntries(queries.at(-1))).toMatchObject({ status: 'paused', taskname: '结算', currentPage: '1' });
  await page.getByRole('button', { name: '删除筛选 暂停的结算任务' }).click();
  await expect(page.locator('.saved-list')).toHaveCount(0);
});

test('visible run strips open exact archive records and can be turned off', async ({ page }) => {
  await mockTasks(page);
  const requests = [];
  const end = '2026-12-16 09:00:02.234567';
  await page.route('**/api/taskinfo/matrix-recent?**', route => {
    const ids = new URL(route.request().url()).searchParams.getAll('ids[]');
    requests.push(ids);
    return route.fulfill(reply({ tasks: ids.map(pid => ({ pid, records: pid !== tasks[0].id ? [] :
      ['failed', 'timed_out', 'success'].map((status, i) => ({
        pid, run_id: 'archived-' + i, status, start_time: '2026-12-16 09:00:00',
        end_time: '2026-12-16 09:00:02', query_end: end,
      })) })) }));
  });
  await page.route('**/api/taskinfo/taskLogDetail?**', route => route.fulfill(reply('归档正文')));
  await login(page);
  const strip = page.locator('.run-strip').first();
  const cells = strip.getByRole('button');
  await expect(cells).toHaveCount(3);
  expect(requests).toEqual([tasks.map(row => row.id)]);
  await expect(cells.last()).toHaveClass('danger');
  await cells.last().hover();
  const tip = page.getByRole('tooltip');
  await expect(tip).toContainText('脚本失败');
  await expect(tip).toContainText('耗时 2.0 秒');
  await cells.last().focus();
  await page.keyboard.press('ArrowLeft');
  await expect(tip).toContainText('超时或资源终止');
  const log = page.waitForRequest('**/api/taskinfo/taskLogDetail?**');
  await page.keyboard.press('Enter');
  expect(Object.fromEntries(new URL((await log).url()).searchParams)).toMatchObject({
    pid: tasks[0].id, id: 'archived-1', end_time: end,
  });
  await expect(page.getByRole('dialog').getByLabel('执行日志', { exact: true })).toHaveText('归档正文');
  await page.keyboard.press('Escape');
  await expect(cells.nth(1)).toBeFocused();
  await page.getByText('显示列', { exact: true }).click();
  await page.getByLabel('最近 10 次执行', { exact: true }).uncheck();
  await page.reload();
  await expect(page.locator('.task-row-id')).toHaveCount(5);
  await expect(page.locator('.run-strip')).toHaveCount(0);
  expect(requests).toHaveLength(1);
});

test('a failed history read leaves the latest result and task controls usable', async ({ page }) => {
  await mockTasks(page);
  await page.route('**/api/taskinfo/matrix-recent?**', route => route.abort());
  await login(page);
  const row = page.locator('.task-table tbody tr').first();
  await expect(row.locator('.run-strip')).toHaveText('历史暂不可用');
  await expect(row.locator('.latest')).toHaveText('成功');
  await expect(row.getByRole('button', { name: '手动执行' })).toBeEnabled();
  await row.locator('.task-name-link').click();
  await expect(page.locator('.task-workbench')).toBeVisible();
});

test('instant filters and removable conditions leave unsubmitted text alone', async ({ page }) => {
  const queries = await mockTasks(page);
  await login(page);
  const rows = page.locator('.task-table tbody tr');
  await expect(rows).toHaveCount(5);
  await page.keyboard.press('/');
  const name = page.locator('#taskname');
  await expect(name).toBeFocused();
  await name.fill('销售');
  await expect(page.getByText(/有未应用的输入/)).toBeVisible();
  await status(page).selectOption('enabled');
  await expect(rows).toHaveCount(2);
  expect(queries.at(-1).get('taskname') || '').toBe('');
  await page.getByRole('button', { name: '按标签筛选 日报' }).click();
  await expect(rows).toHaveCount(1);
  expect(queries.at(-1).get('tag')).toBe('日报');
  await expect(name).toHaveValue('销售');
  await name.press('Enter');
  await expect(page.getByText(/有未应用的输入/)).toHaveCount(0);
  await name.fill('增量');
  await page.getByRole('button', { name: /移除筛选 名称/ }).click();
  await expect(name).toHaveValue('增量');
  await page.getByRole('button', { name: /移除筛选 标签/ }).click();
  await expect(rows).toHaveCount(2);
  expect(queries.at(-1).get('status')).toBe('enabled');
  expect(queries.at(-1).get('taskname') || '').toBe('');
  await page.reload();
  await expect(status(page)).toHaveValue('enabled');
  await expect(name).toHaveValue('');
});

test('temporary overview links follow changed status and restore regular search', async ({ page }) => {
  await mockTasks(page);
  await login(page);
  await page.locator('#taskname').fill('结算');
  await page.locator('#taskname').press('Enter');
  await expect(page.locator('.task-table tbody tr')).toHaveCount(1);
  await page.goto('/#tasks?overview=failed');
  await expect(status(page)).toHaveValue('failed');
  await status(page).selectOption('enabled');
  await expect(page).toHaveURL(/overview=enabled/);
  await page.reload();
  await expect(status(page)).toHaveValue('enabled');
  await page.getByRole('button', { name: '恢复我的筛选' }).click();
  await expect(page).toHaveURL(/#tasks$/);
  await expect(page.locator('#taskname')).toHaveValue('结算');
  await expect(page.locator('.task-table')).toContainText('月末结算');
});

test('cards preserve the view, keep dependency recovery in details and expose pause only when enabled', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  await mockTasks(page);
  await page.addInitScript(() => {
    const key = 'wfs:task-table:v1:admin';
    if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify({ view: 'grid', density: 'compact' }));
  });
  await login(page);
  await expect(view(page, '列表')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.task-table')).toHaveClass(/compact/);
  const rows = page.locator('.task-table tbody tr');
  await expect(rows.first().locator('.task-actions > button')).toHaveText(['手动执行','暂停调度','更多']);
  await expect(rows.nth(1).locator('.task-actions > button')).toHaveText(['查看执行','暂停调度','更多']);
  await expect(rows.nth(2).locator('.task-actions > button')).toHaveText(['手动执行','更多']);
  await expect(rows.getByRole('button', { name:'重装依赖' })).toHaveCount(0);
  await view(page, '卡片').click();
  const cards = page.locator('.task-card');
  await expect(cards).toHaveCount(5);
  await expect(cards.nth(1).locator('.task-card-result')).toContainText('超时或资源终止');
  await expect(cards.nth(1).locator('.task-card-active')).toHaveText('1 / 2');
  await expect(cards.nth(3).locator('.task-card-error')).toHaveText('配置文件缺失');
  await expect(cards.first().locator('.task-card-tags')).toContainText('+1');
  await cards.first().locator('.task-card-favorite').click();
  await page.screenshot({ path: 'test-results/task-cards-desktop.png' });
  await page.reload();
  await expect(view(page, '卡片')).toHaveAttribute('aria-pressed', 'true');
  await expect(cards.first().locator('.task-card-favorite')).toHaveAttribute('aria-pressed', 'true');
  await page.getByLabel('仅看收藏', { exact: true }).check();
  await expect(cards).toHaveCount(1);
  await cards.first().locator('.task-card-favorite').click();
  await expect(page.getByText('还没有收藏任务')).toBeVisible();
  await page.getByRole('button', { name: '退出仅看收藏' }).click();
  await cards.first().locator('.task-name-link').click();
  await expect(page.getByRole('dialog', { name: /任务详情/ })).toBeVisible();
  await page.keyboard.press('Escape');
  const actions = cards.first().locator('.task-actions');
  await expect(actions.getByRole('button')).toHaveText(['手动执行', '暂停调度', '更多']);
  await expect(cards.nth(2).getByRole('button',{name:'暂停调度'})).toHaveCount(0);
  await expect(cards.getByRole('button',{name:'重装依赖'})).toHaveCount(0);
  await actions.getByRole('button', { name:'更多' }).click();
  await expect(page.getByLabel('任务更多操作').getByRole('button', {name:/暂停调度|启用调度/})).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(cards).toHaveCount(5);
});

test('page selection skips blocked tasks, retains other pages, and keeps only batch failures', async ({ page }) => {
  const rows = tasks.concat(Array.from({ length: 6 }, (_, i) => sample('other-' + i)));
  await mockTasks(page, rows);
  const calls = [];
  await page.route('**/api/taskinfo/batch', route => {
    const payload = route.request().postDataJSON();
    calls.push(payload);
    const { ids, action } = payload;
    return route.fulfill(reply(payload.preview
      ? { action, preview: ids.map(pid => ({ pid, name: pid, version: 17, enabled: true, active: 0 })) }
      : { results: ids.map(pid => ({ pid, ok: pid !== 'other-5', message: '示例失败原因' })) }));
  });
  await login(page);
  const all = page.getByRole('checkbox', { name: '全选本页可调度任务' });
  const choose = id => page.getByRole('checkbox', { name: '选择任务 ' + id, exact: true });
  await expect(choose('job-4')).toBeDisabled();
  await expect(choose('job-5')).toBeDisabled();
  await choose('job-2').check();
  await expect(all).toHaveJSProperty('indeterminate', true);
  await all.check();
  await expect(page.locator('.selection-count')).toContainText('已选 8 项');
  await page.getByRole('button', { name: '下一页', exact: true }).click();
  await expect(choose('other-5')).toBeVisible();
  await all.check();
  await expect(page.locator('.selection-count')).toContainText('已选 9 项 · 其他页 8 项');
  await all.uncheck();
  await expect(page.locator('.selection-count')).toContainText('已选 8 项 · 其他页 8 项');
  await all.check();
  await page.getByRole('button', { name: '批量暂停调度' }).click();
  const confirm = page.locator('.confirm-modal');
  await expect(confirm).toContainText('正在执行的实例继续运行');
  expect(calls).toHaveLength(1);
  expect(calls[0].ids).not.toContain('job-4');
  expect(calls[0].ids).not.toContain('job-5');
  await confirm.getByRole('button', { name: '暂停调度', exact: true }).click();
  await expect(page.locator('.batch-failures')).toContainText('示例失败原因');
  expect(calls[1].versions).toEqual(Object.fromEntries(calls[0].ids.map(id => [id, 17])));
  await expect(choose('other-5')).toBeChecked();
  await expect(page.locator('.selection-count')).toHaveText('已选 1 项');
  await page.getByRole('button', { name: '取消选择' }).click();
  await expect(page.locator('.batch-failures')).toHaveCount(0);
});

test('long labels fit on small screens and read-only cards have no mutation controls', async ({ page }) => {
  const text = '超长任务标识'.repeat(18);
  await mockTasks(page, [sample(text, { name: text, tags: [text], group_name: text, config_error: text })]);
  await page.setViewportSize({ width: 360, height: 840 });
  await login(page, 'browser-viewer');
  await expect(page.locator('.task-table')).toBeVisible();
  await expect(page.locator('.task-table input')).toHaveCount(0);
  await expect(page.getByRole('button', { name:'重装依赖' })).toHaveCount(0);
  await view(page, '卡片').click();
  const card = page.locator('.task-card');
  await expect(card).toBeVisible();
  await expect(card.getByRole('button', { name: /手动执行|配置|强停|重装依赖/ })).toHaveCount(0);
  for (const width of [320, 360, 600, 768, 1024]) {
    await page.setViewportSize({ width, height: 860 });
    expect(await fits(page)).toBe(true);
    expect(await card.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  }
});

test('maintainers can only select authorized schedules and phone controls stay in bounds', async ({ page }) => {
  await mockTasks(page, tasks.map((row, index) => ({ ...row, permissions: index === 1 ? ['run'] : ['schedule', 'run'] })));
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page, 'browser-maintainer');
  await expect(page.locator('.task-table')).toBeVisible();
  await expect(page.getByRole('button', { name:'重装依赖' })).toHaveCount(0);
  await expect(page.locator('.task-table tbody tr').nth(1).getByRole('button',{name:'暂停调度'})).toHaveCount(0);
  const all = page.getByRole('checkbox', { name: '全选本页可调度任务' });
  await expect(page.getByRole('checkbox', { name: '选择任务 job-2' })).toBeDisabled();
  await page.screenshot({ path: 'test-results/tasks-phone.png' });
  await all.check();
  await expect(page.locator('.selection-count')).toContainText('已选 2 项');
  await expect(page.getByRole('checkbox', { name: '选择任务 job-2' })).not.toBeChecked();
  await page.getByRole('button', { name: '取消选择' }).click();
  await view(page, '卡片').click();
  await page.screenshot({ path: 'test-results/task-cards-phone.png' });
  for (const width of [320, 360, 390, 600, 601, 761, 980, 981, 1140, 1280]) {
    await page.setViewportSize({ width, height: 880 });
    expect(await fits(page), String(width)).toBe(true);
    const contained = await page.locator('.task-card').evaluateAll(cards => cards.every(card => {
      const rect = card.getBoundingClientRect();
      return [...card.querySelectorAll('button')].every(button => {
        const box = button.getBoundingClientRect();
        return box.x >= rect.x && box.right <= rect.right + 1;
      });
    }));
    expect(contained, String(width)).toBe(true);
  }
});
