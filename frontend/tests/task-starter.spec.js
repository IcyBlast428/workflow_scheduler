import { test, expect } from '@playwright/test';
import { readFile } from 'node:fs/promises';

async function fixture(page, { path = '/#packages', role = 'admin' } = {}) {
  const target = 'custom/jobs/业务报表/monthly';
  const state = {
    writes: [], reads: [], error: '', directory: target,
    config: { project: 'operations/monthly', target: 'release', enabled: true, shared_paths: [], interval: 300,
      task_roots: ['app/jobs', 'custom/jobs'], tasks: [{ path: 'custom/jobs/业务报表/bound', pid: 'linked' }] },
    changes: Array.from({ length: 100 }, (_, index) => ({
      id: String(index), kind: 'new', pid: 'task_' + index, task_name: '月报 ' + index,
      path: index === 99 ? target : target + '_archive_' + index, file_count: 1,
    })),
  };
  await page.route('**/api/**', route => {
    const req = route.request(), { pathname } = new URL(req.url());
    // The legacy group lookup uses POST for a read.
    if (req.method() !== 'GET' && pathname !== '/api/taskinfo/groups') state.writes.push(pathname);
    else state.reads.push(pathname);
    const reply = data => route.fulfill({ json: { code: 20000, data } });
    if (pathname === '/api/user/info') return reply({ name: 'fixture-' + role, roles: [role], csrf_token: 'fixture-token' });
    if (pathname === '/api/user/health') return reply({ status: 'ok' });
    if (pathname === '/api/user/ready') return reply({ ready: true, scheduler: true, database: true });
    if (pathname === '/api/admin/gitlab-updates/configuration') {
      if (state.error === 'config') return route.fulfill({ status: 503, json: { code: 50000, message: '读取配置失败' } });
      return reply(state.config);
    }
    if (pathname === '/api/admin/gitlab-updates/state') return reply({ enabled: true, count: 0, items: [] });
    if (pathname === '/api/taskinfo/packages/gitlab') return reply({ enabled: true, complete: true, items: state.changes });
    if (pathname === '/api/taskinfo/packages') return reply({ tasks: [] });
    if (pathname === '/api/taskinfo/packages/example') {
      if (state.error === 'legacy') return route.fulfill({ contentType: 'application/zip', body: 'raw' });
      return route.fulfill({ status: 409, json: { code: 50000, message: '该目录已有任务，请检查任务列表和回收站。' } });
    }
    if (pathname === '/api/taskinfo/groups') return reply([]);
    if (pathname === '/api/admin/task-publishing/examples' || pathname === '/api/taskinfo/state') return reply({ items: [], total: 0 });
    return reply({});
  });
  await page.goto(path);
  return state;
}

const starter = page => page.getByRole('region', { name: '从示例接入任务' });
const control = (area, name) => area.getByRole('button', { name, exact: true });

test('从账户菜单生成真实 ZIP，入口位于指定仓库目录且未上传或发布', async ({ page }) => {
  const writes = [];
  page.on('request', req => {
    if (req.method() !== 'GET' && req.url().includes('/api/taskinfo/packages')) writes.push(req.url());
  });
  await page.goto('/#tasks');
  await page.getByLabel('用户名', { exact: true }).fill('admin');
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await control(page, '登录').click();
  await expect(page.locator('.app-shell')).toBeVisible();
  await expect(control(page, '接入任务')).toHaveCount(0);
  await page.getByRole('button', { name: /账户菜单$/ }).click();
  await page.getByRole('menuitem', { name: '任务示例与文档' }).click();
  const panel = starter(page);
  await expect(panel.getByLabel('任务根目录')).toHaveValue('app/jobs');
  await panel.getByLabel('任务分类').fill('数据核对');
  await panel.getByLabel('任务目录名').fill('monthly_report');
  await panel.getByLabel('项目模板').selectOption('nested');
  await expect(panel).toContainText('app/jobs/数据核对/monthly_report/main.py');
  const pending = page.waitForEvent('download');
  await control(panel, '下载任务模板 ZIP').click();
  const zip = await pending;
  expect(zip.suggestedFilename()).toBe('monthly_report-starter.zip');
  const content = await readFile(await zip.path());
  expect(content.readUInt32LE(0)).toBe(0x04034b50);
  expect(content.includes(Buffer.from('app/jobs/数据核对/monthly_report/report_job/main.py'))).toBe(true);
  await expect(panel.getByRole('status')).toContainText('请完成合并');
  const nav = page.getByRole('navigation', { name: '任务接入导航' });
  await control(nav, '编写示例').click();
  await expect(page.getByLabel('查找任务示例')).toBeFocused();
  await control(nav, '项目下载').click();
  await expect(page.getByRole('heading', { name: '完整项目示例' })).toBeInViewport();
  await control(nav, '接入向导').click();
  await expect(panel.getByRole('heading')).toBeInViewport();
  expect(writes).toEqual([]);
});

test('空列表接入任务，按仓库目录精确找到 100 项中的最后一项并保留草稿', async ({ page }) => {
  const state = await fixture(page, { path: '/#tasks' });
  await control(page, '接入第一个任务').click();
  const panel = starter(page);
  await panel.getByLabel('项目模板').selectOption('report_flow');
  await expect(panel.getByLabel('任务目录名')).toHaveValue('report_flow');
  await panel.getByLabel('任务根目录').selectOption('custom/jobs');
  await panel.getByLabel('任务分类').fill('业务报表');
  await panel.getByLabel('任务目录名').fill('monthly');
  await expect(panel).toContainText(state.directory + '/main.py');
  await expect(panel).toContainText('release');
  for (const width of [1440, 820, 390, 320]) {
    await page.setViewportSize({ width, height: 960 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: 'test-results/starter-' + width + '.png' });
  }
  await control(panel, '到任务更新定位目录').click();
  const rows = page.locator('.gitlab-task-row');
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('task_99');
  await expect(page.getByRole('region', { name: '接入任务定位' })).toContainText('已找到此目录');
  await page.screenshot({ path: 'test-results/starter-review.png' });
  await page.goBack();
  await expect(panel.getByLabel('任务目录名')).toHaveValue('monthly');
  await expect(panel.getByLabel('项目模板')).toHaveValue('report_flow');
  await control(panel, '到任务更新定位目录').click();
  await control(page, '取消目录定位').click();
  await expect(rows).toHaveCount(10);
  await expect(page).toHaveURL(/#gitlab$/);
  expect(state.writes).toEqual([]);
});

test('校验路径与绑定，旧版下载和冲突不报告成功，配置失败仍可查阅文档', async ({ page }) => {
  const state = await fixture(page);
  const panel = starter(page), download = control(panel, '下载任务模板 ZIP');
  const folder = panel.getByLabel('任务目录名');
  await panel.getByLabel('任务根目录').selectOption('custom/jobs');
  await panel.getByLabel('任务分类').fill('业务报表');
  for (const name of ['../a', 'C:\\test', '_hidden', 'bound']) {
    await folder.fill(name);
    await expect(download).toBeDisabled();
  }
  await folder.fill('valid');
  await download.click();
  await expect(panel.getByRole('alert')).toContainText('回收站');
  state.error = 'legacy';
  await download.click();
  await expect(panel.getByRole('alert')).toContainText('只支持原始示例包');
  await expect(panel).not.toContainText('已请求下载');
  state.error = 'config';
  await control(panel, '刷新仓库设置').click();
  await expect(panel).toContainText('读取配置失败');
  await expect(download).toBeHidden();
  await expect(page.getByRole('link', { name: '下载文件输出示例 ZIP' })).toBeVisible();
  state.error = '';
  await control(panel, '刷新仓库设置').click();
  await expect(folder).toHaveValue('valid');
  await expect(download).toBeEnabled();
  expect(state.writes).toEqual([]);
});

test('普通用户的空列表不显示接入入口，不读取仓库设置', async ({ page }) => {
  const state = await fixture(page, { path: '/#tasks', role: 'viewer' });
  await expect(page.getByText('暂无任务', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: /接入/ })).toHaveCount(0);
  expect(state.reads).not.toContain('/api/admin/gitlab-updates/configuration');
});
