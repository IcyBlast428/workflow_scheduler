import { test, expect } from '@playwright/test';

async function openSettings(page) {
  const state = {
    calls: [], writes: [], failRead: false, failWrite: false, failAfterWrite: false,
    accounts: Array.from({ length: 100 }, (_, i) => ({
      username: i === 0 ? 'service' : i === 1 ? 'admin' : i === 99 ? 'long_id_'.repeat(12) : 'member_' + i,
      role: i < 2 ? 'admin' : i % 3 ? 'maintainer' : 'viewer',
      enabled: i % 4 === 3 ? 0 : 1,
      managed_by: i === 0 ? 'environment' : undefined,
    })),
  };
  await page.route('**/api/**', route => {
    const request = route.request(), { pathname, searchParams } = new URL(request.url());
    const reply = data => route.fulfill({ json: { code: 20000, data } });
    const fail = message => route.fulfill({ status: 503, json: { code: 50000, message } });
    state.calls.push(pathname);
    if (pathname === '/api/user/info') return reply({ name: 'admin', roles: ['admin'], csrf_token: 'test-csrf-token' });
    if (pathname === '/api/user/ready') return reply({ ready: true });
    if (pathname === '/api/user/health') return reply({ status: 'ok' });
    if (pathname === '/api/admin/audit' || pathname === '/api/taskinfo/groups') return reply([]);
    if (pathname === '/api/admin/task-access') {
      state.opened = searchParams.get('username');
      return reply({ revision: 1, tasks: [], groups: [], capabilities: [] });
    }
    if (pathname === '/api/taskinfo/state') return reply({ items: [], total: 0 });
    if (pathname !== '/api/admin/users') return reply({});
    if (request.method() === 'GET') return state.failRead ? fail('暂时无法读取账户') : reply(state.accounts);
    const { username, role, enabled } = request.postDataJSON();
    state.writes.push({ username, role, enabled });
    if (state.failWrite) return fail('模拟写入失败');
    const existing = state.accounts.find(item => item.username === username);
    if (existing) Object.assign(existing, { role, enabled });
    else state.accounts.push({ username, role, enabled });
    state.failRead = state.failAfterWrite;
    return reply('账户已保存。');
  });
  await page.goto('/#admin?section=accounts');
  const panel = page.getByRole('region', { name: '账户管理' });
  const rows = panel.locator('tbody tr');
  await expect(rows).toHaveCount(10);
  const member = rows.filter({ hasText: 'member_2' });
  const button = name => panel.getByRole('button', { name, exact: true });
  return { state, panel, rows, member, button, dialog: page.locator('.confirm-modal') };
}

test('100 个账户支持筛选和跨页查找，长用户名在手机和桌面均可读', async ({ page }) => {
  const { rows, panel, state, member, button } = await openSettings(page);
  await expect(rows.first().getByRole('button')).toHaveCount(0);
  await expect(rows.nth(1)).toContainText('当前账户');
  await expect(rows.nth(1).getByRole('button')).toHaveCount(0);
  for (const width of [1440, 1024, 820, 390, 320]) {
    await page.setViewportSize({ width, height: 940 });
    await panel.getByLabel('账户分页页码').selectOption('10');
    await expect(rows.last()).toContainText(state.accounts[99].username);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect(await panel.locator('.table-wrap').evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    await panel.getByLabel('账户分页页码').selectOption('1');
    if (width === 1440 || width === 390) await page.screenshot({ path: 'test-results/settings-accounts-' + width + '.png' });
  }
  await button('新建账户').click();
  await expect(page.locator('#account-name')).toBeVisible();
  await button('收起表单').click();
  await expect(page.locator('#account-name')).toBeHidden();
  await panel.getByLabel('筛选账户角色').selectOption('maintainer');
  await panel.getByLabel('筛选登录状态').selectOption('enabled');
  await panel.getByLabel('搜索用户名').fill('MEMBER_2');
  await expect(rows.first()).toContainText('member_2');
  await expect(rows.filter({ hasText: '禁用' })).toHaveCount(0);
  await panel.getByLabel('搜索用户名').fill('missing');
  await expect(panel).toContainText('没有匹配的账户');
  await button('清除筛选').click();
  await member.getByRole('button', { name: '任务授权' }).click();
  await expect(page.getByLabel('维护员账户')).toHaveValue('member_2');
  expect(state.opened).toBe('member_2');
  expect(state.writes).toEqual([]);
});

test('设置查找只打开选中的分栏，保留账户草稿且不读取无关设置', async ({ page }) => {
  const { state } = await openSettings(page);
  const finder = page.getByLabel('查找设置');
  await page.locator('#account-name').fill('draft-user');
  await finder.fill('日志清理');
  await expect(page.locator('.finder')).toContainText('存储清理与备份');
  await finder.press('Escape');
  await expect(finder).toHaveValue('');
  await finder.fill('操作记录');
  await finder.press('Enter');
  await expect(page).toHaveURL(/#admin\?section=audit$/);
  await expect(page.getByRole('heading', { name: '最近 100 条操作记录' })).toBeVisible();
  await finder.fill('任务授权');
  await finder.press('ArrowDown');
  await page.keyboard.press('Enter');
  await expect(page.locator('#account-name')).toHaveValue('draft-user');
  // The app shell checks the GitLab notification badge independently of the active settings tab.
  const settingsCalls = state.calls.filter(p => p.startsWith('/api/admin/') && p !== '/api/admin/gitlab-updates/state');
  expect([...new Set(settingsCalls)].sort())
    .toEqual(['/api/admin/audit', '/api/admin/users']);
});

test('编辑操作预览角色、密码和禁用变化，取消与失效的账户信息不会写入', async ({ page }) => {
  const { state, panel, member, button, dialog } = await openSettings(page);
  await member.getByRole('button', { name: '编辑', exact: true }).click();
  await page.locator('#account-name').fill('another');
  await expect(button('保存修改')).toBeDisabled();
  await button('还原用户名').click();
  await page.locator('#account-role').selectOption('admin');
  await page.locator('#account-password').fill('never-show-this');
  await panel.getByLabel('允许登录').uncheck();
  await button('保存修改').click();
  await expect(dialog).toContainText('任务维护员 → 管理员');
  await expect(dialog).toContainText('禁止该账户登录');
  await expect(dialog).toContainText('重置登录密码');
  await expect(dialog).not.toContainText('never-show-this');
  await dialog.getByRole('button', { name: '继续编辑' }).click();
  expect(state.writes).toHaveLength(0);
  await button('保存修改').click();
  state.accounts[2].role = 'viewer';
  await dialog.getByRole('button', { name: '确认修改' }).click();
  await expect(panel).toContainText('账户信息已变化');
  await expect(button('保存修改')).toBeDisabled();
  expect(state.writes).toHaveLength(0);
  await button('读取最新账户').click();
  await dialog.getByRole('button', { name: '放弃修改' }).click();
  await expect(page.locator('#account-role')).toHaveValue('viewer');
  await expect(page.locator('#account-password')).toHaveValue('');
  await page.locator('#account-role').selectOption('maintainer');
  await button('保存修改').click();
  await dialog.getByRole('button', { name: '确认修改' }).click();
  await expect(panel).toContainText('账户已保存');
  expect(state.writes).toEqual([{ username: 'member_2', role: 'maintainer', enabled: true }]);
});

test('新建防止同名覆盖，保存后刷新失败只重试读取', async ({ page }) => {
  const { state, panel, button, dialog } = await openSettings(page);
  const name = page.locator('#account-name'), password = page.locator('#account-password');
  await password.fill('private-test-value');
  await name.fill('member_2');
  await expect(button('创建账户')).toBeDisabled();
  await expect(panel).toContainText('用户名已存在');
  await name.fill('first-new');
  await button('创建账户').click();
  state.accounts.push({ username: 'first-new', role: 'viewer', enabled: 1 });
  await dialog.getByRole('button', { name: '确认创建' }).click();
  await expect(panel).toContainText('用户名已存在');
  expect(state.writes).toHaveLength(0);
  await name.fill('second-new');
  state.failWrite = true;
  await button('创建账户').click();
  await dialog.getByRole('button', { name: '确认创建' }).click();
  await expect(panel).toContainText('模拟写入失败');
  await expect(password).toHaveValue('private-test-value');
  state.failWrite = false;
  state.failAfterWrite = true;
  await button('创建账户').click();
  await dialog.getByRole('button', { name: '确认创建' }).click();
  await expect(panel).toContainText('账户已保存');
  await expect(panel).toContainText('账户列表未更新');
  await expect(password).toHaveValue('');
  await expect(button('保存修改')).toBeDisabled();
  state.failRead = false;
  await page.locator('.settings-heading').getByRole('button', { name: '刷新', exact: true }).click();
  await expect(panel).not.toContainText('账户列表未更新');
  expect(state.writes).toHaveLength(2);
});

test('隔离服务中从维护员账户定位真实授权和任务编号', async ({ page }) => {
  await page.goto('/#admin?section=accounts');
  await page.getByLabel('用户名', { exact: true }).fill('admin');
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  const row = page.getByRole('row').filter({ hasText: 'browser-maintainer' });
  await row.getByRole('button', { name: '任务授权' }).click();
  const editor = page.getByRole('region', { name: '任务维护员授权' });
  await expect(editor.getByLabel('手动执行')).toBeChecked();
  await editor.getByLabel('任务编号', { exact: true }).fill('acceptance__slow');
  await editor.getByRole('button', { name: '筛选任务' }).click();
  await expect(editor.locator('.item')).toHaveCount(1);
  await expect(editor.locator('.item')).toContainText('acceptance__slow');
  await expect(editor.locator('.item input')).toBeChecked();
  await expect(editor.getByRole('button', { name: '保存任务授权' })).toBeDisabled();
});

test('只有管理员时说明如何添加维护员，无须尝试读取不存在的权限', async ({ page }) => {
  const { state } = await openSettings(page);
  state.accounts = state.accounts.slice(0, 2);
  await page.locator('.settings-heading').getByRole('button', { name: '刷新', exact: true }).click();
  const editor = page.getByRole('region', { name: '任务维护员授权' });
  await expect(editor).toContainText('当前没有任务维护员');
  await expect(editor.getByLabel('维护员账户')).toHaveCount(0);
  expect(state.calls).not.toContain('/api/admin/task-access');
});
