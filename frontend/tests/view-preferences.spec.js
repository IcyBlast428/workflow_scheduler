import { expect, test } from '@playwright/test';
import { navigate } from './navigation-helpers.js';

const button = (page, name) => page.getByRole('button', { name, exact: true });
const pressed = locator => expect(locator).toHaveAttribute('aria-pressed', 'true');

async function login(page, view, name = 'admin') {
  await page.goto('/#' + view);
  await page.getByLabel('用户名', { exact: true }).fill(name);
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await button(page, '登录').click();
  await expect(page.locator('.app-shell')).toBeVisible();
}

test('task panels and execution preferences belong to the signed-in account', async ({ page }) => {
  await login(page, 'tasks');
  const more = button(page, '更多筛选'), presets = button(page, '常用筛选');
  await more.click();
  await presets.click();
  await navigate(page, '任务执行');
  const advanced = page.locator('.record-advanced');
  await advanced.locator('summary').click();
  const pageSize = page.locator('.execution-records-pane').getByLabel('每页条数');
  await pageSize.selectOption('50');
  await page.reload();
  await expect(pageSize).toHaveValue('50');
  await expect(advanced).toHaveJSProperty('open', true);
  await button(page, '执行队列').click();
  await button(page, '容量详情').click();
  const minutes = page.locator('#queue-capacity details');
  await minutes.locator('summary').click();
  await navigate(page, '任务列表');
  await page.reload();
  await expect(more).toHaveAttribute('aria-expanded', 'true');
  await expect(presets).toHaveAttribute('aria-expanded', 'true');
  await navigate(page, '任务执行');
  await pressed(button(page, '执行队列'));
  await expect(button(page, '容量详情')).toHaveAttribute('aria-expanded', 'true');
  await expect(minutes).toHaveJSProperty('open', true);
  await page.getByRole('button', { name: /账户菜单$/ }).click();
  await page.getByRole('menuitem', { name: '退出登录' }).click();
  await expect(page.locator('.app-shell')).toHaveCount(0);
  await login(page, 'tasks', 'browser-viewer');
  await expect(more).toHaveAttribute('aria-expanded', 'false');
  await expect(presets).toHaveAttribute('aria-expanded', 'false');
  await navigate(page, '任务执行');
  await expect(pageSize).toHaveValue('10');
  await expect(advanced).toHaveJSProperty('open', false);
  await expect(button(page, '执行队列')).toHaveCount(0);
});

test('execution menu restores the chosen tab and sort without retaining temporary filters or overriding a link', async ({ page }) => {
  const tasks = ['财务', '仓库'].map((group, i) => ({ group, pid: 'task-' + i, name: '同步' + i, records: [] }));
  await page.route('**/api/taskinfo/matrix-recent?*', route => route.fulfill({
    json: { code: 20000, data: { tasks, limit: 10, cursor: '1' } },
  }));
  await login(page, 'matrix');
  const recent = button(page, '最近结果');
  await recent.click();
  const order = page.getByLabel('执行结果排序');
  const group = page.getByLabel('最近执行分类');
  await group.selectOption('仓库');
  await order.selectOption('streak');
  const hide = page.getByLabel('隐藏全部成功');
  await hide.check();
  await page.goto('/#matrix?tab=logs&taskid=from-dashboard');
  await expect(page.locator('#task-log-id')).toHaveValue('from-dashboard');
  await page.goto('/#matrix');
  await pressed(recent);
  await expect(order).toHaveValue('streak');
  await expect(group).toHaveValue('仓库');
  await expect(hide).not.toBeChecked();
  tasks.pop();
  await page.reload();
  await expect(group.locator('option')).toHaveCount(2);
  await expect(group).toHaveValue('');
});

test('settings and documentation remember reading choices, with explicit runtime links taking priority', async ({ page }) => {
  await login(page, 'admin');
  const diagnostics = page.locator('details').filter({ hasText: '查看全部耗时与采样来源' });
  await diagnostics.locator('summary').click();
  await button(page, '连接与依赖').click();
  const nacos = button(page, 'Nacos 连接');
  await nacos.click();
  await navigate(page, '任务示例与文档');
  const language = page.getByLabel('示例语言'), topic = button(page, '数据库查询');
  await language.selectOption('python');
  await topic.click();
  const dialect = page.getByLabel('示例数据库类型');
  const type = page.getByLabel('示例类型', { exact: true });
  await dialect.selectOption('mysql');
  await type.selectOption('batch');
  await page.getByLabel('示例连接标识').fill('custom-example');
  await page.reload();
  await expect(language).toHaveValue('python');
  await pressed(topic);
  await expect(dialect).toHaveValue('mysql');
  await expect(type).toHaveValue('batch');
  await expect(page.getByLabel('示例连接标识')).toHaveValue('reports');
  await page.goto('/#admin?section=runtime');
  await expect(diagnostics).toHaveJSProperty('open', true);
  await navigate(page, '平台设置');
  await pressed(nacos);
  await page.reload();
  await pressed(nacos);
  await expect(page.locator('.nacos-settings')).toBeVisible();
});
