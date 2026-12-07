import { test, expect } from '@playwright/test';

async function login(page, hash) {
  await page.goto('/#' + hash);
  await page.getByLabel('用户名', { exact: true }).fill('admin');
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await expect(page.locator('.app-shell')).toBeVisible();
}
async function pendingTask(page) {
  let reads = 0;
  await page.route('**/api/taskinfo/packages/gitlab', route => {
    reads++;
    return route.fulfill({ json: { code: 20000, data: { enabled: true, complete: true, checked_at: Date.now() / 1000, items: [
      { id: 'new-task', pid: 'new-task', kind: 'new', task_name: '新任务检查', group_name: 'mailPush', folder_name: 'original', sha: 'a'.repeat(40), file_count: 1, blocked: false },
    ] } } });
  });
  await page.route('**/api/admin/gitlab-updates/state*', route => route.fulfill({ json: { code: 20000, data: {
    enabled: true, scanning: false, checked_at: Date.now() / 1000, pending_merge: 0, pending_release: 0, count: 0,
    items: [], warnings: ['未设置平台部署基线，暂不比较平台已部署版本；任务发现与发布不受影响。'],
  } } }));
  return () => reads;
}

test('pending GitLab changes open from Code Updates instead of the task list footer', async ({ page }) => {
  const reads = await pendingTask(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await login(page, 'tasks');
  await expect(page.locator('.task-table')).toBeVisible();
  await expect(page.getByRole('button', { name: '查看连接与检查状态', exact: true })).toHaveCount(0);
  await page.getByRole('navigation', { name: '工作区导航' }).getByRole('button', { name: '代码更新', exact: true }).click();
  await expect(page).toHaveURL(/#gitlab$/);
  const pending = page.getByRole('region', { name: '待审查任务', exact: true });
  await expect(pending).toContainText('新任务检查');
  await expect(pending.getByRole('button', { name: '审查并发布', exact: true })).toBeEnabled();
  const before = reads();
  await page.evaluate(() => window.dispatchEvent(new Event('wfs:task-releases-refresh')));
  await expect.poll(reads).toBeGreaterThan(before);
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test('task list pagination stays reachable without the GitLab footer', async ({ page }) => {
  await page.route('**/api/taskinfo/state?*', async route => {
    const response = await route.fetch();
    const payload = await response.json();
    const task = payload.data.items[0];
    payload.data.items = Array.from({ length: 20 }, (_, index) => ({
      ...task, id: `fixture_${index + 1}`, name: `示例任务 ${index + 1}`,
    }));
    payload.data.total = 25;
    await route.fulfill({ response, json: payload });
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await login(page, 'tasks');
  await expect(page.locator('.task-table tbody tr')).toHaveCount(20);
  const pagination = page.locator('.pagination');
  for (const [width, height] of [[1440, 900], [390, 844], [320, 700]]) {
    await page.setViewportSize({ width, height });
    const next = pagination.getByRole('button', { name: '下一页', exact: true });
    await next.scrollIntoViewIfNeeded();
    await expect(next).toBeInViewport();
    await expect(next).toBeEnabled();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
});

test('a missing deployment baseline keeps pending tasks available to publish', async ({ page }) => {
  await pendingTask(page);
  await login(page, 'gitlab');
  await expect(page.getByText('暂无版本差异', { exact: true })).toBeVisible();
  const pending = page.getByRole('region', { name: '待审查任务', exact: true });
  await expect(pending).toContainText('新任务检查');
  await expect(pending.getByRole('button', { name: '审查并发布', exact: true })).toBeVisible();
});

test('recent results default to ten and remember a changed count after reload', async ({ page }) => {
  await page.route('**/api/taskinfo/matrix-recent*', route => route.fulfill({ json: { code: 20000, data: {
    limit: Number(new URL(route.request().url()).searchParams.get('limit')), tasks: [{ pid: 'example', name: '示例', group: '测试', records: [] }],
  } } }));
  await login(page, 'matrix?tab=recent');
  const count = page.getByRole('combobox', { name: '执行次数', exact: true });
  await expect(count).toHaveValue('10');
  await expect(page.locator('.recent-cell')).toHaveCount(10);
  await count.selectOption('25');
  await expect(page.locator('.recent-cell')).toHaveCount(25);
  await page.reload();
  await expect(count).toHaveValue('25');
  await expect(page.locator('.recent-cell')).toHaveCount(25);
});
