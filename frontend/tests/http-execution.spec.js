import { test, expect } from '@playwright/test';
import { detailTab } from './navigation-helpers.js';

// A non-localhost HTTP origin exercises the browser restriction itself.
test.use({
  baseURL: 'http://wfs-http.test:19008',
  launchOptions: {
    ...(process.env.WFS_BROWSER_EXECUTABLE ? { executablePath: process.env.WFS_BROWSER_EXECUTABLE } : {}),
    args: ['--host-resolver-rules=MAP wfs-http.test 127.0.0.1', '--no-proxy-server'],
  },
});

// Exercise the browser clipboard by pasting through the keyboard. Reading the
// async Clipboard API here would require a secure origin or a permission grant.
async function expectPaste(page, button, expected) {
  await button.click();
  const target = await page.evaluateHandle(() => {
    const textarea = document.createElement('textarea');
    const parent = document.activeElement.closest('[role="dialog"]') || document.body;
    parent.appendChild(textarea);
    textarea.focus();
    return textarea;
  });
  try {
    await page.keyboard.press('Control+v');
    // Textareas expose normalized LF line endings even for Windows log output.
    await expect.poll(() => target.evaluate(el => el.value)).toBe(expected.replace(/\r\n?/g, '\n'));
  } finally {
    await target.evaluate(el => el.remove());
    await target.dispose();
  }
}

test('ordinary HTTP copies unformatted source inside a task dialog opened by its link', async ({page}) => {
  await page.goto('/#tasks');
  expect(await page.evaluate(() => [isSecureContext, typeof navigator.clipboard])).toEqual([false, 'undefined']);
  await page.getByLabel('用户名', {exact:true}).fill('admin');
  await page.getByLabel('密码', {exact:true}).fill('browser-test-password');
  await page.getByRole('button', {name:'登录',exact:true}).click();
  await page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'}).locator('.task-name-link').click();
  const file = page.waitForResponse(r => new URL(r.url()).pathname === '/api/taskinfo/source' && new URL(r.url()).searchParams.has('file'));
  await detailTab(page, '查看代码');
  const source = (await (await file).json()).data.content;
  expect(source.length).toBeGreaterThan(0);
  const dialog = page.locator('.task-workbench');
  await expect(dialog.getByRole('tab', {name:'查看代码'})).toHaveAttribute('aria-selected','true');
  await expect(page).toHaveURL(/detail=source/);
  const taskUrl = page.url();
  await page.reload();
  await expect(dialog.getByRole('tab', {name:'查看代码',exact:true})).toHaveAttribute('aria-selected','true');
  await expect(page).toHaveURL(taskUrl);
  const copy = dialog.getByRole('button', {name:'复制内容',exact:true});
  await expectPaste(page, copy, source);
  await expect(dialog.getByRole('button', {name:'已复制',exact:true})).toBeVisible();
  await page.evaluate(() => { document.execCommand = () => false; });
  await dialog.getByRole('button', {name:'已复制',exact:true}).click();
  await expect(dialog.getByRole('alert')).toContainText('选中代码');
  await expect(copy).toBeFocused();
});

test('ordinary HTTP copies the exact text of task and database examples', async ({page}) => {
  await page.goto('/#packages');
  await page.getByLabel('用户名', {exact:true}).fill('admin');
  await page.getByLabel('密码', {exact:true}).fill('browser-test-password');
  await page.getByRole('button', {name:'登录',exact:true}).click();
  const guide = page.locator('.task-guide');
  await guide.getByRole('button', {name:'生成报表文件',exact:true}).click();
  const source = await guide.getByLabel('示例代码', {exact:true}).textContent();
  expect(source).toContain('WFS_OUTPUT_DIR');
  await expectPaste(page, guide.getByRole('button', {name:'复制代码',exact:true}), source);
  const examples = page.locator('.task-examples .database-usage-examples');
  await examples.getByLabel('示例连接标识').fill('reporting');
  await examples.getByLabel('示例类型', {exact:true}).selectOption('async');
  const example = await examples.locator('pre').textContent();
  expect(example).toContain('NewDB("reporting")');
  await expectPaste(page, examples.getByRole('button', {name:'复制示例',exact:true}), example);
});

test('manual execution and read-only logs work over ordinary HTTP', async ({ page, context, browser }) => {
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/#tasks');
  expect(await page.evaluate(() => ({
    secure: isSecureContext,
    uuid: typeof crypto.randomUUID,
    random: typeof crypto.getRandomValues,
  }))).toEqual({ secure: false, uuid: 'undefined', random: 'function' });
  await page.getByLabel('用户名', { exact: true }).fill('admin');
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await expect(page.locator('.app-shell')).toBeVisible();
  expect((await context.cookies()).some(cookie => cookie.name === 'wfs_browser_acceptance_session' && !cookie.secure)).toBe(true);
  const responsePromise = page.waitForResponse(response => response.url().includes('/api/taskinfo/call_task') && response.request().method() === 'POST');
  const row = page.locator('.task-table tbody tr').filter({ hasText: 'acceptance__slow' });
  await row.getByRole('button', { name: '手动执行', exact: true }).click();
  const response = await responsePromise;
  expect(response.ok()).toBe(true);
  expect(response.request().postDataJSON().request_id).toMatch(/^[0-9a-f]{32}$/);
  const result = await response.json();
  expect(result.code).toBe(20000);
  expect(result.data.run_id).toMatch(/^[0-9a-f]{32}$/);
  await expect(page.locator('.execution-output')).toContainText('浏览器回归完成', { timeout: 30000 });
  await expect(page.getByLabel('执行摘要')).toContainText('成功');
  const viewer = await browser.newPage({baseURL:'http://wfs-http.test:19008'});
  try {
    await viewer.goto(`/#matrix?run=${result.data.run_id}&tab=logs`);
    await viewer.getByLabel('用户名',{exact:true}).fill('browser-viewer');
    await viewer.getByLabel('密码',{exact:true}).fill('browser-test-password');
    await viewer.getByRole('button',{name:'登录',exact:true}).click();
    const dialog = viewer.getByRole('dialog',{name:/本次执行/});
    const log = dialog.locator('.execution-output');
    await expect(log).toContainText('浏览器回归开始');
    await expect(log).toContainText('浏览器回归完成');
  } finally {
    await viewer.close();
  }
  expect(errors).toEqual([]);
});
