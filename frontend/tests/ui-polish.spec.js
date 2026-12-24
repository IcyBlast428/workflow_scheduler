import {test, expect} from '@playwright/test';
import {detailTab} from './navigation-helpers.js';
async function login(page, hash = 'tasks') {
  await page.goto('/#' + hash);
  await page.getByLabel('用户名', {exact:true}).fill('admin');
  await page.getByLabel('密码', {exact:true}).fill('browser-test-password');
  await page.getByRole('button', {name:'登录', exact:true}).click();
  await expect(page.locator('.app-shell')).toBeVisible();
}

test('description renders Markdown safely and metadata remains readable on mobile', async ({page}) => {
  const updatedAt = '2026-11-05 08:52:29.546499';
  // Keep the active revision and its history independent of earlier schedule edits.
  const currentVersion = 2;
  await page.route('**/api/taskinfo/detail?*', async route => {
    if (new URL(route.request().url()).searchParams.get('section') === 'versions') {
      return route.fulfill({json:{code:20000, data:[
        {version:currentVersion, changed_by:'admin', changed_at:updatedAt},
        {version:1, changed_by:'admin', changed_at:'2026-11-04 08:52:29.000000'},
      ]}});
    }
    const response = await route.fetch(), body = await response.json();
    body.data.schedule.version = currentVersion;
    body.data.task_description.text = '# 输出说明\n\n- 生成 `report.csv`\n- **保留历史**\n\n```python\nprint("done")\n```\n\n[危险链接](javascript:alert(1))\n\n<img src="/unexpected-image" onerror="window.markdownUnsafe=true"><script>window.markdownUnsafe=true</script><iframe src="/">坏内容</iframe>';
    await route.fulfill({json:body});
  });
  await login(page);
  await page.locator('.task-table tbody tr').filter({hasText:'acceptance__slow'}).locator('.task-name-link').click();
  const document = page.locator('.markdown-content');
  await expect(document.getByRole('heading', {name:'输出说明'})).toBeVisible();
  await expect(document.locator('li')).toHaveCount(2);
  await expect(document.locator('pre code')).toContainText('print("done")');
  await expect(document.locator('.hljs-built_in')).toHaveCount(1);
  await expect(document.locator('script,img,iframe,[onerror],a[href^="javascript:"]')).toHaveCount(0);
  expect(await page.evaluate(() => window.markdownUnsafe)).toBeUndefined();
  const metadata = page.getByLabel('任务配置信息');
  await expect(metadata).toContainText('main.py');
  await expect(metadata).toContainText('调度规则');
  await detailTab(page, '版本历史');
  const history = page.getByRole('tabpanel', {name:'版本历史', exact:true});
  await expect(history.locator('time[title]').filter({hasText:'2026-11-05 08:52:29'})).toHaveAttribute('title', updatedAt);
  const versionList = history.locator('.version-list');
  const configs = versionList.locator('li').filter({hasText:'调度配置'});
  const current = configs.filter({has:page.getByText('v2', {exact:true})});
  const previous = configs.filter({has:page.getByText('v1', {exact:true})});
  await expect(current.locator('.version-state')).toHaveText('当前');
  await expect(current.getByRole('button', {name:'恢复此配置', exact:true})).toHaveCount(0);
  await expect(previous.locator('.version-state')).toHaveText('历史');
  await expect(previous.getByRole('button', {name:'恢复此配置', exact:true})).toBeEnabled();
  await expect(versionList.getByRole('button', {name:'查看版本', exact:true}).first()).toBeEnabled();
  await detailTab(page, '说明与配置');
  await page.setViewportSize({width:390,height:844});
  await expect(metadata).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({path:'test-results/ui-polish-description-mobile.png',fullPage:true});
});

test('task filters remain compact and maintenance controls can be expanded', async ({page}) => {
  await page.setViewportSize({width:1440,height:1000});
  await login(page);
  await expect(page.getByRole('banner').getByRole('heading', { name: '任务列表', exact: true })).toBeVisible();
  await expect(page.locator('.panel-head h2').filter({hasText:'任务列表'})).toHaveCount(0);
  await expect(page.getByLabel('任务列表摘要')).toHaveCount(0);
  await expect(page.getByRole('button', {name:'任务示例', exact:true})).toHaveCount(0);
  const panel=page.locator('.topbar').getByLabel('执行维护模式');
  const trigger = panel.getByRole('button', {name:'维护操作', exact:true});
  await expect(trigger).toBeVisible();
  expect((await trigger.boundingBox()).x).toBeGreaterThan((await page.locator('.page-title').boundingBox()).x);
  await expect(panel.getByRole('button',{name:'进入维护',exact:true})).not.toBeVisible();
  await trigger.click();
  const enter = panel.getByRole('button',{name:'进入维护',exact:true});
  await expect(enter).toBeVisible();
  await enter.press('Escape');
  await expect(enter).toBeHidden();
  await expect(trigger).toBeFocused();
  await expect(page.locator('.task-table')).toBeVisible();
  expect((await page.locator('.task-table').boundingBox()).y).toBeLessThan(450);
  await page.screenshot({path:'test-results/ui-polish-task-list.png',fullPage:true});
});

test('overview opens a right drawer to resolve issues and inspect affected tasks', async ({ page }) => {
  const issue = {key:'config-acceptance__slow', pid:'acceptance__slow', title:'配置未生效', message:'请核对配置。'};
  let resolution;
  await page.route('**/api/taskinfo/attention', route => route.fulfill({json:{code:20000,data:{
    scheduler:{healthy:true}, issues:[{...issue,resolution}],
  }}}));
  await page.route('**/api/admin/operational/issue', route => {
    expect(route.request().postDataJSON()).toEqual({key:issue.key,note:'配置已核对'});
    resolution = {note:'配置已核对',actor:'admin'};
    return route.fulfill({json:{code:20000,data:{}}});
  });
  await page.setViewportSize({width:1440,height:900});
  await login(page, 'dashboard');
  const trigger = page.locator('.topbar').getByRole('button', {name:'待处理 1 项',exact:true});
  const attention = page.getByRole('dialog', {name:'需要处理',exact:true});
  await expect(trigger).toBeVisible();
  await expect(attention).toBeHidden();
  await trigger.click();
  await expect(attention).toHaveClass(/\bmodal-drawer\b/);
  await expect(attention).toContainText(issue.title);
  await expect.poll(async () => {
    const bounds = await attention.boundingBox();
    return Math.abs(bounds.x + bounds.width - 1428);
  }).toBeLessThan(1);
  await page.keyboard.press('Escape');
  await expect(attention).toBeHidden();
  await expect(trigger).toBeFocused();

  await page.setViewportSize({width:390,height:844});
  await trigger.click();
  await expect(attention).toContainText(issue.title);
  expect(await attention.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
  await attention.getByRole('button', {name:'记录处理结果',exact:true}).click();
  await attention.getByLabel('异常处理说明').fill('配置已核对');
  await attention.getByRole('button', {name:'保存处理结果',exact:true}).click();
  await expect(attention).toContainText('配置已核对');
  await attention.getByRole('button', {name:'关闭',exact:true}).click();
  const handled = page.locator('.topbar').getByRole('button', {name:'已处理 1 项',exact:true});
  await expect(handled).toBeVisible();
  await handled.click();
  await expect(attention).toContainText('配置已核对');
  await attention.getByRole('button', {name:'查看任务',exact:true}).click();
  await expect(attention).toBeHidden();
  await expect(page.getByRole('dialog', { name: /任务详情/ })).toBeVisible();
});
