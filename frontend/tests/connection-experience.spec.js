import { expect, test } from '@playwright/test';

async function openConnections(page) {
  const profiles = Array.from({length:100}, (_,i) => ({
    id: i===0 ? 'reports' : 'orders_' + String(i).padStart(2, '0') + '_inventory'.repeat(8),
    name: '区域订单 ' + i + ' · ' + '结算明细及库存汇总'.repeat(9),
    owner: i%2 ? '运营中心' : '数据组', environment: i%2 ? 'PRODUCTION' : '测试',
    enabled: i<60, archived: i>=90, revision:1, source:'direct', dialect:'postgresql',
    host:'example.invalid', database:'orders', user:'reader', password_set:true, port:5432,
  }));
  const state = { profiles, writes:[], fail:false };
  const fixtures = {
    '/api/user/info': { name:'admin', roles:['admin'], csrf_token:'test' },
    '/api/user/ready': { ready:true },
    '/api/user/health': { status:'ok' },
    '/api/admin/platform-database': { can_edit:false, active:{}, saved:{}, drivers:[], diagnostics:{} },
    '/api/admin/operational/connections': [{id:'reports',usage:[{pid:'daily_orders',name:'订单明细'}]}],
  };
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    const reply = data => route.fulfill({json:{code:20000,data}});
    if (path==='/api/admin/database-connections') {
      if (state.fail) return route.fulfill({status:503,json:{code:50300,message:'模拟读取失败'}});
      return reply({ profiles, can_manage_nacos:true, supported_databases:[
        {dialect:'postgresql',label:'PostgreSQL',port:5432,package:'psycopg',driver_ready:true},
      ]});
    }
    if (path==='/api/admin/operational/connection') {
      const body = route.request().postDataJSON();
      state.writes.push(body);
      Object.assign(profiles[0], {enabled:false,revision:2});
      return reply({message:'连接状态已更新'});
    }
    if (path==='/api/admin/database-connections/save') {
      const body = route.request().postDataJSON();
      state.writes.push(body);
      Object.assign(profiles[0], {name:body.name,revision:2});
      return reply({profile:profiles[0]});
    }
    return reply(fixtures[path] || {});
  });
  await page.goto('/#admin?section=connections');
  const pane = page.locator('.connection-body');
  const rows = pane.locator('.connection-row');
  const button = name => pane.getByRole('button',{name,exact:true});
  await expect(rows).toHaveCount(20);
  return {pane,rows,state,button,dialog:page.locator('.confirm-modal')};
}

test('100 connections fit phone through desktop and page resets on combined status and owner search', async ({page}) => {
  const {pane,rows,state,button} = await openConnections(page);
  await button('编辑 '+state.profiles[1].id).click();
  await button('返回连接列表').click();
  for (const width of [1366,820,390]) {
    await page.setViewportSize({width,height:850});
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect(await pane.locator('.table-scroll').evaluate(el => el.scrollWidth <= el.clientWidth+1)).toBe(true);
    await expect(rows.nth(1).locator('.identity strong')).toHaveText(state.profiles[1].name);
    await page.screenshot({path:'test-results/connection-'+width+'.png',fullPage:true});
  }
  await pane.getByLabel('业务连接分页页码').selectOption('5');
  await expect(rows.first()).toContainText(state.profiles[80].id);
  await pane.getByLabel('连接状态').selectOption('disabled');
  await expect(rows.first()).toContainText(state.profiles[60].id);
  await pane.getByLabel('查找业务连接').fill('运营中心');
  await expect(rows).toHaveCount(15);
  await expect(rows.first()).toContainText(state.profiles[61].id);
  await pane.getByLabel('连接状态').selectOption('archived');
  await expect(rows).toHaveCount(5);
  await button('清空筛选').click();
  await expect(rows).toHaveCount(20);
  await expect(pane.getByLabel('连接标识',{exact:true})).toHaveValue(state.profiles[1].id);
  expect(state.writes).toEqual([]);
});

test('refresh protects drafts and linked updates require confirmation without displaying credentials', async ({page}) => {
  const {pane,button,state,dialog} = await openConnections(page);
  await button('编辑 reports').click();
  await pane.getByText('查看 1 个关联任务').click();
  await expect(pane.getByText(/订单明细 · daily_orders/)).toBeVisible();
  const name = pane.getByLabel('连接名称');
  await name.fill('待确认的新名称');
  await button('刷新业务连接').click();
  await button('＋ 新建业务连接').click();
  await dialog.getByRole('button',{name:'继续编辑'}).click();
  await expect(name).toHaveValue('待确认的新名称');
  const password = pane.getByLabel('数据库密码',{exact:true});
  await password.fill('fixture-only');
  await button('测试并保存').click();
  await expect(dialog).toContainText('已关联 1 个任务');
  await expect(dialog).not.toContainText('fixture-only');
  expect(state.writes).toEqual([]);
  await dialog.getByRole('button',{name:'确认测试并保存'}).click();
  await expect(pane.getByRole('status')).toContainText('业务连接已保存');
  await expect(password).toHaveValue('');
  await expect(pane).not.toContainText('fixture-only');
  expect(state.writes).toHaveLength(1);
});

test('successful status change with failed refresh retries only the read and keeps deletion guarded', async ({page}) => {
  const {pane,button,state,dialog} = await openConnections(page);
  await button('编辑 reports').click();
  await pane.getByLabel('负责人').fill('编辑中');
  await button('停用连接').click();
  await expect(dialog).toContainText('放弃未保存的修改');
  await dialog.getByRole('button',{name:'取消'}).click();
  await expect(pane.getByLabel('负责人')).toHaveValue('编辑中');
  state.fail=true;
  await button('停用连接').click();
  await dialog.getByRole('button',{name:'确认操作'}).click();
  await expect(pane.getByRole('alert')).toContainText('模拟读取失败');
  await expect(pane.getByRole('status')).toContainText('连接状态已更新');
  await expect(button('停用连接')).toBeDisabled();
  state.fail=false;
  await button('重试刷新').click();
  await expect(button('启用连接')).toBeEnabled();
  await pane.getByLabel('删除连接确认').fill('reports');
  await expect(button('删除已停用连接')).toBeDisabled();
  expect(state.writes).toEqual([{id:'reports',action:'disable',revision:1,confirm:''}]);
});

test('refresh clamps the page and protects an edited draft from a newer server revision', async ({page}) => {
  const {pane,button,rows,state} = await openConnections(page);
  await button('编辑 reports').click();
  await pane.getByLabel('连接名称').fill('本地草稿');
  const pager = pane.getByLabel('业务连接分页页码');
  await pager.selectOption('5');
  state.profiles.splice(24);
  Object.assign(state.profiles[0], {name:'服务器新版本',revision:2});
  await button('刷新业务连接').click();
  await expect(pager).toHaveValue('2');
  await expect(rows).toHaveCount(4);
  await expect(pane.getByLabel('连接名称')).toHaveValue('本地草稿');
  await expect(pane).toContainText('列表中的连接已更新或移除');
  await expect(button('测试并保存')).toBeDisabled();
  await expect(button('停用连接')).toBeDisabled();
  expect(state.writes).toEqual([]);
});
