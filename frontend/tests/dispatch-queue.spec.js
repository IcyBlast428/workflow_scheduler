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
    json:{code:20000,status:'success',data:{counts:{},items:[],page:1,total:0,
      capacity:new URL(route.request().url()).searchParams.get('capacity') === '1' ? report : null}}
  }));
  await page.setViewportSize({width:390,height:844});
  await page.goto('/#matrix?tab=queue');
  await page.getByLabel('用户名',{exact:true}).fill('admin');
  await page.getByLabel('密码',{exact:true}).fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  const panel = page.getByRole('region',{name:'自动计划容量'});
  await expect(panel).toContainText('理论上限 60 次/分');
  await expect(panel).toContainText('1 个已结束的分钟');
  await panel.locator('summary').click();
  const rows = panel.locator('tbody tr');
  await expect(rows.nth(1).locator('td').nth(1)).toHaveText('75');
  await expect(rows.last().locator('td').nth(2)).toHaveText('—');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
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
  await settings.getByLabel('全局并发名额').fill('2');
  await settings.getByRole('button',{name:'保存排队策略'}).click();
  await expect(settings.getByRole('status').filter({hasText:'排队策略已保存'})).toBeVisible();
  await page.reload();await settings.locator('summary').click();
  await expect(settings.getByLabel('全局并发名额')).toHaveValue('2');
  await settings.getByLabel('主机持续高负载时暂缓启动').check();
  await expect(settings.getByLabel('CPU 暂缓阈值（%）')).toHaveValue('85');
  await settings.getByLabel('主机持续高负载时暂缓启动').uncheck();
  await settings.getByLabel('全局并发名额').fill('4');
  await settings.getByRole('button',{name:'保存排队策略'}).click();
  await page.setViewportSize({width:390,height:844});
  await expect(settings.getByRole('button',{name:'保存排队策略'})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  expect(faults).toEqual([]);
});
