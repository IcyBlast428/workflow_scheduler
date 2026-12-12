import { expect, test } from '@playwright/test';

const pid = 'comparison__daily';
const content = 'processing daily report';
const current = {
  pid, run_id: 'a'.repeat(32), task_name: '日报', source: 'manual', status: 'failed', state: 1,
  start_time: '2026-12-08 10:00:00', end_time: '2026-12-08 10:00:05',
  reason: 'Process exited with code 1.', schedule_revision: 8,
  code_version: { task_release: 'release-8', entry_sha256: '1'.repeat(64) },
};
const success = {
  pid, run_id: 'b'.repeat(32), source: 'scheduled', status: 'success', state: 0,
  start_time: '2026-12-08 09:00:00', end_time: '2026-12-08 09:00:03',
  schedule_revision: 7, code_version: { task_release: 'release-7', entry_sha256: '2'.repeat(64) },
};
const recentFailure = {
  ...current, run_id: 'c'.repeat(32), source: 'retry', state: 2,
  start_time: '2026-12-08 09:30:00', end_time: '2026-12-08 09:30:07',
  actor: 'PRIVATE_ACTOR', parameters: { input: 'PRIVATE_INPUT' }, connection_name: 'PRIVATE_DB',
  reason: 'Process exited with code 2. PRIVATE_REASON', log: 'PRIVATE_LOG',
  code_version: { task_release: '/PRIVATE_PATH/release', environment: 'PRIVATE_ENV' },
};
const later = {
  ...success, run_id: 'd'.repeat(32),
  start_time: '2026-12-08 11:00:00', end_time: '2026-12-08 11:00:05',
};
const ineligible = [
  current,
  { ...success, run_id: '1'.repeat(32), pid: 'different-task' },
  { ...success, run_id: '2'.repeat(32), source: 'trial' },
  { ...success, run_id: '3'.repeat(32), original_source: 'trial', replay_of: '2'.repeat(32) },
  { ...success, run_id: '4'.repeat(32), status: 'running', end_time: null },
  { ...success, run_id: '5'.repeat(32), status: 'queued', end_time: null },
  { ...success, run_id: 'not-a-run-id' },
];

async function openExecution(page, { record = current, history = [], evidence, failFirst = false, embedded = false } = {}) {
  const logs = [], lists = [], extraReads = [];
  const fixtures = {
    '/api/user/info': { name: 'admin', roles: ['admin'], csrf_token: 'ui-test-token' },
    '/api/user/ready': { ready: true },
    '/api/user/health': { status: 'ok' },
    '/api/ai/status': { status: 'unavailable', retry_after: 30 },
    '/api/ai/result': { status: 'missing' },
    '/api/taskinfo/taskLogs': { data: [], total: 0 },
    '/api/taskinfo/detail': { pid, task_name: current.task_name, runs: [current], permissions: [] },
  };
  await page.route('**/api/**', route => {
    const { pathname, searchParams } = new URL(route.request().url());
    const reply = data => route.fulfill({ json: { code: 20000, data } });
    if (pathname === '/api/taskinfo/run') {
      logs.push([searchParams.get('run_id'), searchParams.get('offset')]);
      return reply({
        record, failure_evidence: evidence, content, start_offset: 0, next_offset: content.length,
        log_size: content.length, log_unavailable: false, has_more: false,
      });
    }
    if (pathname === '/api/taskinfo/runs') {
      lists.push(searchParams.get('pid'));
      if (failFirst && lists.length === 1) {
        return route.fulfill({ status: 503, json: { code: 50300, message: 'PRIVATE_EXCEPTION' } });
      }
      return reply(history);
    }
    if (['/api/taskinfo/taskLogDetail', '/api/taskinfo/artifacts'].includes(pathname)) extraReads.push(pathname);
    return reply(fixtures[pathname] || {});
  });
  await page.goto(embedded
    ? `/#matrix?pid=${pid}&detail=runs&detailRun=${current.run_id}`
    : `/#matrix?tab=logs&run=${current.run_id}`);
  const dialog = page.getByRole('dialog');
  const output = dialog.locator('.execution-output');
  await expect(output).toHaveText(content);
  const button = name => dialog.getByRole('button', { name, exact: true });
  const panel = dialog.getByRole('region', { name: '历史对比', exact: true });
  const picker = panel.getByRole('combobox', { name: '参考执行' });
  const table = panel.getByRole('table', { name: '执行对比' });
  return { dialog, button, panel, picker, table, output, logs, lists, extraReads };
}

test('comparison loads once, limits references to formal runs and preserves the original log search', async ({ page }) => {
  const history = [success, ...ineligible, recentFailure, later, { ...success }];
  const { dialog, button, panel, picker, table, output, logs, lists, extraReads } = await openExecution(page, { history });
  const search = dialog.getByLabel('查找当前段', { exact: true });
  await search.fill('daily');
  await expect(button('输出文件')).toBeVisible();
  expect(lists).toEqual([]);
  await button('历史对比').click();
  await expect(picker).toHaveValue(success.run_id);
  expect(lists).toEqual([pid]);
  expect(await picker.locator('option').evaluateAll(items => items.map(item => item.value)))
    .toEqual([later.run_id, recentFailure.run_id, success.run_id]);
  await expect(table.getByRole('columnheader')).toHaveText(['对比项', '参考执行', '本次执行']);
  const row = label => table.getByRole('row').filter({ has: page.getByRole('rowheader', { name: new RegExp('^' + label) }) });
  for (const [label, values] of Object.entries({
    结果: ['成功', '脚本失败'], 来源: ['自动调度', '手动'], 执行耗时: ['3 秒', '5 秒'],
    原因类别: ['未记录', '进程异常退出'], 退出码: ['0', '1'],
    任务版本: ['release-7', 'release-8'], 配置版本: ['7', '8'],
  })) {
    await expect(row(label).getByRole('cell')).toHaveText(values);
  }
  await expect(row('任务版本')).toContainText('有变化');
  await expect(panel).toContainText('本次多用 2 秒');
  await page.screenshot({ path: 'test-results/execution-comparison.png' });
  await picker.selectOption(recentFailure.run_id);
  await expect(panel).toContainText('本次少用 2 秒');
  await expect(row('原因类别').getByRole('cell')).toHaveText(['进程异常退出', '进程异常退出']);
  await expect(row('任务版本').getByRole('cell')).toHaveText(['未记录', 'release-8']);
  await expect(row('任务版本')).not.toContainText('有变化');
  expect(await panel.innerHTML()).not.toContain('PRIVATE_');
  await picker.selectOption(later.run_id);
  await expect(panel).toContainText('耗时相同');
  await expect(panel).toContainText('参考执行比本次更晚结束');
  await page.setViewportSize({ width: 320, height: 700 });
  await expect(picker).toBeVisible();
  for (const element of [panel, dialog.locator('.execution-body')]) {
    expect(await element.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
  }
  await button('执行日志').click();
  await expect(output).toBeVisible();
  await expect(output).toHaveText(content);
  await expect(search).toHaveValue('daily');
  await button('历史对比').click();
  await expect(picker).toHaveValue(later.run_id);
  expect(lists).toEqual([pid]);
  expect(logs).toEqual([[current.run_id, 'tail']]);
  expect(extraReads).toEqual([]);
});

test('failure evidence takes precedence over a newer success and missing durations stay unknown', async ({ page }) => {
  const older = {
    ...success, run_id: 'e'.repeat(32), code_version: current.code_version,
    start_time: null, end_time: '2026-12-08 08:00:03',
  };
  const evidence = {
    category: '进程异常退出', previous_success: { run_id: older.run_id, end_time: older.end_time },
  };
  const { button, picker, panel } = await openExecution(page, { history: [success, older], evidence });
  await button('历史对比').click();
  await expect(picker).toHaveValue(older.run_id);
  await expect(panel).toContainText('耗时无法比较');
  await picker.selectOption(success.run_id);
  await expect(panel).toContainText('本次多用 2 秒');
});

test('comparison errors are retryable without displaying server details or reloading the log', async ({ page }) => {
  const { button, panel, picker, table, lists, logs } = await openExecution(page, { history: ineligible, failFirst: true });
  await button('历史对比').click();
  await expect(panel.getByRole('alert')).toContainText('参考执行加载失败');
  await expect(panel).not.toContainText('PRIVATE_EXCEPTION');
  expect(lists).toEqual([pid]);
  await panel.getByRole('button', { name: '重试', exact: true }).click();
  await expect(panel).toContainText('暂无可对比的正式执行');
  await expect(picker).toHaveCount(0);
  await expect(table).toHaveCount(0);
  expect(lists).toEqual([pid, pid]);
  expect(logs).toEqual([[current.run_id, 'tail']]);
});

test('the task drawer reuses its loaded execution list instead of fetching comparison candidates again', async ({ page }) => {
  const history = [current, later, recentFailure];
  const { button, picker, lists } = await openExecution(page, { history, embedded: true });
  await expect(button('查看执行')).toHaveCount(history.length);
  expect(lists).toEqual([pid]);
  await button('历史对比').click();
  await expect(picker).toHaveValue(recentFailure.run_id);
  expect(lists).toEqual([pid]);
});

for (const [name, fields] of [
  ['trial', { source: 'trial' }],
  ['replayed trial', { original_source: 'trial' }],
  ['running', { status: 'running', end_time: null }],
  ['missing task ID', { pid: '' }],
  ['mismatched execution ID', { run_id: success.run_id }],
]) {
  test(`comparison stays unavailable for ${name}`, async ({ page }) => {
    const { button, lists } = await openExecution(page, { record: { ...current, ...fields } });
    await expect(button('执行日志')).toBeVisible();
    await expect(button('历史对比')).toHaveCount(0);
    expect(lists).toEqual([]);
  });
}
