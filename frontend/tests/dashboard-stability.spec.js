import {test,expect} from '@playwright/test';
async function login(page){
 await page.goto('/#dashboard');await page.getByLabel('用户名',{exact:true}).fill('admin');await page.getByLabel('密码',{exact:true}).fill('browser-test-password');await page.getByRole('button',{name:'登录',exact:true}).click();await expect(page.locator('.app-shell')).toBeVisible();
}

test('mobile overview shows new attention in the header without moving its content', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const now = new Date();
  await page.clock.install({time:now});
  await page.clock.pauseAt(now);
  let checks = 0, releaseCheck;
  const queueReads = [];
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/admin/operational/dispatch') queueReads.push(request.url());
  });
  await page.route('**/api/taskinfo/attention', async route => {
    checks++;
    if (checks > 1) await new Promise(resolve => { releaseCheck = resolve; });
    const healthy = checks === 1;
    const issues = healthy ? [] : [{key:'config-test',title:'配置异常',message:'请核对配置。'}];
    await route.fulfill({json:{code:20000,data:{scheduler:{healthy},database:'GaussDB',issues}}});
  });
  const dashboardResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/taskinfo/dashboard');
  const firstCheck = page.waitForResponse(response => new URL(response.url()).pathname === '/api/taskinfo/attention');
  await login(page);
  const response = await dashboardResponse;
  expect(new URL(response.url()).searchParams.get('compact')).toBe('true');
  await response.finished();
  await (await firstCheck).finished();
  const summary = page.locator('.dashboard-summary');
  const resources = page.locator('.dashboard-resources');
  const trigger = page.locator('.topbar').getByRole('button', {name: /^待处理 /});
  const drawer = page.getByRole('dialog', {name:'需要处理',exact:true});
  await expect(summary.locator('.metric-card').first()).toBeEnabled();
  await expect(resources).toBeVisible();
  await expect(trigger).toHaveCount(0);
  const summaryTop = (await summary.boundingBox()).y;
  const resourcesTop = (await resources.boundingBox()).y;
  const secondCheck = page.waitForResponse(response => new URL(response.url()).pathname === '/api/taskinfo/attention');
  await page.clock.fastForward(30001);
  try {
    await expect.poll(() => checks).toBe(2);
    await expect(trigger).toHaveCount(0);
    await expect(drawer).toBeHidden();
    expect((await resources.boundingBox()).y).toBe(resourcesTop);
    expect(queueReads).toEqual([]);
  } finally {
    releaseCheck?.();
  }
  await (await secondCheck).finished();
  await expect(trigger).toHaveAccessibleName('待处理 2 项');
  await expect(drawer).toBeHidden();
  expect((await summary.boundingBox()).y).toBe(summaryTop);
  expect((await resources.boundingBox()).y).toBe(resourcesTop);
});

test('health indicators live above Admin without normal labels or an effects switch',async({page})=>{
 await page.setViewportSize({width:1440,height:900});
 await page.addInitScript(()=>localStorage.setItem('wfs:low-effects','true'));
 await login(page);
 const status=page.locator('.sidebar-account').getByRole('status',{name:'服务状态'});
 await expect(status.locator('[data-status="ready"]')).toHaveCount(3);await expect(status).not.toContainText('正常');
 await expect(page.getByRole('banner').getByRole('status',{name:'服务状态'})).toHaveCount(0);
 await expect(page.getByRole('button',{name:/简化特效|恢复特效/})).toHaveCount(0);
 expect(await page.evaluate(()=>localStorage.getItem('wfs:low-effects'))).toBeNull();
 const statusBounds=await status.boundingBox(),accountBounds=await page.getByRole('button',{name:/账户菜单$/}).boundingBox();expect(statusBounds.y+statusBounds.height).toBeLessThanOrEqual(accountBounds.y);
 expect((await status.getByLabel('接口：正常',{exact:true}).boundingBox()).y).toBe((await status.getByLabel('调度器：正常',{exact:true}).boundingBox()).y);
 await page.screenshot({path:'test-results/dashboard-health-desktop.png',fullPage:true});
 await page.getByRole('button',{name:'收起导航',exact:true}).click();await expect(status).toBeVisible();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
 await page.setViewportSize({width:390,height:844});await expect(status).toBeVisible();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);await page.screenshot({path:'test-results/dashboard-health-mobile.png',fullPage:true});
});

test('overview counters wait for data and open tasks using their own filters', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  const waitForDashboard = async route => {
    await gate;
    await route.continue();
  };
  await page.route('**/api/taskinfo/dashboard*', waitForDashboard);
  await page.route('**/api/taskinfo/attention', waitForDashboard);
  await login(page);
  const cards = page.locator('.dashboard-summary .metric-card');
  try {
    await expect(cards.locator('strong')).toHaveText(['—', '—', '—', '—']);
    await expect(cards.first()).toBeDisabled();
    await expect(page.getByRole('heading', { name: '最近执行记录' })).toHaveCount(0);
    await expect(page.getByRole('button', {name: /^待处理 /})).toHaveCount(0);
    await expect(page.getByRole('dialog', {name:'需要处理',exact:true})).toBeHidden();
  } finally {
    release();
  }
  await expect(cards.first().locator('strong')).toHaveText(/^[1-9]/);
  await expect(page.getByRole('heading', { name: '最近执行记录' })).toHaveCount(0);

  const nav = page.getByRole('navigation', { name: '工作区导航' });
  await nav.getByRole('button', { name: '任务列表', exact: true }).click();
  await expect(page.locator('.task-name-link').first()).toBeVisible();
  await page.locator('#taskname').fill('ui-review-no-match');
  await page.getByRole('button', { name: '搜索', exact: true }).click();
  await expect(page.getByText('没有匹配的任务', { exact: true })).toBeVisible();
  await nav.getByRole('button', { name: '总览', exact: true }).click();
  const total = await cards.first().locator('strong').innerText();
  await cards.first().click();
  await expect(page.locator('#taskname')).toHaveValue('');
  await expect(page.locator('.pagination')).toContainText(`共 ${total} 条`);
  await expect(page.locator('.task-name-link').first()).toBeVisible();
  await page.reload();
  await expect(page.locator('#taskname')).toHaveValue('');
  await expect(page.locator('.task-name-link').first()).toBeVisible();

  await nav.getByRole('button', { name: '任务列表', exact: true }).click();
  await expect(page.locator('#taskname')).toHaveValue('ui-review-no-match');
  await expect(page.getByText('没有匹配的任务', { exact: true })).toBeVisible();
});

test('cluster overview shows placement, fits mobile and opens the selected execution', async ({page}) => {
  const runId = 'a'.repeat(32);
  await page.setViewportSize({width:1440,height:900});
  await page.route('**/api/taskinfo/dashboard?*', route => route.fulfill({json:{code:20000,data:{
    summary:{total:1,pending:1}, cluster:{
      leader:'worker-a', pending:1, nodes:[
        {name:'worker-a',online:true,resources:{cpu:81.5,memory:40,scope:'host'},runs:[]},
        {name:'worker-b',online:true,resources:{cpu:0,memory:92,scope:'cgroup'},
          runs:[{run_id:runId,task_name:'正在生成月报',start_time:'2026-12-10 14:00:02'}]},
        {name:'worker-c',online:false,resources:{cpu:99,memory:99,scope:'host'},runs:[]},
      ],
    },
  }}}));
  await login(page);
  const cluster = page.getByRole('region', {name:'集群运行',exact:true});
  const nodes = cluster.getByRole('article');
  await expect(cluster).toContainText('在线 2/3');
  await expect(cluster).toContainText('待启动 1');
  await expect(cluster.locator('.cluster-hub')).toContainText('节点 A');
  await expect(nodes.nth(0)).toContainText('暂无运行任务');
  await expect(nodes.nth(2)).toContainText('未在线');
  await expect(nodes.nth(0).locator('.load-elevated dd')).toHaveText('81.5%');
  await expect(nodes.nth(1).locator('.load-high dd')).toHaveText('92%');
  await expect(nodes.nth(1).locator('.node-load dd').first()).toHaveText('0%');
  await expect(nodes.nth(2).locator('.node-load dd')).toHaveText(['—', '—']);
  const run = nodes.nth(1).getByRole('button',{name:/正在生成月报/});
  await expect(run).toContainText('14:00:02');
  expect((await nodes.nth(0).boundingBox()).y).toBe((await nodes.nth(1).boundingBox()).y);

  await page.setViewportSize({width:390,height:844});
  expect((await nodes.nth(0).boundingBox()).y).toBeLessThan((await nodes.nth(1).boundingBox()).y);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  const executionRead = page.waitForRequest(request => {
    const url = new URL(request.url());
    return url.pathname === '/api/taskinfo/run' && url.searchParams.get('run_id') === runId;
  });
  await run.click();
  await executionRead;
  await expect(page.locator('.execution-modal')).toBeVisible();
});
