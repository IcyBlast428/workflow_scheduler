import { test, expect } from '@playwright/test';

const pid = 'report';
const active = 'a'.repeat(32), target = 'b'.repeat(32), previous = 'c'.repeat(32);
const deepFile = 'archive/' + 'long-folder-'.repeat(18) + '/report.py';

async function openHistory(page, { blockTrial = false, failRefresh = false, paged = false } = {}) {
  const actions = [];
  const task = { pid, task_name: '每日汇总', revision: 5, active_version: active };
  const versions = [
    { version: target, actor: 'candidate-owner', status: 'ready', created_at: '2026-11-18 09:00:00' },
    { version: active, status: 'applied', published_at: '2026-11-17 09:00:00' },
    ...Array.from({ length: 25 }, (_, i) => ({ version: 'past-' + i, status: 'applied', published_at: '2026-11-15 09:00:00' })),
    { version: previous, status: 'applied', published_at: '2026-11-13 09:00:00', publish_reason: '月底结账' },
  ];
  const paths = ['main.py', 'failed.py', deepFile, ...Array.from({ length: 85 }, (_, i) => 'data-' + i + '.py')];
  let rejectFile = true;
  await page.route('**/api/**', route => {
    const { pathname, searchParams } = new URL(route.request().url());
    const reply = data => route.fulfill({ json: { code: 20000, data } });
    const fail = message => route.fulfill({ status: 503, json: { code: 50300, message } });
    if (pathname === '/api/taskinfo/packages/action') {
      const action = route.request().postDataJSON();
      actions.push(action);
      task.active_version = action.version;
      task.revision++;
      return reply(task);
    }
    if (pathname === '/api/taskinfo/packages') {
      if (actions.length && failRefresh) {
        failRefresh = false;
        return fail('版本读取暂不可用');
      }
      if (paged) {
        if (searchParams.get('before') === 'cursor') return reply({ task, versions:[versions[1], versions.at(-1)] });
        return reply({task, versions:versions.filter(item => ![active,previous].includes(item.version)), next_cursor:'cursor'});
      }
      return reply({ task, versions });
    }
    if (pathname === '/api/taskinfo/packages/preview') {
      const path = searchParams.get('path');
      const base = { against_version: task.active_version, current_revision: task.revision };
      if (path === 'failed.py' && rejectFile) {
        rejectFile = false;
        return fail('差异暂不可用');
      }
      if (path === deepFile) return reply({ ...base, current_revision: 6, diff: '+wrong-baseline' });
      if (path) return reply({ ...base, diff: '+' + path });
      const release = versions.find(item => item.version === searchParams.get('version'));
      return reply({
        ...base, release: { ...release, main_file: 'main.py', manifest: paths.map(path => ({ path })) },
        changes: paths.map(path => ({ path, kind: 'modified' })),
        preflight: { entry_present: true, entry: 'main.py', environment_ready: true, active_instances: 2,
          schedule_enabled: true, next_run_time: '2026-11-20 12:00:00',
          execution_counts: paged ? null : {pending:8, dispatching:3, queued:2, running:1},
          dependency_origin:{source:'file',requirements:[]},previous_additions:['openpyxl>=3.1'] },
        gates: { environment: 'test', window_open: true, require_trial: blockTrial, trial: { passed: false } },
      });
    }
    const fixtures = {
      '/api/user/info': { name: 'owner', roles: ['maintainer'], task_access: { capabilities: ['publish'] }, csrf_token: 'test' },
      '/api/user/ready': { ready: true },
      '/api/user/health': { status: 'ok' },
      '/api/taskinfo/detail': { pid, task_name: task.task_name, permissions: ['publish'], runs: [] },
      '/api/ai/result': { status: 'missing' },
      '/api/ai/status': { status: 'unavailable', retry_after: 30 },
    };
    return reply(fixtures[pathname] || {});
  });
  await page.goto('/#matrix?pid=' + pid + '&detail=history');
  const dialog = page.locator('.task-workbench');
  await dialog.locator('.version-list li').filter({hasText:'candidate-owner'}).getByRole('button',{name:'查看版本'}).click();
  const preview = dialog.getByLabel('发布版本预览');
  await expect(preview).toBeVisible();
  const button = name => dialog.getByRole('button', { name, exact: true });
  return { dialog, preview, button, actions };
}

test('release impact separates evidence and keeps actions in reach when reviewing files', async ({page}) => {
  const {dialog,button,actions} = await openHistory(page);
  const summary = dialog.getByLabel('发布检查摘要');
  await expect(summary).toContainText('2026-11-20 12:00:00');
  await expect(summary).toContainText('main.py');
  await expect(summary).toContainText('需人工确认');
  await expect(summary).toContainText('可选 · 无成功记录');
  await expect(summary).toContainText('等待派发 8');
  await expect(summary).toContainText('运行中 1');
  await expect(dialog.locator('.dependency-changes')).toContainText('未包含 openpyxl>=3.1');
  for (const width of [1366, 390, 320]) {
    await page.setViewportSize({width,height:width === 320 ? 568 : 768});
    await summary.getByRole('button',{name:/查看文件差异/}).click();
    await expect(dialog.locator('.file-controls')).toBeFocused();
    await expect(dialog.locator('.file-controls')).toBeInViewport();
    await expect(button('刷新发布检查')).toBeInViewport();
    await expect(button('发布此版本')).toBeInViewport();
    expect(await dialog.locator('.task-detail-body').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  }
  expect(actions).toEqual([]);
});

test('active code stays directly accessible outside the loaded page and earlier versions are searchable', async ({page}) => {
  const {dialog,button,actions} = await openHistory(page,{paged:true});
  await expect(dialog.getByLabel('发布检查摘要')).toContainText('运行中 待确认');
  await button('返回版本列表').click();
  await button('查看当前版本').click();
  await expect(dialog.getByLabel('当前代码详情')).toBeVisible();
  await button('返回版本列表').click();
  await dialog.getByRole('searchbox',{name:'搜索版本'}).fill('月底结账');
  await expect(dialog.locator('.version-history')).toContainText('已加载的记录中没有匹配的版本');
  await button('加载更早代码版本').click();
  await expect(button('加载更早代码版本')).toHaveCount(0);
  await expect(button('查看版本')).toHaveCount(1);
  await button('查看版本').click();
  await expect(button('回滚到此版本')).toBeVisible();
  expect(actions).toEqual([]);
});

test('drafts follow their version, rollback is confirmed and a failed refresh never replays the write', async ({ page }) => {
  const { dialog, preview, button, actions } = await openHistory(page, { failRefresh: true });
  const reason = preview.getByLabel('发布说明', { exact: true });
  const find = dialog.getByRole('searchbox', { name: '搜索版本' });
  const choose = async query => {
    await button('返回版本列表').click();
    await find.fill(query);
    await expect(button('查看版本')).toHaveCount(1);
    await button('查看版本').click();
  };
  await expect(button('发布此版本')).toBeEnabled();
  await reason.fill('新功能已验证');
  await choose('月底结账');
  await expect(button('回滚到此版本')).toBeEnabled();
  await expect(reason).toHaveValue('');
  await reason.fill('恢复结账流程');
  await choose('candidate-owner');
  await expect(reason).toHaveValue('新功能已验证');
  await choose(previous);
  await expect(reason).toHaveValue('恢复结账流程');

  const confirm = page.getByRole('dialog', { name: '回滚任务代码' });
  await button('回滚到此版本').click();
  await expect(confirm).toContainText('已排队或运行的实例继续使用原版本');
  await expect(confirm).toContainText('恢复结账流程');
  await expect(confirm).toContainText('2026-11-20 12:00:00');
  await confirm.getByRole('button', { name: '取消' }).click();
  expect(actions).toEqual([]);
  await button('回滚到此版本').click();
  await confirm.getByRole('button', { name: '确认回滚' }).click();
  await expect(dialog.getByRole('alert')).toContainText('无需重复提交');
  await expect(button('回滚到此版本')).toBeDisabled();
  await button('重试读取状态').click();
  await expect(dialog.getByRole('status').filter({ hasText: '代码已回滚' })).toBeVisible();
  await expect(button('回滚到此版本')).toHaveCount(0);
  expect(actions).toEqual([{ action: 'rollback', pid, version: previous, revision: 5, reason: '恢复结账流程' }]);
});

test('release review keeps only display choices after reopening the candidate', async ({ page }) => {
  const { dialog, preview, button, actions } = await openHistory(page);
  const changed = preview.getByLabel('仅显示变更文件');
  const query = preview.getByRole('searchbox', { name: '筛选发布文件' });
  await changed.uncheck();
  await query.fill('main.py');
  await button('修改 main.py').click();
  await button('自动换行').click();
  await page.reload();
  await dialog.locator('.version-list li').filter({hasText:'candidate-owner'}).getByRole('button',{name:'查看版本'}).click();
  await expect(changed).not.toBeChecked();
  await expect(query).toHaveValue('');
  await expect(preview.locator('.release-code pre')).toHaveCount(0);
  await query.fill('main.py');
  await button('修改 main.py').click();
  await expect(button('自动换行')).toHaveAttribute('aria-pressed', 'true');
  expect(actions).toEqual([]);
});

test('file review clears stale text, retries safely and rejects a changed comparison baseline on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 730 });
  const { dialog, preview, button, actions } = await openHistory(page);
  const query = preview.getByRole('searchbox', { name: '筛选发布文件' });
  const diff = preview.locator('.release-code');
  await query.fill('main.py');
  await button('修改 main.py').click();
  await expect(diff.locator('pre')).toHaveText('+main.py');
  await query.fill('failed.py');
  await button('修改 failed.py').click();
  await expect(diff.getByRole('alert')).toContainText('差异暂不可用');
  await expect(diff).not.toContainText('+main.py');
  await button('重试读取文件').click();
  await expect(diff.locator('pre')).toHaveText('+failed.py');
  await query.fill('REPORT');
  await preview.locator('.release-files .btn').click();
  await expect(diff).toContainText('比较基准已变化');
  await expect(diff).not.toContainText('wrong-baseline');
  await expect(button('发布此版本')).toHaveCount(0);
  expect(await dialog.locator('.release-body').evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  await button('刷新发布检查').click();
  await expect(button('发布此版本')).toBeEnabled();
  expect(actions).toEqual([]);
});

test('maintainers see the trial requirement without acquiring admin trial or publish controls', async ({ page }) => {
  const { dialog, button, actions } = await openHistory(page, { blockTrial: true });
  await expect(dialog.getByLabel('发布检查摘要')).toContainText('需要同一版本的成功试运行');
  await expect(button('查看试运行条件')).toBeVisible();
  await expect(button('使用测试连接试运行此版本')).toHaveCount(0);
  await expect(button('发布此版本')).toHaveCount(0);
  expect(actions).toEqual([]);
});
