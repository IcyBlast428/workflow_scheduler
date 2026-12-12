import { test, expect } from '@playwright/test';

const catalog = Array.from({ length: 100 }, (_, i) => ({
  id: (i === 99 ? 'region_'.repeat(20) : 'daily_') + (i + 1),
  name: '日报第' + (i + 1) + '项' + (i === 99 ? '跨区域数据核对'.repeat(20) : ''),
  group_name: i < 90 ? '日常报表' : '月末结算',
}));
const last = catalog.at(-1);

async function open(page) {
  const state = { writes: [], failRead: false, conflict: false, available: catalog.length };
  let grants = { revision: 7, tasks: ['archived_job'], groups: [], capabilities: ['run'] };
  await page.route('**/api/**', route => {
    const request = route.request(), { pathname, searchParams } = new URL(request.url());
    const reply = data => route.fulfill({ json: { code: 20000, data } });
    if (pathname === '/api/user/info') return reply({ name: 'admin', roles: ['admin'], csrf_token: 'ui-test-token' });
    if (pathname === '/api/user/ready') return reply({ ready: true });
    if (pathname === '/api/user/health') return reply({ status: 'ok' });
    if (pathname === '/api/admin/users') return reply([
      { username: 'reporter', role: 'maintainer', enabled: true },
      { username: 'backup', role: 'maintainer', enabled: false },
    ]);
    if (pathname === '/api/taskinfo/groups') return reply(['日常报表', '月末结算']);
    if (pathname === '/api/taskinfo/state') {
      const { currentPage, pagesize, taskgroup, taskname = '', taskid = '' } = Object.fromEntries(searchParams);
      const rows = catalog.slice(0, state.available).filter(row => (!taskgroup || row.group_name === taskgroup)
        && row.name.includes(taskname) && row.id.includes(taskid));
      return reply({ items: rows.slice((currentPage - 1) * pagesize, currentPage * pagesize), total: rows.length });
    }
    if (pathname !== '/api/admin/task-access') return reply({});
    if (request.method() === 'POST') {
      const body = request.postDataJSON();
      state.writes.push({ username: searchParams.get('username'), ...body });
      if (state.conflict) return route.fulfill({ status: 409, json: { code: 40000, message: '授权已变化，请刷新。' } });
      grants = { ...body, revision: body.revision + 1 };
    } else if (state.failRead) {
      return route.fulfill({ status: 503, json: { code: 50000, message: '读取暂不可用' } });
    }
    return reply(grants);
  });
  await page.goto('/#admin?section=accounts');
  const editor = page.getByRole('region', { name: '任务维护员授权' });
  await editor.getByLabel('维护员账户').fill('reporter');
  await editor.getByRole('button', { name: '读取授权' }).click();
  await expect(editor.locator('.item')).toHaveCount(10);
  return { state, editor };
}

test('跨页编辑百项任务，分组、目录外授权与危险能力需确认后一次保存', async ({ page }) => {
  const { state, editor } = await open(page);
  const items = editor.locator('.item');
  await items.first().getByRole('checkbox').check();
  await editor.getByLabel('授权任务分页页码').selectOption('10');
  await expect(items.last()).toContainText(last.id);
  await items.last().getByRole('checkbox').check();
  await editor.getByLabel('任务分组', { exact: true }).selectOption('月末结算');
  await editor.getByRole('checkbox', { name: /授权整个分组/ }).check();
  await expect(items.first()).toContainText('分组覆盖');
  await editor.getByLabel('任务名称', { exact: true }).fill('第100项');
  await editor.getByRole('button', { name: '筛选任务' }).click();
  await expect(items).toHaveCount(1);
  await expect(items.getByRole('checkbox')).toBeChecked();
  await editor.getByLabel('审查与发布任务代码').check();
  await page.screenshot({ path: 'test-results/permission-editor.png' });
  await page.setViewportSize({ width: 390, height: 844 });
  await items.scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: 'test-results/permission-mobile.png' });
  await editor.getByRole('button', { name: '清空筛选' }).click();
  await expect(items.first()).toContainText('daily_1');
  await expect(items.first().getByRole('checkbox')).toBeChecked();
  const save = editor.getByRole('button', { name: '保存任务授权' });
  await save.click();
  const dialog = page.getByRole('dialog', { name: '确认修改任务授权？' });
  await expect(dialog).toContainText('月末结算');
  await expect(dialog).toContainText('发布权限允许修改任务代码');
  await dialog.getByRole('button', { name: '继续编辑' }).click();
  expect(state.writes).toEqual([]);
  await save.click();
  await dialog.getByRole('button', { name: '确认保存授权' }).click();
  await expect(editor).toContainText('任务授权已保存');
  await expect(save).toBeDisabled();
  expect(state.writes).toEqual([{ username: 'reporter', revision: 7, tasks: ['archived_job', 'daily_1', last.id],
    groups: ['月末结算'], capabilities: ['run', 'publish'] }]);
});

test('切换维护员确认仅针对本草稿，版本冲突及重载失败不丢修改', async ({ page }) => {
  const { state, editor } = await open(page);
  const run = editor.getByLabel('手动执行');
  await run.uncheck();
  await editor.getByLabel('维护员账户').fill('backup');
  await editor.getByRole('button', { name: '读取授权' }).click();
  await page.getByRole('button', { name: '继续编辑' }).click();
  await expect(editor.getByLabel('维护员账户')).toHaveValue('reporter');
  await expect(run).not.toBeChecked();
  state.conflict = true;
  const save = editor.getByRole('button', { name: '保存任务授权' });
  await save.click();
  await expect(page.getByRole('dialog')).toContainText('没有任务操作及源码权限');
  await page.getByRole('button', { name: '确认保存授权' }).click();
  await expect(editor.getByRole('alert')).toContainText('授权已变化');
  await expect(save).toBeDisabled();
  state.failRead = true;
  await editor.getByRole('button', { name: '重新读取授权' }).click();
  await page.getByRole('button', { name: '放弃修改并读取' }).click();
  await expect(editor.getByRole('alert')).toContainText('读取暂不可用');
  await expect(run).not.toBeChecked();
  await expect(editor).toContainText('未保存');
  expect(state.writes).toHaveLength(1);
});

test('任务目录缩减后回到有效页，输入不存在的账户不读取空授权', async ({ page }) => {
  const { state, editor } = await open(page);
  const pager = editor.getByLabel('授权任务分页页码');
  state.available = 19;
  await pager.selectOption('10');
  await expect(pager).toHaveValue('2');
  await expect(editor.locator('.item')).toHaveCount(9);
  await expect(editor.locator('.item').last()).toContainText('daily_19');
  await editor.getByLabel('维护员账户').fill('unknown');
  await expect(editor.getByRole('button', { name: '读取授权' })).toBeDisabled();
  await expect(editor).toContainText('请选择列表中的任务维护员');
  expect(state.writes).toHaveLength(0);
});
