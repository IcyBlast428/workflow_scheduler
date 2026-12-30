import { test, expect } from '@playwright/test';
import { detailTab } from './navigation-helpers.js';

async function openTask(page, user) {
  await page.goto('/#tasks');
  await page.getByLabel('用户名', {exact:true}).fill(user);
  await page.getByLabel('密码', {exact:true}).fill('browser-test-password');
  await page.getByRole('button', {name:'登录',exact:true}).click();
  await page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'}).locator('.task-name-link').click();
  const dialog = page.locator('.task-workbench');
  await expect(dialog.getByRole('tab',{name:'说明与配置'})).toHaveAttribute('aria-selected','true');
  return dialog;
}

for (const user of ['browser-viewer', 'browser-maintainer']) {
  test(user + ' cannot request admin data through policy or access deep links', async ({page}) => {
    const reads = [];
    page.on('request', request => {
      const path = new URL(request.url()).pathname;
      if (['/api/admin/task-connections','/api/admin/operational/policy/task'].includes(path)) reads.push(path);
    });
    const dialog = await openTask(page, user);
    for (const detail of ['policy', 'access']) {
      const url = new URL(page.url());
      url.hash = 'tasks?pid=acceptance__slow&detail=' + detail;
      await page.goto(url.href);
      await expect(page).toHaveURL(/detail=description/);
      await expect(dialog.getByRole('tab',{name:/运行策略|业务连接/})).toHaveCount(0);
    }
    expect(reads).toEqual([]);
    expect((await page.request.get('/api/admin/task-connections?pid=acceptance__slow')).status()).toBe(403);
  });
}

test('connection evidence loads on demand, distinguishes a read error and retries without a write', async ({page}) => {
  const methods = [];
  await page.route('**/api/admin/task-connections?*', route => {
    methods.push(route.request().method());
    if (methods.length === 1) return route.fulfill({status:503,json:{code:50300,message:'权限读取暂不可用'}});
    return route.continue();
  });
  const dialog = await openTask(page, 'admin');
  expect(methods).toEqual([]);
  await detailTab(page, '业务连接');
  await expect(dialog.getByRole('alert')).toContainText('权限读取暂不可用');
  await expect(dialog).not.toContainText('暂无连接声明');
  await dialog.getByRole('button', {name:'刷新详情'}).click();
  await expect(dialog.getByRole('alert')).toHaveCount(0);
  await expect(dialog.getByRole('tabpanel',{name:'业务连接'})).toContainText('暂无连接声明');
  expect(methods).toEqual(['GET','GET']);
});
