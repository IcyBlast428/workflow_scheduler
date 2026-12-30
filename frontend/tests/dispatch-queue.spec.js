import { test, expect } from '@playwright/test';

test('queue shows scheduler capacity, minute totals and missing measurements', async ({page}) => {
  const report = {live:true, incomplete:false, minutes:15, observed_minutes:2,
    limits:{max_active:4,start_interval_ms:1000,starts_per_minute:60},
    totals:{planned:75,started:60,expired:0},delay_p95_ms:3250,
    rows:[
      {minute:1002,observed:true,planned:0,started:2,expired:0,delay_p95_ms:3250},
      {minute:1001,observed:true,planned:75,started:58,expired:0,delay_p95_ms:3100},
      {minute:1000,observed:false,planned:0,started:0,expired:0,delay_p95_ms:null}
    ]};
  await page.route('**/api/admin/operational/dispatch*', route => route.fulfill({
    json:{code:20000,status:'success',data:{counts:{merged:4},items:[],page:1,total:0,
      disk_free_mb:2048,long_active:1,max_long_active:2,
      backlog:{live:true,occupied:85,maximum:100,peak:87,growth_5m:23,warning:'达到 80% 预警线'},
      capacity:new URL(route.request().url()).searchParams.get('capacity') === '1' ? report : null}}
  }));
  await page.setViewportSize({width:390,height:844});
  await page.goto('/#matrix?tab=queue');
  await page.getByLabel('用户名',{exact:true}).fill('admin');
  await page.getByLabel('密码',{exact:true}).fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  const panel = page.getByRole('region',{name:'自动计划容量'});
  const toggle = page.getByRole('button',{name:'容量详情',exact:true});
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(panel).toBeHidden();
  await expect(page.getByRole('alert').filter({hasText:'积压预警'})).toBeVisible();
  await toggle.press('Enter');
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(panel).toBeVisible();
  await expect(panel).toContainText('理论上限 60 次/分');
  await expect(panel).toContainText('1 个已结束的分钟');
  await panel.locator('summary').click();
  const rows = panel.locator('tbody tr');
  await expect(rows.nth(1).locator('td').nth(1)).toHaveText('75');
  await expect(rows.last().locator('td').nth(2)).toHaveText('—');
  await expect(page.getByLabel('积压趋势')).toContainText('85 / 100');
  await expect(page.getByLabel('积压趋势')).toContainText('+23');
  await expect(page.getByLabel('积压趋势')).toContainText('1 / 2');
  await expect(page.getByRole('alert').filter({hasText:'积压预警'})).toContainText('80%');
  await page.getByRole('button',{name:'24 小时已合并 4 次'}).click();
  await expect(page.getByLabel('请求状态',{exact:true})).toHaveValue('merged');
  Object.assign(report.limits, {interval_mode:'adaptive', adaptive_min_ms:250,
    max_active:10, interval_reason:'主机负载偏高'});
  await page.reload();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(rows.nth(1)).toBeVisible();
  await expect(panel).toContainText('自适应间隔 1000 ms');
  await expect(panel).toContainText('最短间隔 250 ms · 主机负载偏高');
  await expect(panel).not.toContainText('1 个已结束的分钟');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await toggle.click();
  await expect(panel).toBeHidden();
  await page.reload();
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(panel).toBeHidden();
});

test('queue settings save, validate, reload and fit a narrow viewport', async ({page}) => {
  const faults=[];page.on('pageerror',e=>faults.push(e.message));
  await page.goto('/#admin');
  await page.getByLabel('用户名',{exact:true}).fill('admin');
  await page.getByLabel('密码',{exact:true}).fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  const settings=page.locator('.dispatch-settings');
  await settings.locator('summary').click();
  await expect(settings.getByLabel('全局并发名额')).toHaveValue('4');
  await expect(settings.getByLabel('启动间隔模式')).toHaveValue('fixed');
  await settings.getByLabel('相邻进程启动间隔').fill('750');
  await settings.getByLabel('启动间隔模式').selectOption('adaptive');
  await expect(settings.getByLabel('自适应最短间隔')).toHaveValue('250');
  await expect(settings).toContainText('理论上限 240 次/分');
  await settings.getByLabel('自适应最短间隔').selectOption('500');
  await settings.getByLabel('全局并发名额').fill('10');
  await expect(settings.getByLabel('长任务并发上限')).toHaveValue('0');
  await expect(settings.getByLabel('数据盘最低剩余空间')).toHaveValue('0');
  await settings.getByLabel('长任务并发上限').fill('1');
  await settings.getByLabel('排队容量使用率').fill('90');
  await settings.getByLabel('数据盘最低剩余空间').fill('256');
  await settings.getByRole('button',{name:'保存排队策略'}).click();
  await expect(settings.getByRole('status').filter({hasText:'排队策略已保存'})).toBeVisible();
  await page.reload();await settings.locator('summary').click();
  await expect(settings.getByLabel('全局并发名额')).toHaveValue('10');
  await expect(settings.getByLabel('启动间隔模式')).toHaveValue('adaptive');
  await expect(settings.getByLabel('自适应最短间隔')).toHaveValue('500');
  await expect(settings.getByLabel('CPU 高负载阈值')).toHaveValue('85');
  await expect(settings).toContainText('理论上限 120 次/分');
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await settings.getByLabel('自适应最短间隔').selectOption('250');
  await settings.getByLabel('启动间隔模式').selectOption('fixed');
  await expect(settings.getByLabel('相邻进程启动间隔')).toHaveValue('750');
  await settings.getByLabel('相邻进程启动间隔').fill('1000');
  await expect(settings.getByLabel('长任务并发上限')).toHaveValue('1');
  await expect(settings.getByLabel('排队容量使用率')).toHaveValue('90');
  await expect(settings.getByLabel('数据盘最低剩余空间')).toHaveValue('256');
  await settings.getByLabel('长任务并发上限').fill('0');
  await settings.getByLabel('数据盘最低剩余空间').fill('0');
  await settings.getByLabel('排队容量使用率').fill('80');
  await settings.getByLabel('主机持续高负载时暂缓启动').check();
  await expect(settings.getByLabel('CPU 暂缓阈值（%）')).toHaveValue('85');
  await settings.getByLabel('主机持续高负载时暂缓启动').uncheck();
  await settings.getByLabel('全局并发名额').fill('4');
  await settings.getByRole('button',{name:'保存排队策略'}).click();
  await page.setViewportSize({width:390,height:844});
  await expect(settings.getByRole('status').filter({hasText:'排队策略已保存'})).toBeVisible();
  await page.reload();await settings.locator('summary').click();
  await expect(settings.getByLabel('启动间隔模式')).toHaveValue('fixed');
  await expect(settings.getByLabel('相邻进程启动间隔')).toHaveValue('1000');
  await expect(settings.getByRole('button',{name:'保存排队策略'})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  expect(faults).toEqual([]);
});

test('停机漏调需要明确确认，取消后不提交', async ({page}) => {
  const item = {id:'gap_schedule_001',pid:'acceptance__slow',kind:'missed',status:'expired',
    task_name:'停机测试',confirmable:true,created_at:'2026-12-17 09:30:00',
    due_at:'2026-12-17 09:00:00',message:'停机期间错过 2 次，最近计划 2026-12-17 09:00:00。'};
  const submitted = [];
  await page.route('**/api/admin/operational/dispatch*', route => route.fulfill({
    json:{code:20000,status:'success',data:{counts:{expired:1},items:[item],page:1,total:1}}
  }));
  await page.route('**/api/admin/operational/requests*', route => {
    submitted.push(route.request().postDataJSON());
    return route.fulfill({json:{code:20000,status:'success',data:{id:'schedule_001'}}});
  });
  await page.goto('/#matrix?tab=queue');
  await page.getByLabel('用户名',{exact:true}).fill('admin');
  await page.getByLabel('密码',{exact:true}).fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  const retry = page.getByRole('button',{name:'确认补跑最近一次'});
  await retry.click();
  const confirm = page.locator('.confirm-modal');
  await expect(confirm).toContainText('最近一次');
  await page.keyboard.press('Escape');
  await expect(confirm).toBeHidden();
  expect(submitted).toHaveLength(0);
  await retry.click();
  await confirm.getByRole('button',{name:'提交补跑'}).click();
  await expect.poll(()=>submitted.length).toBe(1);
  expect(submitted[0]).toMatchObject({action:'confirm_missed',id:item.id});
});
