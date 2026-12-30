import {test, expect} from '@playwright/test';
import {detailTab} from './navigation-helpers.js';

async function openTasks(page) {
  await page.goto('/#tasks');
  await page.getByLabel('用户名', { exact:true }).fill('admin');
  await page.getByLabel('密码', { exact:true }).fill('browser-test-password');
  await page.getByRole('button', { name:'登录', exact:true }).click();
  return page.locator('.task-table tbody tr').filter({ hasText:'acceptance__slow' });
}

test('history loads on demand, keeps the active version read-only and can resume a staged release', async ({page}) => {
  const faults=[];page.on('pageerror',error=>faults.push(error.message));
  const row = await openTasks(page);
  await row.locator('.task-name-link').click();
  const previews = [];
  page.on('request', request => {
    if (request.url().includes('/packages/preview?')) previews.push(request.url());
  });
  await detailTab(page, '版本历史');
  const dialog=page.locator('.task-workbench');
  const live = dialog.locator('.version-list li').filter({hasText:'任务代码',has:page.locator('.version-state.current')});
  const open = live.getByRole('button', {name:'查看版本'});
  await expect(open).toBeEnabled();
  const original=await live.locator('.version-id').textContent();
  await expect(live.locator('time')).toHaveText(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/);
  await expect(dialog.locator('.release-check-summary, .release-preview, .task-operations')).toHaveCount(0);
  await expect(dialog.locator('.version-list li').filter({has:page.locator('.version-state.current')})
    .getByRole('button',{name:'恢复此配置'})).toHaveCount(0);
  expect(previews).toEqual([]);
  await open.click();
  await expect(dialog.getByLabel('当前代码详情')).toContainText('Python 入口');
  await expect(dialog.locator('.release-check-summary, .release-preview, .release-diff')).toHaveCount(0);
  await dialog.getByRole('button', { name: '返回版本列表' }).click();
  await expect(open).toBeFocused();
  // Another session stages an immutable version in the isolated test database.
  const pid = 'acceptance__slow';
  const { task } = (await (await page.request.get('/api/taskinfo/packages?pid=' + pid)).json()).data;
  const headers = { 'X-CSRF-Token': await page.evaluate(() => sessionStorage.getItem('wfs_csrf_token')) };
  const response = await page.request.post('/api/taskinfo/packages/action', {headers,
    data: { action:'rebuild', pid, version:task.active_version, revision:task.revision } });
  expect(response.ok()).toBe(true);
  const staged = (await response.json()).data.version;
  await dialog.getByRole('button', {name:'刷新详情'}).click();
  await dialog.locator('.version-list li').filter({hasText:staged.slice(0,12)}).getByRole('button', {name:'查看版本'}).click();
  await expect(dialog.getByRole('button',{name:'识别并安装依赖',exact:true})).toBeEnabled();
  await dialog.locator('summary').filter({hasText:'补充或调整依赖'}).click();
  const input=dialog.getByLabel('本版本完整依赖清单');
  await input.fill('requests\npandas');
  await dialog.getByRole('button',{name:'刷新发布检查',exact:true}).click();
  await expect(input).toHaveValue('requests\npandas');
  await page.setViewportSize({width:390,height:844});
  await input.scrollIntoViewIfNeeded();
  expect(await dialog.locator('.release-dependencies').evaluate(e=>e.scrollWidth<=e.clientWidth+1)).toBe(true);
  await page.screenshot({path:'../data/task-dependencies-mobile.png'});
  // No external package registry in a browser test: inspect the exact request and
  // simulate a repository failure; backend tests perform real wheel installation.
  let submitted;
  await page.route('**/api/taskinfo/packages/action',async route=>{
    submitted=route.request().postDataJSON();
    await route.fulfill({status:400,json:{code:100,status:'failure',message:'Nexus 中未找到可用依赖：pandas。',data:{}}});
  });
  await dialog.getByRole('button',{name:'识别并安装依赖',exact:true}).click();
  await expect.poll(()=>submitted?.requirements).toBe('requests\npandas');
  await expect(dialog.locator('.release-body > .inline-alert.danger')).toContainText('Nexus');
  await expect(input).toHaveValue('requests\npandas');
  await input.fill('');
  await page.unroute('**/api/taskinfo/packages/action');
  await dialog.getByRole('button',{name:'识别并安装依赖',exact:true}).click();
  await expect(dialog.getByRole('button',{name:'发布此版本',exact:true})).toBeVisible({timeout:30000});
  await expect(dialog.locator('.release-check-summary .passed')).toContainText('依赖环境：检查通过');
  await dialog.getByRole('button', { name:'返回版本列表' }).click();
  await expect(live).toContainText(original);
  expect(faults).toEqual([]);
});

test('reinstall from task details edits the published code, retries installation on the same version and requires publication', async ({ page }) => {
  test.setTimeout(90000);
  const row = await openTasks(page);
  const calls = [];
  let original;
  await page.route('**/api/taskinfo/packages?*', async route => {
    const response = await route.fetch();
    const json = await response.json();
    original ??= json.data.task.active_version;
    // A newer, unrelated draft must never become the basis for recovery.
    json.data.versions.unshift({ version: 'unpublished', status: 'staged' });
    await route.fulfill({ response, json });
  });
  await page.route('**/api/taskinfo/packages/action', async route => {
    const action = route.request().postDataJSON();
    calls.push(action);
    if (action.action === 'prepare' && action.requirements) {
      return route.fulfill({ status:400, json:{ code:100, message:'Nexus 中未找到可用依赖：Jinja2。' } });
    }
    await route.continue();
  });
  await expect(row.getByRole('button', {name:'重装依赖'})).toHaveCount(0);
  await row.locator('.task-name-link').click();
  await page.getByRole('dialog', {name:/任务详情/}).getByRole('button', {name:'重装依赖'}).click();
  const dialog = page.getByRole('dialog', { name:'重装依赖' });
  const input = dialog.getByLabel('完整依赖清单', { exact:true });
  await expect(input).toBeVisible();
  await expect(dialog.locator('.release-route strong')).toHaveAttribute('title', original);
  await input.fill('Jinja2');
  await expect(dialog.locator('.dependency-changes')).toContainText('页面新增或调整');
  await expect(dialog.locator('.dependency-changes')).toContainText('Jinja2');
  await page.evaluate(() => Object.defineProperty(navigator,'clipboard',{configurable:true,value:{
    writeText:async text => { window.copiedDependencies = text; }
  }}));
  await dialog.getByRole('button',{name:'复制依赖变更'}).click();
  expect(await page.evaluate(() => window.copiedDependencies)).toBe('Jinja2');
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name:'继续编辑' }).click();
  await expect(input).toHaveValue('Jinja2');
  expect(calls).toEqual([]);
  await dialog.getByRole('button', { name:'创建版本并安装依赖' }).click();
  await expect(dialog.getByRole('alert')).toContainText('Nexus');
  expect(calls.map(item => item.action)).toEqual(['rebuild','prepare']);
  expect(calls[0].version).toBe(original);
  expect(calls[1].version).not.toBe(original);
  expect(calls[1].requirements).toBe('Jinja2');
  const candidate = dialog.getByLabel('本版本完整依赖清单');
  await expect(candidate).toBeVisible();
  await expect(candidate).toHaveValue('Jinja2');
  // The isolated task only uses the standard library, so the real installation is offline.
  await candidate.fill('');
  await dialog.getByRole('button', { name:'识别并安装依赖' }).click();
  const publish = dialog.getByRole('button', { name:'发布此版本' });
  await expect(publish).toBeEnabled({ timeout:45000 });
  expect(calls[2].version).toBe(calls[1].version);
  await publish.click();
  await expect(page.getByRole('button', { name:'确认发布' })).toBeVisible();
  await page.keyboard.press('Escape');
  expect(calls.map(item => item.action)).toEqual(['rebuild','prepare','prepare']);
  await publish.click();
  await expect(page.locator('.confirm-modal')).toContainText('当前代码和新依赖环境');
  await page.getByRole('button', { name:'确认发布' }).click();
  await expect(dialog.getByRole('status').filter({ hasText: '新依赖版本已发布' })).toBeVisible();
  await expect(dialog.locator('.release-route strong').first()).toHaveAttribute('title', calls[1].version);
  expect(calls.map(item => item.action)).toEqual(['rebuild','prepare','prepare','publish']);
  expect(calls[3].version).toBe(calls[1].version);
});

test('detail shortcut preserves the full dependency list on failed reads without replaying a write', async ({ page }) => {
  await page.setViewportSize({ width:360, height:800 });
  const row = await openTasks(page);
  const calls = [];
  let failRead = false;
  await page.route('**/api/taskinfo/packages/action', async route => {
    calls.push(route.request().postDataJSON().action);
    failRead = true;
    await route.continue();
  });
  await page.route('**/api/taskinfo/packages/preview?*', async route => {
    if (failRead) {
      failRead = false;
      return route.fulfill({ status:503, json:{ code:50300, message:'暂时无法读取版本' } });
    }
    const response = await route.fetch();
    const json = await response.json();
    if (!calls.length) json.data.release.requirements = ['pandas>=2', 'requests'];
    await route.fulfill({ response, json });
  });
  await row.locator('.task-name-link').click();
  await page.getByRole('dialog', { name:/任务详情/ }).getByRole('button', { name:'重装依赖' }).click();
  const dialog = page.getByRole('dialog', { name:'重装依赖' });
  const input = dialog.getByLabel('完整依赖清单', { exact:true });
  await expect(input).toHaveValue('pandas>=2\nrequests');
  const draft = 'pandas>=2\nrequests\nJinja2';
  await input.fill(draft);
  const create = dialog.getByRole('button', { name:'创建版本并安装依赖' });
  await expect(create).toBeInViewport();
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await create.click();
  await expect(dialog.getByRole('alert')).toContainText('无需重复提交');
  await dialog.getByRole('button', { name:'重试读取状态' }).click();
  await expect(dialog.getByLabel('本版本完整依赖清单')).toHaveValue(draft);
  await expect(dialog.getByRole('button', { name:'识别并安装依赖' })).toBeEnabled();
  expect(calls).toEqual(['rebuild']);
});

test('a newer task revision blocks installation on a stale dependency candidate', async ({ page }) => {
  const row = await openTasks(page);
  const writes = [];
  await page.route('**/api/taskinfo/packages/action', async route => {
    writes.push(route.request().postDataJSON().action);
    await route.continue();
  });
  await page.route('**/api/taskinfo/packages/preview?*', async route => {
    const response = await route.fetch();
    const json = await response.json();
    if (writes.length) json.data.current_revision += 1;
    await route.fulfill({ response, json });
  });
  await row.locator('.task-name-link').click();
  await page.getByRole('dialog', {name:/任务详情/}).getByRole('button', {name:'重装依赖'}).click();
  const dialog = page.getByRole('dialog', { name:'重装依赖' });
  await dialog.getByRole('button', { name:'创建版本并安装依赖' }).click();
  await expect(dialog.getByRole('alert')).toContainText('任务状态已变化');
  await expect(dialog.getByRole('button', { name:'识别并安装依赖' })).toBeDisabled();
  await expect(dialog.getByRole('button', { name:'发布此版本' })).toHaveCount(0);
  expect(writes).toEqual(['rebuild']);
});
