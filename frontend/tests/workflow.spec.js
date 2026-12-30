import {detailTab, navigate} from './navigation-helpers.js';
import { test, expect } from '@playwright/test';

test('dialogs keep focus, protect unsaved edits and restore task deep links', async ({page}) => {
  await page.goto('/#tasks');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  const row = page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'});
  const more = row.getByRole('button',{name:'更多',exact:true});
  await more.click();
  await page.locator('.action-menu').getByRole('button',{name:'配置',exact:true}).click();
  const schedule = page.getByRole('dialog',{name:/任务配置/});
  await expect(schedule).toBeFocused();
  const save = schedule.getByRole('button',{name:'保存配置',exact:true});
  await expect(schedule).toContainText('尚未修改配置');
  const savedRule = (await schedule.getByLabel('策略类型').locator('option:checked').innerText()).trim();
  expect(savedRule).not.toBe('');
  await expect(save).toBeDisabled();
  await schedule.press('Shift+Tab');
  await expect(schedule.getByRole('button',{name:'取消',exact:true})).toBeFocused();
  await schedule.getByLabel('任务名称',{exact:true}).fill('未保存检查');
  await expect(save).toBeEnabled();
  await schedule.getByRole('button',{name:'取消',exact:true}).click();
  const confirm = page.getByRole('dialog',{name:'放弃未保存的配置？'});
  await expect(confirm).toBeVisible();
  await confirm.getByRole('button',{name:'继续编辑'}).click();
  await expect(schedule.getByLabel('任务名称',{exact:true})).toHaveValue('未保存检查');
  await expect(schedule.getByRole('button',{name:'取消',exact:true})).toBeFocused();
  await schedule.press('Escape');
  await confirm.getByRole('button',{name:'放弃修改'}).click();
  await expect(schedule).not.toBeVisible();
  await expect(more).toBeFocused();
  await expect(page.locator('.app-shell')).not.toHaveAttribute('inert','');
  await more.click();
  await page.getByLabel('任务更多操作').getByRole('button',{name:'配置',exact:true}).click();
  await expect(save).toBeDisabled();
  const taskName = schedule.getByLabel('任务名称', {exact:true});
  const originalName = await taskName.inputValue();
  await taskName.fill('编辑后撤销');
  await expect(save).toBeEnabled();
  await taskName.fill(originalName);
  await expect(save).toBeDisabled();
  await schedule.press('Escape');
  await expect(more).toBeFocused();
  await page.goto('/#tasks?pid=acceptance__slow&detail=schedule');
  const detail = page.locator('.task-workbench');
  await expect(page).toHaveURL(/detail=description/);
  await expect(detail.getByLabel('任务配置信息')).toContainText(savedRule);
  await expect(detail.getByRole('button', {name:'编辑调度配置', exact:true})).toBeVisible();
  await expect(page).toHaveURL(/pid=acceptance__slow/);
  await page.reload();
  await expect(detail).toBeVisible();
  await expect(detail.getByLabel('任务运行摘要')).toContainText('当前代码版本');
  await expect(detail.getByRole('tab',{name:'说明与配置',exact:true})).toHaveAttribute('aria-selected','true');
  await detailTab(page,'说明与配置');
  await detail.getByRole('tab',{name:'说明与配置',exact:true}).press('ArrowRight');
  await expect(detail.getByRole('tab',{name:'执行与输出',exact:true})).toHaveAttribute('aria-selected','true');
  await detail.press('Escape');
  await expect(detail).not.toBeVisible();
  await expect(page).not.toHaveURL(/pid=/);
});

test('a task without saved scheduling can submit its default configuration', async ({ page }) => {
  await page.goto('/#tasks');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  const row = page.locator('.task-table tbody tr').filter({hasText:'acceptance__outputs'});
  const more = row.getByRole('button', {name:'更多', exact:true});
  await expect(row.getByRole('button', {name:'配置调度', exact:true})).toHaveCount(0);
  await more.click();
  await page.getByLabel('任务更多操作').getByRole('button',{name:'配置',exact:true}).click();
  const schedule = page.getByRole('dialog', { name: /任务配置/ });
  await expect(schedule.getByText('可以保存当前默认配置。')).toBeVisible();
  await schedule.getByRole('button', { name: '保存配置', exact: true }).click();
  await expect(schedule).toBeHidden();
  await expect(page.getByText('任务配置已保存',{exact:true})).toBeVisible();
  await more.click();
  await page.getByLabel('任务更多操作').getByRole('button',{name:'配置',exact:true}).click();
  await expect(schedule.getByRole('button', { name: '保存配置', exact: true })).toBeDisabled();
  await expect(schedule.getByText('尚未修改配置。')).toBeVisible();
});

test('login, new-tab session, dismiss pause, execution logs and history', async ({ page, context }) => {
  await page.goto('/');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  await expect(page.locator('.app-shell')).toBeVisible();
  const other = await context.newPage();
  await other.goto('/#tasks');
  await expect(other.locator('.app-shell')).toBeVisible();
  await other.close();
  await page.goto('/#tasks');
  const row = page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'});
  await row.getByRole('button',{name:'更多',exact:true}).click();
  const menu = page.locator('.action-menu');
  await expect(menu.getByRole('button',{name:/启用调度|暂停调度/})).toHaveCount(0);
  await menu.getByRole('button',{name:'配置',exact:true}).click();
  const schedule = page.getByRole('dialog',{name:/任务配置/});
  await schedule.getByRole('checkbox',{name:/启用自动调度/}).check();
  await schedule.getByRole('button',{name:'保存配置',exact:true}).click();
  await expect(schedule).toBeHidden();
  await expect(row).toContainText('调度已启用');
  await row.getByRole('button',{name:'手动执行',exact:true}).click();
  await expect(page.locator('.execution-modal')).toBeVisible();
  await expect(page.locator('.execution-output')).toContainText('浏览器回归开始');
  await page.locator('.execution-modal').getByTitle('关闭').click();
  await row.getByRole('button',{name:'暂停调度',exact:true}).click();
  await expect(page.locator('.confirm-modal')).toBeVisible();
  await page.locator('.confirm-modal').getByTitle('关闭').click();
  await expect(row).toContainText('调度已启用');
  await row.getByRole('button',{name:'暂停调度',exact:true}).click();
  await page.locator('.confirm-modal').getByRole('button',{name:'仅暂停',exact:true}).click();
  await expect(row).toContainText('已暂停');
  await row.locator('.task-name-link').click();
  await detailTab(page,'执行与输出');
  await page.getByRole('button',{name:'查看执行',exact:true}).first().click();
  await expect(page.locator('.execution-output')).toContainText('浏览器回归完成',{timeout:20000});
  await expect(page.getByLabel('执行摘要')).toContainText('成功');
  await expect(page.getByRole('dialog')).toHaveCount(1);
  await page.locator('.task-detail-modal .embedded-workspace').getByTitle('关闭').click();
  await detailTab(page,'版本历史');
  await expect(page.getByRole('button',{name:'恢复此配置'}).first()).toBeVisible();
  await page.getByRole('button',{name:'恢复此配置'}).first().click();
  await expect(page.locator('.confirm-modal')).toBeVisible();
  await page.locator('.confirm-modal').getByRole('button',{name:'恢复配置',exact:true}).click();
  await expect(page.locator('.confirm-modal')).not.toBeVisible();
  await expect(page.getByText('配置已恢复',{exact:true})).toBeVisible();
});

test('the saved light theme applies before the bundle and mobile navigation stays usable', async ({ page }) => {
  await page.setViewportSize({width:390,height:844});
  await page.addInitScript(() => localStorage.setItem('workflow_scheduler_theme','light'));
  let releaseBundle;
  const bundleGate = new Promise(resolve => { releaseBundle = resolve; });
  await page.route('**/static/*.js',async route => {
    const response = await route.fetch(); await bundleGate; await route.fulfill({response});
  });
  try {
    await page.goto('/', {waitUntil:'commit'});
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await expect(page.locator('html')).toHaveCSS('color-scheme', 'light');
    await expect(page.getByRole('button', {name:'登录',exact:true})).toHaveCount(0);
  } finally {
    releaseBundle();
  }
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  await expect(page.locator('.app-shell')).toBeVisible();
  await expect(page.getByRole('button', {name:'亮色主题',exact:true})).toHaveAttribute('aria-pressed', 'true');
  await page.getByTitle('菜单').first().click();
  await page.getByRole('button',{name:'任务列表',exact:true}).click();
  await expect(page.locator('.task-table')).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(overflow).toBe(false);
});

test('theme switch updates sign-in, workspaces and code and survives reload', async ({page}) => {
  await page.goto('/admin/#dashboard');
  const root = page.locator('html');
  const toggle = page.getByRole('button', {name:'亮色主题',exact:true});
  const body = page.locator('body');
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await expect(root).toHaveAttribute('data-theme', 'dark');
  await expect(root).toHaveCSS('color-scheme', 'dark');
  const darkBackground = await body.evaluate(node => getComputedStyle(node).backgroundColor);

  await toggle.press('Space');
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  await expect(root).toHaveCSS('color-scheme', 'light');
  await expect(body).not.toHaveCSS('background-color', darkBackground);

  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button', {name:'登录',exact:true}).click();
  await expect(page.locator('.dashboard-summary')).toBeVisible();
  await expect(root).toHaveAttribute('data-theme', 'light');
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');

  await navigate(page, '任务列表');
  await page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'}).locator('.task-name-link').click();
  await detailTab(page, '查看代码');
  const dialog = page.locator('.task-detail-modal');
  const code = dialog.locator('.source-code');
  await expect(code).toContainText('print');
  const highlightedPrint = code.locator('.hljs-built_in').filter({hasText:'print'}).first();
  const lightSyntaxColor = await highlightedPrint.evaluate(node => getComputedStyle(node).color);
  const lightCodeBackground = await code.evaluate(node => getComputedStyle(node).backgroundColor);
  const lightDialogBackground = await dialog.evaluate(node => getComputedStyle(node).backgroundColor);

  await dialog.press('Escape');
  await toggle.click();
  await expect(root).toHaveAttribute('data-theme', 'dark');
  await expect(body).toHaveCSS('background-color', darkBackground);
  await page.reload();
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await expect(root).toHaveCSS('color-scheme', 'dark');
  expect(await page.evaluate(() => localStorage.getItem('workflow_scheduler_theme'))).toBe('dark');

  await page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'}).locator('.task-name-link').click();
  await detailTab(page, '查看代码');
  await expect(code).toContainText('print');
  await expect(highlightedPrint).not.toHaveCSS('color', lightSyntaxColor);
  await expect(code).not.toHaveCSS('background-color', lightCodeBackground);
  await expect(dialog).not.toHaveCSS('background-color', lightDialogBackground);
});

test('favorites persist and batch controls preview effects before applying', async ({page}) => {
  await page.goto('/#tasks');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  const row=page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'});
  await expect(row).toBeVisible();
  await row.getByRole('button',{name:'更多',exact:true}).click();
  await page.locator('.action-menu').getByRole('button',{name:'收藏任务 acceptance__slow',exact:true}).click();
  await page.getByLabel('仅看收藏').check();
  await page.reload();
  await expect(page.getByLabel('仅看收藏')).toBeChecked();
  await row.getByRole('button',{name:'更多',exact:true}).click();
  await expect(page.locator('.action-menu').getByRole('button',{name:'取消收藏任务 acceptance__slow',exact:true})).toBeVisible();
  await page.keyboard.press('Escape');
  for (const width of [1400, 761, 760, 601, 600, 390]) {
    await page.setViewportSize({width,height:900});
    // CSS can switch before Vue receives the media-query change. Measure the completed
    // layout so this assertion detects movement caused by selection alone.
    await expect(page.locator('details.list-settings')).toHaveJSProperty('open', width > 600);
    const position = () => row.evaluate(el => el.getBoundingClientRect().top + window.scrollY);
    const before = await position();
    await row.getByRole('checkbox',{name:'选择任务 acceptance__slow'}).check();
    await expect(page.getByRole('button',{name:'批量启用调度',exact:true})).toBeEnabled();
    expect(await position()).toBeCloseTo(before,0);
    await page.getByRole('button',{name:'取消选择',exact:true}).click();
    expect(await position()).toBeCloseTo(before,0);
  }
  await page.setViewportSize({width:1400,height:900});
  await row.getByRole('checkbox',{name:'选择任务 acceptance__slow'}).check();
  await page.getByRole('button',{name:'批量启用调度',exact:true}).click();
  await expect(page.locator('.confirm-modal')).toContainText('正在执行的实例继续运行');
  await page.locator('.confirm-modal').getByRole('button',{name:'启用调度',exact:true}).click();
  await expect(row).toContainText('调度已启用');
  // Live status can arrive before the batch response clears its previous selection.
  await expect(row.getByRole('checkbox',{name:'选择任务 acceptance__slow'})).toBeEnabled();
  await row.getByRole('checkbox',{name:'选择任务 acceptance__slow'}).check();
  await page.getByRole('button',{name:'批量暂停调度',exact:true}).click();
  await page.locator('.confirm-modal').getByRole('button',{name:'暂停调度',exact:true}).click();
  await expect(row).toContainText('已暂停');
});

test('matrix filters survive reload and historical mode pauses polling', async ({page}) => {
  await page.clock.install();
  await page.goto('/#matrix?tab=timeline');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  await expect(page.locator('.matrix-summary')).toBeVisible();
  await page.getByLabel('分类',{exact:true}).selectOption('acceptance');
  await page.getByLabel('时间',{exact:true}).selectOption('60');
  await page.getByLabel('仅看异常').check();
  await page.reload();
  await expect(page.getByLabel('仅看异常')).toBeChecked();
  await expect(page.getByLabel('时间',{exact:true})).toHaveValue('60');
  await expect(page.locator('.matrix-summary')).toBeVisible();
  let requests = 0;
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/taskinfo/matrix') requests++;
  });
  await expect.poll(async () => {
    await page.clock.fastForward(10001);
    return requests;
  }).toBeGreaterThan(0);
  await page.getByLabel('实时跟随今天').uncheck();
  await expect(page.locator('.matrix-summary')).toContainText('自动刷新已暂停');
  await expect(page.locator('#matrix-filters').getByRole('button',{name:'刷新',exact:true})).toBeEnabled();
  // The camera toolbar belongs to the 3D view; the default view can be 2D.
  await page.getByRole('combobox', { name:'矩阵视图' }).selectOption('3d');
  await expect(page.getByRole('button',{name:'恢复全景',exact:true})).toBeVisible();
  const pausedRequests = requests;
  await page.clock.fastForward(35000);
  await page.getByRole('button',{name:'恢复全景',exact:true}).click();
  const surface = page.locator('.matrix-surface');
  const darkBackground = await surface.evaluate(node => getComputedStyle(node).backgroundColor);
  await page.getByRole('button', {name:'亮色主题',exact:true}).click();
  await expect(surface).not.toHaveCSS('background-color', darkBackground);
  await expect(surface.locator('canvas')).toBeVisible();
  expect(requests).toBe(pausedRequests);
});

test('detail tabs retain code state and slow refresh keeps content and geometry', async ({page}) => {
  await page.goto('/#tasks');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  const row = page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'});
  await row.locator('.task-name-link').click();
  const dialog = page.locator('.task-detail-modal');
  await expect(dialog.getByRole('tab',{name:'查看代码',exact:true})).toBeEnabled();
  const initialBox = await dialog.boundingBox();
  let sourceRequests = 0;
  page.on('request',request => { if (request.url().includes('/api/taskinfo/source')) sourceRequests++; });
  await detailTab(page,'查看代码');
  const code = dialog.locator('.source-code');
  await expect(code).toContainText('print');
  const originalNode = await code.elementHandle();
  await dialog.getByLabel('自动换行').check();
  await dialog.getByLabel('搜索文件内容').fill('print');
  const requestsBeforeSwitch = sourceRequests;
  for (const name of ['执行与输出','版本历史','操作记录','说明与配置','查看代码']) {
    await detailTab(page,name);
    const box = await dialog.boundingBox();
    expect(box.y).toBe(initialBox.y);
    expect(box.height).toBe(initialBox.height);
  }
  expect(await originalNode.evaluate(node => node.isConnected)).toBe(true);
  expect(sourceRequests).toBe(requestsBeforeSwitch);
  await expect(dialog.getByLabel('自动换行')).toBeChecked();
  await expect(dialog.getByLabel('搜索文件内容')).toHaveValue('print');
  const originalContent = await code.innerText();
  let releaseFile;
  const fileGate = new Promise(resolve => { releaseFile = resolve; });
  await page.route('**/api/taskinfo/source?**',async route => {
    const response = await route.fetch();
    await fileGate;
    await route.fulfill({response});
  });
  await dialog.getByRole('button',{name:'刷新当前文件',exact:true}).click();
  await expect(dialog.locator('.source-preview')).toHaveAttribute('aria-busy','true');
  await expect(code).toHaveText(originalContent, {useInnerText:true});
  expect(await originalNode.evaluate(node => node.isConnected)).toBe(true);
  releaseFile();
  await expect(dialog.locator('.source-preview')).toHaveAttribute('aria-busy','false');
  await expect(dialog.getByLabel('搜索文件内容')).toHaveValue('print');
  await page.unroute('**/api/taskinfo/source?**');

  let releaseDetail;
  const detailGate = new Promise(resolve => { releaseDetail = resolve; });
  await page.route('**/api/taskinfo/detail?**',async route => {
    const response = await route.fetch(); await detailGate; await route.fulfill({response});
  });
  const toolbarBefore = await dialog.locator('.detail-toolbar').boundingBox();
  await page.locator('.task-workbench').getByRole('button',{name:'刷新详情',exact:true}).click();
  await expect(dialog.getByRole('button',{name:'刷新中…',exact:true})).toBeDisabled();
  await expect(dialog.locator('.task-detail-body > .loading-status')).toHaveClass(/is-loading/);
  expect(await dialog.locator('.detail-toolbar').boundingBox()).toEqual(toolbarBefore);
  await expect(code).toBeVisible();
  const feedback = await dialog.locator('.task-detail-body > .loading-status .loading-bar').boundingBox();
  expect(feedback.y - toolbarBefore.y - toolbarBefore.height).toBeLessThan(12);
  releaseDetail();
  await expect(dialog.getByRole('button',{name:'刷新详情',exact:true})).toBeEnabled();
  await page.reload();
  await expect(dialog.getByLabel('自动换行')).toBeChecked();
  await expect(dialog.getByLabel('搜索文件内容')).toHaveValue('');
});

test('source highlighting retains multi-line strings across pages and escapes HTML', async ({page}) => {
  const content = [...Array.from({length:198}, (_,index) => `# line ${index+1}`),
    'message = """first', 'middle', 'last"""', 'print(message)', '# <img src=x onerror=alert(1)>'].join('\n');
  await page.route('**/api/taskinfo/source?**', async route => {
    const response = await route.fetch();
    const payload = await response.json();
    payload.data.content = content;
    await route.fulfill({json:payload});
  });
  await page.goto('/#tasks');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  await page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'}).locator('.task-name-link').click();
  const dialog = page.locator('.task-detail-modal');
  await detailTab(page,'查看代码');
  const code = dialog.locator('.source-code');
  await expect(code.locator('.source-line').last().locator('.hljs-string')).toHaveText('middle');
  const refresh = dialog.locator('.source-files').getByRole('button',{name:'刷新文件',exact:true});
  const before = await refresh.boundingBox();
  await refresh.hover();
  await expect(refresh).toHaveCSS('transform','none');
  const after = await refresh.boundingBox();
  expect(after.y).toBe(before.y);
  const directory = await dialog.locator('.source-files').boundingBox();
  expect(after.y - directory.y).toBeGreaterThanOrEqual(5);
  await dialog.getByRole('button',{name:'下一页内容',exact:true}).click();
  await expect(code.locator('.source-line').first().locator('.hljs-string')).toHaveText('last"""');
  await expect(code.locator('.hljs-built_in')).toHaveText('print');
  await expect(code).toContainText('<img src=x onerror=alert(1)>');
  await expect(code.locator('img, script')).toHaveCount(0);
  await dialog.getByLabel('搜索文件内容').fill('middle');
  await expect(code.locator('.source-match .hljs-string')).toHaveText('middle');
});

test('account dropdown supports keyboard, outside dismissal and logout on mobile', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await page.goto('/');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  const trigger = page.getByRole('button',{name:'admin 账户菜单'});
  await expect(trigger).toBeVisible();
  const theme = page.getByRole('button', {name:'亮色主题',exact:true});
  await theme.click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await trigger.press('ArrowDown');
  const exit = page.getByRole('menuitem',{name:'退出登录'});
  await expect(page.getByRole('menuitem',{name:'平台设置',exact:true})).toBeFocused();
  await page.keyboard.press('End');
  await expect(exit).toBeFocused();
  await exit.press('Escape');
  await expect(trigger).toBeFocused();
  await expect(trigger).toHaveAttribute('aria-expanded','false');
  await trigger.click();
  await expect(exit).toBeVisible();
  const box = await page.locator('.user-dropdown').boundingBox();
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(390);
  await page.locator('.brand').click();
  await expect(exit).not.toBeVisible();
  await trigger.click();
  await exit.click();
  await expect(page.getByRole('button',{name:'登录',exact:true})).toBeVisible();
  await expect(theme).toHaveAttribute('aria-pressed', 'true');
});

test('failed list refresh retains rows and configuration reload keeps its form visible', async ({page}) => {
  await page.goto('/#tasks');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  const row = page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'});
  await expect(row).toBeVisible();
  await page.route('**/api/taskinfo/state?**',route => route.fulfill({status:503,json:{code:50000,message:'测试刷新暂时不可用'}}));
  await page.getByRole('button',{name:'搜索',exact:false}).click();
  await expect(page.locator('.error-state')).toContainText('测试刷新暂时不可用');
  await expect(row).toBeVisible();
  await page.unroute('**/api/taskinfo/state?**');
  await row.getByRole('button',{name:'更多',exact:true}).click();
  await page.locator('.action-menu').getByRole('button',{name:'配置',exact:true}).click();
  const dialog = page.locator('.schedule-modal');
  await expect(dialog.locator('.schedule-form')).toBeVisible();
  const input = dialog.getByLabel('任务名称',{exact:true});
  await input.fill('刷新保留检查');
  let releaseReload;
  const reloadGate = new Promise(resolve => { releaseReload = resolve; });
  await page.route('**/api/taskinfo/schedule**',async route => {
    if (route.request().method() === 'PUT') return route.fulfill({status:409,json:{code:50000,message:'测试配置冲突'}});
    if (route.request().method() === 'GET') {
      const response = await route.fetch(); await reloadGate; return route.fulfill({response});
    }
    await route.continue();
  });
  await dialog.getByRole('button',{name:'保存配置',exact:true}).click();
  await expect(dialog).toContainText('测试配置冲突');
  await dialog.getByRole('button',{name:'重新加载配置',exact:true}).click();
  await page.getByRole('button',{name:'放弃修改并重新加载',exact:true}).click();
  await expect(dialog.locator('.schedule-form')).toBeVisible();
  await expect(input).toHaveValue('刷新保留检查');
  await expect(dialog.locator('.schedule-form')).toHaveAttribute('inert','');
  await expect(dialog.locator('.loading-status')).toHaveClass(/is-loading/);
  const modalBox = await dialog.boundingBox();
  const footerBox = await dialog.locator('.schedule-footer').boundingBox();
  expect(footerBox.y + footerBox.height).toBeLessThanOrEqual(modalBox.y + modalBox.height);
  releaseReload();
  await expect(dialog.locator('.schedule-form')).not.toHaveAttribute('inert','');
  await expect(input).not.toHaveValue('刷新保留检查');
});
