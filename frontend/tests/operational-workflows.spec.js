import {detailTab, navigate} from './navigation-helpers.js';
import { test,expect } from '@playwright/test';
async function login(page,route='tasks',user='admin'){
 await page.goto('/#'+route);await page.getByLabel('用户名',{exact:true}).fill(user);await page.getByLabel('密码',{exact:true}).fill('browser-test-password');await page.getByRole('button',{name:'登录',exact:true}).click();await expect(page.locator('.app-shell')).toBeVisible();
}
test('runtime retry requires explicit idempotence and persists parameters',async({page})=>{
 await login(page);await page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'}).locator('.task-name-link').click();
 const dialog = page.getByRole('dialog');
 await detailTab(page,'运行策略');
 await expect(page).toHaveURL(/detail=policy/);
 const policy = dialog.locator('summary').filter({hasText:'试运行设置与执行请求'});
 const pane = dialog.getByLabel('任务运行策略');
 await expect(dialog.getByRole('button',{name:'编辑调度配置'})).toBeVisible();
 await expect(pane.getByLabel('脚本失败后自动重试',{exact:false})).toBeDisabled();
 await pane.getByText('排队优先级与积压合并',{exact:true}).click();
 await expect(pane.getByLabel('排队优先级')).toHaveValue('0');
 await expect(pane.getByLabel('合并积压的自动计划')).not.toBeChecked();
 await pane.getByLabel('标记为长任务').check();
 await pane.getByLabel('排队优先级').selectOption('1');
 await pane.getByLabel('合并积压的自动计划').check();
 await pane.getByText('超时、停机漏调与连续失败保护').click();
 await expect(pane.getByLabel('停机漏调处理')).toHaveValue('record');
 await expect(pane.getByLabel('连续失败后暂停自动启动')).not.toBeChecked();
 await expect(pane.getByLabel('派发后启动时限')).toHaveValue('0');
 await expect(pane.getByLabel('停机漏调处理').locator('option[value="daily"]')).toHaveJSProperty('disabled', true);
 await pane.getByLabel('已核实此任务可安全重复执行').check();
 await pane.getByLabel('停机漏调处理').selectOption('daily');
 await pane.getByLabel('最多补跑日期数').fill('2');
 await pane.getByLabel('连续失败后暂停自动启动').check();
 await pane.getByLabel('冷却时间（分钟）').fill('12');
 await pane.getByLabel('脚本失败后自动重试',{exact:false}).check();
 await pane.getByLabel('最多重试次数').fill('1');
 await pane.getByLabel('默认运行参数（JSON 对象）').fill('{"region":"CN"}');
 await pane.getByRole('button',{name:'保存运行策略',exact:true}).click();
 await expect(pane).toContainText('运行策略已保存');
 await detailTab(page,'说明与配置');
 await detailTab(page,'版本历史');
 await policy.click();
 await expect(pane.getByLabel('已核实此任务可安全重复执行')).toBeChecked();
 await expect(pane.getByLabel('默认运行参数（JSON 对象）')).toHaveValue(/CN/);
 await expect(pane.getByLabel('停机漏调处理')).toHaveValue('daily');
 await expect(pane.getByLabel('最多补跑日期数')).toHaveValue('2');
 await expect(pane.getByLabel('冷却时间（分钟）')).toHaveValue('12');
 await expect(pane.getByLabel('排队优先级')).toHaveValue('1');
 await expect(pane.getByLabel('标记为长任务')).toBeChecked();
 await expect(pane.getByLabel('合并积压的自动计划')).toBeChecked();
});
test('task connection comparison is read-only and the queue shortcut protects a policy draft', async ({page}) => {
  await login(page);
  const writes = [];
  await page.route('**/api/admin/task-connections?*', async route => {
    if (route.request().method() !== 'GET') writes.push('grant');
    await route.fulfill({json:{code:20000,data:{grant:{connections:['billing','legacy']}}}});
  });
  await page.route('**/api/admin/operational/policy/task?*', async route => {
    if (route.request().method() !== 'GET') writes.push('policy');
    const response = await route.fetch(), json = await response.json();
    Object.assign(json.data, {declared_connections:['billing','orders'], test_connections:{orders:'orders_test'}});
    await route.fulfill({response,json});
  });
  await page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'}).locator('.task-name-link').click();
  const dialog = page.locator('.task-workbench');
  await detailTab(page,'业务连接');
  const access = dialog.getByRole('table',{name:'业务连接权限对照'});
  await expect(access.getByRole('row').filter({hasText:'orders'})).toContainText('已声明未授权orders_test');
  await expect(access.getByRole('row').filter({hasText:'legacy'})).toContainText('未声明已授权未映射');
  await dialog.getByRole('button',{name:'编辑声明与映射'}).click();
  await expect(page).toHaveURL(/detail=policy/);
  await expect(dialog.getByLabel('声明使用的业务连接')).toBeFocused();
  const parameters = dialog.getByLabel('默认运行参数');
  await parameters.fill('{"project":"draft"}');
  await dialog.getByRole('button',{name:'刷新详情'}).click();
  await expect(parameters).toHaveValue('{"project":"draft"}');
  const queue = dialog.getByRole('button',{name:'查看执行队列'});
  await queue.click();
  await page.getByRole('button',{name:'继续编辑'}).click();
  await expect(parameters).toHaveValue('{"project":"draft"}');
  await queue.click();
  await page.getByRole('button',{name:'放弃修改并离开'}).click();
  await expect(page).toHaveURL(/tab=queue.*taskid=acceptance__slow/);
  await expect(page.getByRole('button',{name:'移除任务 ID 筛选'})).toBeVisible();
  expect(writes).toEqual([]);
});
test('connection edits survive cancelled navigation',async({page})=>{
 await login(page,'connections');await page.getByLabel('连接标识',{exact:true}).fill('unsaved_connection');await page.getByRole('button',{name:'任务列表',exact:true}).click();const confirm=page.locator('.confirm-modal');await expect(confirm).toContainText('未保存');await confirm.getByRole('button',{name:'继续编辑',exact:true}).click();await expect(page).toHaveURL(/#connections$/);await expect(page.getByLabel('连接标识',{exact:true})).toHaveValue('unsaved_connection');await page.getByRole('button',{name:'任务列表',exact:true}).click();await confirm.getByRole('button',{name:'放弃修改并离开',exact:true}).click();await expect(page).toHaveURL(/#tasks$/);
});
test('release policy and group quota persist without executing tasks',async({page})=>{
  await login(page,'admin');
  await page.getByRole('button',{name:'发布设置',exact:true}).click();
  const panel = page.getByLabel('发布与运维设置');
  const release = panel.getByText('发布环境与时间窗口',{exact:true});
  const branches = panel.getByLabel('关注分支规则（每行一项，支持 *）');
  await release.click();
  await panel.getByLabel('发布环境标记').selectOption('test');
  await branches.fill('main\nfeature/*');
  await panel.getByRole('button',{name:'保存发布策略',exact:true}).click();
  await expect(panel).toContainText('设置已保存');
  await page.reload();
  await release.click();
  await expect(panel.getByLabel('发布环境标记')).toHaveValue('test');
  await expect(branches).toHaveValue('feature/*\nmain');
  await page.getByRole('button',{name:'运行策略',exact:true}).click();
  await panel.getByText('任务分组执行配额',{exact:true}).click();
  await panel.getByRole('button',{name:'添加分组',exact:true}).click();
  await panel.getByLabel('配额分组').fill('acceptance');
  await panel.getByLabel('分组并发名额').fill('2');
  await panel.getByRole('button',{name:'保存配额',exact:true}).click();
  await expect.poll(async () => {
    const response = await page.request.get('/api/admin/operational/policy/groups');
    return (await response.json()).data.quotas.acceptance;
  }).toBe(2);
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(() => document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});
test('connection disable and deletion require explicit confirmation',async({page})=>{
 await login(page,'connections');await page.getByRole('button',{name:/lifecycle_browser/}).click();await page.getByRole('button',{name:'停用连接',exact:true}).click();await page.locator('.confirm-modal').getByRole('button',{name:'确认操作',exact:true}).click();await expect(page.getByRole('button',{name:'启用连接',exact:true})).toBeVisible();await page.getByLabel('删除连接确认').fill('lifecycle_browser');await page.getByRole('button',{name:'删除已停用连接',exact:true}).click();await page.locator('.confirm-modal').getByRole('button',{name:'确认操作',exact:true}).click();await expect(page.getByLabel('连接标识',{exact:true})).toHaveValue('');
});
test('maintainer controls are scoped to assigned tasks',async({page})=>{
 await login(page,'tasks','browser-maintainer');const assigned=page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'});const other=page.locator('.task-table tbody tr').filter({hasText:'acceptance__outputs'});await expect(assigned.getByRole('button',{name:'手动执行',exact:true})).toBeVisible();await expect(other.getByRole('button',{name:'手动执行',exact:true})).toHaveCount(0);await assigned.locator('.task-name-link').click();await detailTab(page,'查看代码');await expect(page.getByRole('tab',{name:'查看代码',exact:true})).toBeVisible();await expect(page.getByRole('tab',{name:'连接授权',exact:true})).toHaveCount(0);expect((await page.request.get('/api/admin/users')).status()).toBe(403);
 await page.goto('/#tasks?pid=acceptance__slow&detail=versions');
 await expect(page).toHaveURL(/detail=history/);
 const history = page.getByRole('tabpanel', {name:'版本历史', exact:true});
 await expect(history.locator('.version-list')).toContainText('调度配置');
 await expect(history.getByRole('button', {name:'重装依赖'})).toHaveCount(0);
 await expect(history.getByRole('button', {name:'查看版本', exact:true})).toHaveCount(0);
});
test('notification and backup evidence are visible in operations workspace',async({page})=>{
 await login(page,'admin');const panel=page.getByLabel('发布与运维设置');await panel.getByText('通知核对',{exact:true}).click();await expect(panel).toContainText('标记核对结果不会自动重新发送');await page.getByRole('button',{name:'审计与存储',exact:true}).click();await page.getByRole('button',{name:'存储清理与备份',exact:true}).click();await panel.getByText('备份与恢复记录',{exact:true}).click();await expect(panel).toContainText('数据库恢复演练');
});
