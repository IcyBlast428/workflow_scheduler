import { test, expect } from '@playwright/test';

async function fixture(page, loggedIn = true) {
  const state = { loggedIn, message: '已提交请求', calls: 0 };
  const row = { id:'daily', name:'日报', schedule_configured:true, state:'true', max_instances:1 };
  const responses = {
    '/api/user/health': { status:'ok' }, '/api/user/ready': { ready:true },
    '/api/user/info': { name:'tester', roles:['admin'], csrf_token:'test-token' },
    '/api/taskinfo/groups': [], '/api/taskinfo/state': { items:[row], total:1 },
    '/api/taskinfo/detail': { pid:row.id, task_name:row.name, permissions:['schedule'], runs:[] },
    '/api/taskinfo/events': { task_revision:1, logs:{ revision:1 } },
  };
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    const reply = data => route.fulfill({ json:{ code:20000, data } });
    if (path === '/api/user/info' && !state.loggedIn)
      return route.fulfill({ status:401, json:{ code:50008, message:'请登录' } });
    if (path === '/api/user/login')
      return route.fulfill({ status:401, json:{ code:50000, message:'用户名或密码错误' } });
    if (path === '/api/taskinfo/call_task') {
      state.calls++;
      return reply({ message:state.message });
    }
    return reply(responses[path] || {});
  });
  await page.goto('/#tasks');
  return state;
}

test('登录反馈关联表单并保留用户名，修正输入后清除提示', async ({ page }) => {
  await page.setViewportSize({ width:360, height:740 });
  await fixture(page, false);
  const name = page.getByLabel('用户名'), password = page.getByLabel('密码');
  await name.fill('tester');
  await password.fill('test-input');
  await password.press('Enter');
  await expect(page.getByRole('alert')).toContainText('用户名或密码错误');
  await expect(password).toHaveAccessibleDescription(/用户名或密码错误/);
  await expect(name).toHaveValue('tester');
  await expect(password).toHaveValue('');
  await expect(password).toBeFocused();
  await expect(page.locator('.toast')).toHaveCount(0);
  await password.fill('changed');
  await expect(page.getByRole('alert')).toHaveCount(0);
});

test('键盘跳过导航，左右键切换详情页签，关闭详情后焦点回到任务', async ({ page }) => {
  await fixture(page);
  const link = page.locator('.task-table .task-name-link');
  await expect(link).toBeVisible();
  const skip = page.getByRole('button', { name:'跳过导航，进入主内容' });
  await expect(skip).toHaveCSS('clip-path', 'inset(50%)');
  await page.keyboard.press('Tab');
  await expect(skip).toBeFocused();
  await expect(skip).toHaveCSS('clip-path', 'none');
  await skip.press('Enter');
  await expect(page.getByRole('main')).toBeFocused();
  await expect(skip).toHaveCSS('clip-path', 'inset(50%)');
  await page.keyboard.press('Tab');
  await expect(page.locator('#taskname')).toBeFocused();
  await link.press('Enter');
  const dialog = page.locator('.task-workbench');
  const tabs = dialog.getByRole('tablist', { name:'详情内容' });
  await expect(dialog.getByLabel('任务运行摘要')).toBeVisible();
  const selected = tabs.getByRole('tab', { name:'说明与配置' });
  await expect(selected).toHaveAttribute('aria-selected', 'true');
  const indicator = await selected.evaluate(el => getComputedStyle(el).borderBottomColor);
  expect(indicator).not.toBe('rgba(0, 0, 0, 0)');
  await selected.hover();
  await expect(selected).toHaveCSS('border-bottom-color', indicator);
  await selected.press('ArrowLeft');
  await expect(tabs.getByRole('tab', { name:'操作记录' })).toBeFocused();
  await page.keyboard.press('Home');
  await expect(tabs.getByRole('tab', { name:'说明与配置' })).toBeFocused();
  await page.keyboard.press('End');
  await expect(tabs.getByRole('tab', { name:'操作记录' })).toBeFocused();
  await page.keyboard.press('ArrowRight');
  await expect(tabs.getByRole('tab', { name:'说明与配置' })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(dialog.getByRole('button', { name:'刷新详情' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(link).toBeFocused();
});

test('重复提示合并，聚焦期间暂停消失，长文本在手机内可关闭', async ({ page }) => {
  await page.setViewportSize({ width:390, height:844 });
  await page.clock.install();
  const state = await fixture(page);
  const run = page.getByRole('button', { name:'手动执行', exact:true });
  const stack = page.locator('.toast-root'), rows = stack.locator('.toast.success');
  await run.click();
  await expect(rows).toHaveCount(1);
  await run.click();
  await expect(rows).toContainText('2 次');
  const dismiss = stack.getByRole('button', { name:'关闭提示 任务已排队' });
  await dismiss.focus();
  await page.clock.fastForward(9000);
  await expect(rows).toHaveCount(1);
  await dismiss.press('Escape');
  await expect(rows).toHaveCount(0);
  // Move off the delivery area so no hovered notification is pinned during eviction.
  await page.mouse.move(1, 1);
  for (let n = 1; n <= 4; n++) {
    state.message = '反馈' + n + 'abc'.repeat(100);
    // Keep keyboard focus on the action even when a prior toast is over the same area.
    await expect(run).toBeEnabled();
    await run.press('Enter');
    await expect(rows.last()).toContainText(state.message);
  }
  expect(state.calls).toBe(6);
  await expect(rows).toHaveCount(3);
  await expect(rows.first()).toContainText('反馈2');
  // The entrance transform temporarily contributes to scrollHeight. Measure
  // the settled stack without disabling motion or advancing dismissal timers.
  await stack.evaluate(async node => {
    await Promise.all(node.getAnimations({subtree:true}).map(animation => animation.finished));
  });
  await page.screenshot({ path:'test-results/interaction-toast.png' });
  const bounds = await stack.evaluate(node => ({
    width:node.clientWidth, height:node.clientHeight, contentWidth:node.scrollWidth, contentHeight:node.scrollHeight,
    left:node.getBoundingClientRect().left, bottom:node.getBoundingClientRect().bottom,
    cards:[...node.children].map(card => [card.clientWidth,card.clientHeight,card.scrollHeight]),
  }));
  expect(bounds.contentWidth, JSON.stringify(bounds)).toBeLessThanOrEqual(bounds.width);
  expect(bounds.contentHeight, JSON.stringify(bounds)).toBeLessThanOrEqual(bounds.height + 1);
  expect(bounds.left).toBeGreaterThanOrEqual(0);
  expect(bounds.bottom).toBeLessThanOrEqual(844);
  await expect(dismiss.last()).toBeInViewport();
  await dismiss.last().click();
  await expect(rows).toHaveCount(2);
  await rows.first().hover();
  await page.clock.fastForward(9000);
  await expect(rows).toHaveCount(1);
  await page.mouse.move(1, 1);
  await page.clock.fastForward(9000);
  await expect(rows).toHaveCount(0);
});
