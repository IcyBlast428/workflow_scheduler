import {test,expect} from '@playwright/test';
import {detailTab, openTaskDetailMore} from './navigation-helpers.js';
async function login(page,hash='tasks',username='admin'){
 await page.goto('/#'+hash);await page.getByLabel('用户名',{exact:true}).fill(username);await page.getByLabel('密码',{exact:true}).fill('browser-test-password');await page.getByRole('button',{name:'登录',exact:true}).click();await expect(page.locator('.app-shell')).toBeVisible();
}
const slow=page=>page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'});

test('task grid keeps card content in bounds and batch controls in list view', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  const longName = '一段会自动换行且显示不全时保留完整提示的任务名称 WorkflowSchedulerGridLayout';
  const items = Array.from({ length: 11 }, (_, index) => ({
    id: `view-demo-${index}`,
    name: index === 0 ? longName : `网格示例 ${index}`,
    tags: index === 0 ? ['批处理', '日常'] : [],
    schedule_configured: true,
    schedule_enabled: index === 1 || index === 3,
    state: ['false', 'true', 'invalid', 'pause'][index % 4],
    last_status: [0, 1, null, -10001][index % 4],
    next_run_time: index === 1 ? '2026-11-30 18:30:00' : '',
  }));
  await page.route('**/api/taskinfo/state?*', route => {
    const query = new URL(route.request().url()).searchParams;
    const start = (Number(query.get('currentPage') || 1) - 1) * 10;
    return route.fulfill({ json: { code: 20000, data: { items: items.slice(start, start + 10), total: items.length } } });
  });
  await login(page);
  const view = page.getByRole('group', { name: '任务视图' });
  const density = page.getByRole('switch', { name: '任务列表密度 · 紧凑模式' });
  await density.click();
  const selected = page.getByRole('checkbox', { name: '选择任务 view-demo-0', exact: true });
  await selected.check();
  const batchToolbar = page.locator('.batch-toolbar');
  await expect(batchToolbar).toBeVisible();
  await view.getByRole('button', { name: '网格', exact: true }).click();
  const grid = page.locator('.task-grid');
  const cards = grid.locator('.task-grid-item');
  await expect(cards).toHaveCount(10);
  await expect(page.locator('.list-settings')).toHaveCount(0);
  await expect(grid.getByRole('checkbox')).toHaveCount(0);
  await expect(batchToolbar).toHaveCount(0);
  for (const [index, resultTone, scheduleTone, scheduleLabel, resultLabel] of [
    [0, 'success', 'warning', '未启用', '成功'],
    [1, 'danger', 'success', '调度已启用', '失败（1）'],
    [2, 'info', 'danger', '配置错误', '暂无记录'],
    [3, 'info', 'warning', '已暂停', '已跳过'],
  ]) {
    const card = cards.nth(index);
    await expect(card).toHaveAttribute('data-result', resultTone);
    await expect(card).toHaveAttribute('data-schedule-tone', scheduleTone);
    await expect(card).toHaveAttribute('title', `调度状态：${scheduleLabel}\n最近结果：${resultLabel}`);
  }
  await expect(grid.locator('.task-grid-result')).toHaveCount(0);
  await expect(grid.locator('.task-grid-state')).toHaveCount(0);
  await expect(cards.first()).not.toHaveCSS('--task-schedule-accent', 'transparent');
  await expect(cards.nth(1)).toHaveCSS('--task-schedule-accent', 'transparent');
  await expect(cards.first().locator('.task-grid-time')).toBeEmpty();
  await expect(cards.nth(1).locator('.task-grid-time > time')).toHaveText('2026-11-30 18:30:00');
  await expect(cards.first().locator('.task-name-link')).toHaveAttribute('title', longName);
  await expect(cards.first().getByRole('button', { name: '手动执行', exact: true })).toBeVisible();
  await expect(cards.nth(1).getByRole('button', { name: '手动执行', exact: true })).toBeVisible();
  await expect(cards.nth(1).getByRole('button', { name: '查看异常', exact: true })).toHaveCount(0);
  await expect(cards.nth(2).getByRole('button', { name: '详情', exact: true })).toHaveCount(0);
  await cards.first().getByRole('button', { name: '更多', exact: true }).click();
  const menu = page.getByLabel('任务更多操作');
  await expect(menu.getByRole('button', { name: '配置', exact: true })).toBeVisible();
  await expect(menu.getByRole('button', { name: '最新输出', exact: true })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(menu).toBeHidden();
  const checkSquare = async () => {
    const { x, y, width, height } = await cards.first().boundingBox();
    expect(Math.abs(width - height)).toBeLessThanOrEqual(1);
    expect(width).toBeCloseTo(120, 0);
    for (const button of await cards.first().locator('.task-actions > button').all()) {
      const bounds = await button.boundingBox();
      expect(bounds.x).toBeGreaterThan(x);
      expect(bounds.x + bounds.width).toBeLessThan(x + width);
      expect(bounds.y + bounds.height).toBeLessThan(y + height);
    }
  };
  const checkContent = async () => {
    const card = cards.first();
    const bounds = await card.boundingBox();
    const time = await card.locator('.task-grid-time').boundingBox();
    const name = await card.locator('.task-grid-name').boundingBox();
    const actions = await card.locator('.task-actions').boundingBox();
    expect(time.height).toBe(14);
    expect(time.x - bounds.x).toBeGreaterThanOrEqual(9);
    expect(name.x).toBe(time.x);
    expect(name.y).toBeGreaterThanOrEqual(time.y + time.height);
    expect(name.height).toBe(32);
    expect(name.width).toBeLessThanOrEqual(time.width);
    expect(name.y + name.height).toBeLessThan(actions.y);
  };
  await checkSquare();
  await checkContent();
  await page.getByRole('button', { name: '下一页', exact: true }).click();
  await expect(cards).toHaveCount(1);
  await checkSquare();
  await expect(batchToolbar).toHaveCount(0);
  await view.getByRole('button', { name: '列表', exact: true }).click();
  await expect(page.locator('.task-table')).toContainText('网格示例 10');
  await expect(batchToolbar.locator('.selection-count')).toContainText('其他页 1 项');
  await page.getByRole('button', { name: '上一页', exact: true }).click();
  await expect(selected).toBeChecked();
  await expect(page.locator('.task-table')).toHaveClass(/compact/);

  await view.getByRole('button', { name: '网格', exact: true }).click();
  await page.reload();
  await expect(view.getByRole('button', { name: '网格', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(cards).toHaveCount(10);
  await page.setViewportSize({ width: 390, height: 844 });
  await checkSquare();
  await checkContent();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});

test('phone task list shows a full task before scrolling and reveals operational warnings', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  let maintenance = false;
  await page.route('**/api/admin/admission', route => route.fulfill({
    json: { code: 20000, data: { enabled: maintenance, revision: 1, active: [], reserved: 0 } },
  }));
  let gitlabError = '';
  await page.route('**/api/taskinfo/packages/gitlab', route => route.fulfill({
    json: { code: 20000, data: { enabled: Boolean(gitlabError), items: [], error: gitlabError } },
  }));
  await login(page);
  const firstTask = page.locator('.task-table tbody tr').first();
  await expect(firstTask).toBeVisible();
  const firstTaskBounds = await firstTask.boundingBox();
  expect(firstTaskBounds.y + firstTaskBounds.height).toBeLessThan(844);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  await expect(page.getByLabel('任务状态', { exact: true })).toBeVisible();
  await expect(page.getByLabel('任务列表摘要')).toHaveCount(0);
  await expect(page.getByLabel('标签', { exact: true })).toBeHidden();
  await page.getByRole('button', { name: '更多筛选', exact: true }).click();
  await expect(page.getByLabel('标签', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '更多筛选', exact: true }).click();
  const services = page.locator('.topbar').getByLabel('执行维护模式');
  const trigger = services.getByRole('button', {name:'维护操作', exact:true});
  await expect(trigger).toBeVisible();
  await trigger.click();
  const controls = services.locator('.maintenance-panel');
  await expect(controls).toContainText('执行接收正常');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  await services.getByRole('button', {name:'收起维护', exact:true}).click();
  await expect(controls).toBeHidden();
  const settings = page.locator('.list-settings');
  await expect(page.getByRole('switch', { name: '任务列表密度 · 紧凑模式' })).toBeHidden();
  await settings.locator(':scope > summary').click();
  await expect(page.getByRole('switch', { name: '任务列表密度 · 紧凑模式' })).toBeVisible();
  await settings.getByText('显示列', { exact: true }).click();
  await expect(settings.getByLabel('组名', { exact: true })).toBeVisible();
  await settings.locator(':scope > summary').click();
  maintenance = true;
  gitlabError = '示例检查失败';
  await page.reload();
  await expect(services.getByRole('status')).toHaveText('维护模式：暂停启动新执行');
  await expect(page.getByRole('button', { name: '查看连接与检查状态', exact: true })).toHaveCount(0);
  await page.goto('/#gitlab');
  await expect(page.getByRole('region', { name: '待审查任务', exact: true }).getByRole('alert')).toContainText(gitlabError);
});

test('account drafts are protected when leaving the page or replacing the account', async ({ page }) => {
  await login(page);
  const accountsHash = '#admin?section=accounts';
  await page.evaluate(hash => { location.hash = hash; }, accountsHash);
  const name = page.locator('#account-name');
  const confirmation = page.locator('.confirm-modal');
  const tasks = page.getByRole('button', { name: '任务列表', exact: true });
  await name.fill('unsaved-account');
  await tasks.click();
  await confirmation.getByRole('button', { name: '继续编辑', exact: true }).click();
  await expect(name).toHaveValue('unsaved-account');
  await page.goBack();
  await confirmation.getByRole('button', { name: '继续编辑', exact: true }).click();
  await expect(page).toHaveURL(/#admin\?section=accounts$/);
  await expect(name).toBeVisible();
  await expect(name).toHaveValue('unsaved-account');
  const edit = page.getByRole('row').filter({ hasText: 'browser-viewer' })
    .getByRole('button', { name: '编辑', exact: true });
  await edit.click();
  await confirmation.getByRole('button', { name: '继续编辑', exact: true }).click();
  await expect(name).toHaveValue('unsaved-account');
  await edit.click();
  await confirmation.getByRole('button', { name: '放弃修改', exact: true }).click();
  await expect(name).toHaveValue('browser-viewer');
  await name.fill('second-unsaved-account');
  await tasks.click();
  await confirmation.getByRole('button', { name: '放弃修改并离开', exact: true }).click();
  await expect(page).toHaveURL(/#tasks$/);
  await page.evaluate(hash => { location.hash = hash; }, accountsHash);
  await expect(name).toHaveValue('');
});

test('compact task list keeps toolbar and headings in place and remembers columns', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await login(page);
  const table = page.locator('.task-table');
  const firstName = table.locator('.task-name-link').first();
  const density = page.getByRole('switch', { name: '任务列表密度 · 紧凑模式' });
  const columns = page.getByText('显示列', { exact: true });
  const activity = page.locator('.column-options').getByLabel('活动实例 / 上限', { exact: true });
  const toolbar = page.locator('.list-control-lane');
  const tableFrame = page.locator('.task-table-wrap');
  const pagination = page.locator('.panel > .pagination');
  const expectNoTableGap = async () => {
    const controls = await toolbar.boundingBox();
    expect(Math.abs((await tableFrame.boundingBox()).y - (controls.y + controls.height))).toBeLessThan(1);
  };
  const listLayout = async () => Promise.all([
    toolbar,
    toolbar.getByRole('group', { name: '任务视图' }),
    density,
    columns,
    page.locator('.task-loading'),
    ...await table.locator('thead th:visible').all(),
  ].map(element => element.boundingBox()));
  await expect(table.locator('.task-row-id').first()).toBeVisible();
  await expectNoTableGap();
  await expect(table.locator('thead th:visible')).toHaveCount(5);
  const nameSize = await firstName.evaluate(element => getComputedStyle(element).fontSize);
  const standardHeight = (await table.locator('tbody tr').first().boundingBox()).height;
  const standardLayout = await listLayout();
  const paginationHeight = (await pagination.boundingBox()).height;

  await expect(density).toHaveText(/^\s*标准\s*紧凑\s*$/);
  await expect(density).toHaveAttribute('aria-checked', 'false');
  await density.press('Space');
  await expect(density).toHaveAttribute('aria-checked', 'true');
  await expect(firstName).toHaveCSS('font-size', nameSize);
  await expect(table.locator('.task-row-id')).toHaveCount(0);
  const compactHeight = (await table.locator('tbody tr').first().boundingBox()).height;
  expect(compactHeight).toBeLessThan(standardHeight);
  expect(compactHeight).toBeLessThanOrEqual(40);
  expect(await listLayout()).toEqual(standardLayout);
  expect((await pagination.boundingBox()).height).toBe(paginationHeight);
  await columns.click();
  await activity.check();
  await columns.click();
  await expect(table.getByRole('columnheader', { name: '活动实例 / 上限' })).toBeVisible();
  const before = await table.boundingBox();
  await table.getByRole('checkbox', { name: '选择任务 acceptance__slow', exact: true }).check();
  await expect(page.getByRole('button', { name: '批量暂停调度', exact: true })).toBeVisible();
  const after = await table.boundingBox();
  expect(Math.abs(before.y - after.y)).toBeLessThan(3);
  await page.getByRole('button', { name: '取消选择', exact: true }).click();

  await page.reload();
  await expect(table).toHaveClass(/compact/);
  await expect(density).toHaveAttribute('aria-checked', 'true');
  await expect(table.getByRole('columnheader', { name: '活动实例 / 上限' })).toBeVisible();
  await columns.click();
  await expect(activity).toBeChecked();
  await columns.click();
  await page.screenshot({ path: 'test-results/ui-task-list.png', fullPage: true });

  await page.setViewportSize({ width: 390, height: 844 });
  const firstCard = table.locator('.mobile-task-status').first();
  await expect(firstCard).toContainText(/活动 \d+ \/ \d+/);
  await expectNoTableGap();
  await expect(firstName).toHaveCSS('font-size', nameSize);
  await expect(table.locator('.task-row-id')).toHaveCount(0);
  await page.locator('.list-settings > summary').click();
  const mobileLayout = await listLayout();
  await density.getByText('标准', { exact: true }).click();
  await expect(density).toHaveAttribute('aria-checked', 'false');
  await expect(table.locator('.task-row-id').first()).toBeVisible();
  expect(await listLayout()).toEqual(mobileLayout);
  await columns.click();
  await activity.uncheck();
  await expect(firstCard).not.toContainText('活动');
  await page.reload();
  await expect(firstCard).not.toContainText('活动');
  await page.locator('.list-settings > summary').click();
  await expect(density).toHaveAttribute('aria-checked', 'false');
});
test('narrow batch actions keep task rows in place and are reachable by keyboard', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 });
  await login(page);
  const firstRow = page.locator('.task-table tbody tr').first();
  // The first fixture has no schedule. Keep measuring its position while selecting a configured task.
  await expect(firstRow.getByRole('checkbox')).toBeDisabled();
  const checkbox = slow(page).getByRole('checkbox');
  const settings = page.locator('.list-settings');
  const view = page.getByRole('group', { name: '任务视图' });
  const batch = page.getByRole('group', { name: '批量操作' });
  const cancel = batch.getByRole('button', { name: '取消选择' });
  const rowPosition = () => firstRow.evaluate(row =>
    row.getBoundingClientRect().top - row.closest('.panel').getBoundingClientRect().top);
  await expect(checkbox).toBeEnabled();

  for (const expanded of [false, true]) {
    if (expanded) await settings.locator(':scope > summary').click();
    await expect(settings).toHaveJSProperty('open', expanded);
    const originalTop = await rowPosition();
    await checkbox.press('Space');
    await expect(checkbox).toBeChecked();
    await expect(batch).toBeVisible();
    await expect(view).toBeHidden();
    await expect(settings).toBeHidden();
    expect(Math.abs(await rowPosition() - originalTop)).toBeLessThan(1);

    // The filter's next tab stop should be a batch action, including when settings were open.
    await page.getByLabel('仅看收藏').press('Tab');
    await expect(batch.getByRole('button', { name: '批量暂停调度' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(batch.getByRole('button', { name: '批量启用调度' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(cancel).toBeFocused();
    const bounds = await cancel.boundingBox();
    const strip = await batch.boundingBox();
    expect(bounds.x).toBeGreaterThanOrEqual(strip.x - 1);
    expect(bounds.x + bounds.width).toBeLessThanOrEqual(Math.min(strip.x + strip.width, 320) + 1);
    await cancel.press('Enter');
    await expect(checkbox).not.toBeChecked();
    await expect(view.getByRole('button', { name: '列表', exact: true })).toBeFocused();
    await expect(settings).toHaveJSProperty('open', expanded);
    expect(Math.abs(await rowPosition() - originalTop)).toBeLessThan(1);
  }
});

test('task detail keeps common tabs visible and restores deep links and unsaved edits',async({page})=>{
 await login(page);await slow(page).locator('.task-name-link').click();const dialog=page.locator('.task-workbench');
 await expect(dialog.getByRole('tab')).toHaveText(['说明与配置','执行与输出','查看代码']);
 await expect(dialog.getByRole('button',{name:'版本历史',exact:true})).toBeHidden();
 await detailTab(page,'查看代码');await expect(page).toHaveURL(/detail=source/);await expect(dialog.getByRole('tab',{name:'查看代码',exact:true})).toHaveAttribute('aria-selected','true');
 await page.reload();await expect(dialog.getByRole('tab',{name:'查看代码',exact:true})).toHaveAttribute('aria-selected','true');
 await detailTab(page,'说明与配置');await expect(page).toHaveURL(/detail=description/);await page.goBack();await expect(dialog.getByRole('tab',{name:'查看代码',exact:true})).toHaveAttribute('aria-selected','true');
 await detailTab(page,'DDL 与标签');await expect(page).toHaveURL(/detail=schema/);await dialog.getByLabel('DDL 内容',{exact:true}).fill('unsaved example');await detailTab(page,'说明与配置');await expect(page.locator('.confirm-modal')).toContainText('未保存');await page.getByRole('button',{name:'继续编辑',exact:true}).click();await expect(dialog.getByLabel('DDL 内容',{exact:true})).toHaveValue('unsaved example');await page.screenshot({path:'test-results/ui-task-workbench.png',fullPage:true});
});
test('recent matrix keeps 25 slots, newest results at the bottom and vertical names below them',async({page})=>{
 await page.setViewportSize({width:1440,height:1200});
 const records=Array.from({length:2},(_,i)=>({key:'r'+i,pid:'task-a',run_id:(''+i).repeat(32),status:i?'failed':'success',time:'2026-11-06 10:00:00'}));
 const longName='多层目录中的每日业务数据同步任务';
 await page.route('**/api/taskinfo/matrix-recent*',route=>route.fulfill({json:{code:20000,data:{limit:25,tasks:[{pid:'task-a',name:longName,group:'第一组',records},{pid:'task-b',name:'输出报告',group:'第一组',records:[]},{pid:'task-c',name:'不同组任务',group:'第二组',records}]}}}));await login(page,'matrix?tab=recent');
 const tasks=page.locator('.recent-task'),cells=tasks.first().locator('.recent-cell'),scroll=page.locator('.recent-scroll');
 await expect(tasks).toHaveCount(3);await expect(cells).toHaveCount(25);
 await expect(page.locator('.recent-ranks>span')).toHaveText(Array.from({length:25},(_,i)=>String(25-i)));
 await expect(tasks.first().locator('.recent-cell:disabled')).toHaveCount(23);
 await expect(cells.nth(22)).toBeDisabled();await expect(cells.nth(23)).toHaveClass(/failed/);await expect(cells.last()).toHaveClass(/success/);
 await expect(cells.last()).toHaveAttribute('aria-label',/最近第 1 次/);await expect(cells.nth(23)).toHaveAttribute('aria-label',/最近第 2 次/);
 await expect(tasks.nth(1).locator('.recent-cell:disabled')).toHaveCount(25);
 await expect(page.getByLabel('仅显示已有行')).toHaveCount(0);
 await expect(tasks.first().locator('.recent-task-name')).toHaveAttribute('title',longName+' · task-a');
 await expect.poll(()=>scroll.evaluate(el=>Math.abs(el.scrollHeight-el.clientHeight-el.scrollTop))).toBeLessThan(2);
 const names=await page.locator('.recent-task-name').evaluateAll(nodes=>nodes.map(n=>({x:n.getBoundingClientRect().x,y:n.getBoundingClientRect().y,position:getComputedStyle(n).position,writing:getComputedStyle(n.firstElementChild).writingMode,previous:n.previousElementSibling?.classList.contains('recent-cell')})));
 expect(names[1].x-names[0].x).toBe(42);expect(names[2].x-names[1].x).toBeGreaterThan(42);
 expect(names.every(n=>n.position==='sticky' && n.writing==='vertical-rl' && n.previous)).toBe(true);
 const glyphHeight=await tasks.first().locator('.recent-task-name span').evaluate(el=>{const range=document.createRange();range.setStart(el.firstChild,0);range.setEnd(el.firstChild,1);return range.getBoundingClientRect().height;});
 expect(glyphHeight).toBeGreaterThanOrEqual(10);
 const latest=await cells.last().boundingBox(),rank=await page.locator('.recent-ranks>span').last().boundingBox();
 expect(names[0].y).toBeGreaterThanOrEqual(latest.y+latest.height);expect(Math.abs(rank.y-latest.y)).toBeLessThan(1);
 await page.getByLabel('最近执行分类').selectOption('第二组');await expect(tasks).toHaveCount(1);await expect(tasks.locator('.recent-cell')).toHaveCount(25);
 await page.getByLabel('最近执行分类').selectOption('');
 await page.screenshot({path:'test-results/ui-recent-matrix.png',fullPage:true});
});
test('schedule explains ownership and shows edited values before saving',async({page})=>{
 await login(page);await slow(page).getByRole('button',{name:'更多',exact:true}).click();await page.locator('.action-menu').getByRole('button',{name:'配置',exact:true}).click();const dialog=page.locator('.schedule-modal');await expect(dialog.getByText('配置分工',{exact:true})).toHaveCount(0);await expect(dialog.locator('#main-file')).not.toBeVisible();await dialog.locator('#task-name').fill('新的展示名称');await expect(dialog.getByLabel('保存前变更摘要')).toContainText('新的展示名称');await expect(dialog.getByLabel('保存前变更摘要')).toContainText('任务名称');await dialog.locator('.entry-override summary').click();await expect(dialog.locator('#main-file')).toBeVisible();await page.screenshot({path:'test-results/ui-schedule-review.png',fullPage:true});
});
test('overview shows current resource usage and task counters on a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route('**/api/taskinfo/dashboard*', route => route.fulfill({ json: {
    code: 20000,
    data: {
      summary: { total: 9, pending: 2, failed_jobs: 1, invalid: 0 },
      cpu_timeline: { current: 37.25, current_memory: 51.6 },
    },
  } }));
  await page.route('**/api/taskinfo/attention', route => route.fulfill({ json: {
    code: 20000, data: { scheduler: { healthy: true }, issues: [] },
  } }));
  await login(page, 'dashboard');
  const resources = page.getByRole('region', { name: '资源使用' });
  await expect(resources.locator('dt')).toHaveText(['CPU', '内存']);
  await expect(resources.locator('dd')).toHaveText(['37.3%', '51.6%']);
  await expect(page.locator('.dashboard-summary .metric-card strong')).toHaveText(['9', '2', '1', '0']);
  await expect(page.getByRole('button', { name: '展开图表', exact: true })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});
test('viewer workbench on mobile exposes only permitted groups and no overflow',async({page})=>{
 await page.setViewportSize({width:390,height:844});await login(page,'tasks','browser-viewer');await slow(page).locator('.task-name-link').click();const dialog=page.locator('.task-workbench');await expect(dialog.getByRole('tab')).toHaveText(['说明与配置','执行记录']);await detailTab(page,'执行记录');await expect(dialog.getByRole('tab',{name:'执行记录',exact:true})).toHaveAttribute('aria-selected','true');const more=await openTaskDetailMore(page);await expect(more.getByRole('button')).toHaveText(['刷新详情']);await more.locator('summary').click();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);const bounds=await dialog.boundingBox();expect(bounds.y).toBeGreaterThanOrEqual(0);expect(bounds.y+bounds.height).toBeLessThanOrEqual(844);await page.screenshot({path:'test-results/ui-viewer-mobile.png'});
});
