import { expect, test } from '@playwright/test';

const ok = data => ({ json: { code: 20000, data } });
const original = { text: '汇总每日订单。', source: 'ai', revision: 1, code_version: 'v1', can_edit: true };
const runId = 'b'.repeat(32);
const failedRun = {
  run_id: runId, status: 'failed', reason: '写入报表时超时',
  start_time: '2026-11-01 10:00:00', end_time: '2026-11-01 10:00:02',
};

async function mockWorkspace(page, readDescription, { admin = true, permissions = [], runs = [failedRun] } = {}) {
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    const fixtures = {
      '/api/user/info': { name: admin ? 'admin' : 'reader', roles: [admin ? 'admin' : 'viewer'], csrf_token: 'ui-test-token' },
      '/api/user/ready': { ready: true },
      '/api/user/health': { status: 'ok' },
      '/api/taskinfo/detail': { pid: 'report', task_name: '日报', current_version: 'v1', runs, permissions, task_description: readDescription() },
      '/api/taskinfo/runs': runs,
      '/api/taskinfo/run': { record: failedRun, content: '写入报表时超时', log_size: 0, next_offset: 0 },
      '/api/ai/result': { status: 'missing' },
    };
    return route.fulfill(ok(fixtures[path] || {}));
  });
}

test('a retired flow link shows the description and opens the failed run with one click', async ({ page }) => {
  await mockWorkspace(page, () => ({ ...original, can_edit: false }), { admin: false });
  await page.goto('/#matrix?pid=report&detail=flow');
  const description = page.getByRole('region', { name: '任务说明', exact: true });
  await expect(description).toContainText(original.text);
  await expect(page).toHaveURL(/detail=description/);
  await expect(page.getByRole('tab', { name: '执行流程' })).toHaveCount(0);
  await expect(description.getByRole('button')).toHaveCount(0);
  await expect(page.getByLabel('任务运行摘要')).toContainText('耗时 2.0 秒');
  await page.getByRole('button', { name: '查看最近执行' }).click();
  await expect(page).toHaveURL(new RegExp('detailRun=' + runId));
  await expect(page.locator('.execution-output')).toContainText('写入报表时超时');
});

test('an author can review AI text, edit it and reconcile a concurrent update without losing the draft', async ({ page }) => {
  let description = { ...original };
  await mockWorkspace(page, () => description);
  const submissions = [];
  await page.route('**/api/ai/jobs', route => {
    expect(route.request().postDataJSON()).toEqual({ pid: 'report', kind: 'description' });
    return route.fulfill(ok({ id: 'draft', status: 'done', answer: '读取订单并写入日报。' }));
  });
  await page.route('**/api/taskinfo/description*', route => {
    if (route.request().method() === 'GET') return route.fulfill(ok(description));
    const body = route.request().postDataJSON();
    submissions.push(body);
    if (body.revision !== description.revision) {
      return route.fulfill({ status: 409, json: { code: 40900, message: '说明已更新' } });
    }
    description = { ...description, text: body.text, revision: description.revision + 1, source: 'manual' };
    return route.fulfill(ok(description));
  });
  await page.goto('/#matrix?pid=report&detail=description');
  const section = page.getByRole('region', { name: '任务说明', exact: true });
  await section.getByRole('button', { name: 'AI 起草说明' }).click();
  await expect(section.getByText('读取订单并写入日报。')).toBeVisible();
  await expect(section.locator('.markdown-content')).toHaveText(original.text);
  expect(submissions).toEqual([]);
  await section.getByRole('button', { name: '使用这份草稿' }).click();
  const editor = section.getByLabel('说明正文（Markdown）');
  await expect(editor).toHaveValue('读取订单并写入日报。');
  const authored = '读取已付款订单，按门店汇总后写入日报。';
  await editor.fill(authored);
  description = { ...original, text: '其他作者补充了输出表。', revision: 2, source: 'manual' };
  await page.getByRole('button', { name: '刷新详情' }).click();
  await expect(editor).toHaveValue(authored);
  await section.getByRole('button', { name: '保存说明' }).click();
  await expect(section.getByRole('alert')).toContainText(description.text);
  await expect(editor).toHaveValue(authored);
  await section.getByRole('button', { name: '保留草稿，按当前版本继续' }).click();
  await section.getByRole('button', { name: '保存说明' }).click();
  await expect(section.locator('.markdown-content')).toHaveText(authored);
  expect(submissions).toEqual([1, 2].map(revision => ({ pid: 'report', text: authored, revision, code_version: 'v1' })));
  await page.reload();
  await expect(section.locator('.markdown-content')).toHaveText(authored);
});

test('schedule editors can maintain a description while AI drafting follows code access', async ({ page }) => {
  await mockWorkspace(page, () => original, { admin: false, permissions: ['schedule'] });
  await page.goto('/#matrix?pid=report&detail=description');
  const section = page.getByRole('region', { name: '任务说明', exact: true });
  await expect(section.getByRole('button', { name: 'AI 起草说明' })).toHaveCount(0);
  await section.getByRole('button', { name: '编辑说明' }).click();
  const editor = section.getByLabel('说明正文（Markdown）');
  await editor.fill('尚未保存');
  await page.getByRole('button', { name: '执行', exact: true }).click();
  await page.getByRole('button', { name: '继续编辑' }).click();
  await expect(editor).toHaveValue('尚未保存');
  await section.getByRole('button', { name: '取消编辑' }).click();
  await page.getByRole('button', { name: '放弃修改', exact: true }).click();
  await expect(section.locator('.markdown-content')).toHaveText(original.text);
});

test('optimization summarizes observed durations for the deployed version independently of AI', async ({ page }) => {
  const current = { ...failedRun, code_version: { task_release: 'v1' } };
  const successful = { ...current, status: 'success', end_time: '2026-11-01 10:00:06' };
  const excluded = [
    { source: 'trial' }, { code_version: { task_release: 'v0' } },
    { code_version: undefined }, { status: 'running' }, { start_time: '' }, { end_time: '2026-11-01 09:00:00' },
  ].map((patch, i) => ({ ...successful, run_id: String(i), ...patch }));
  await mockWorkspace(page, () => original, { runs: [current, { ...successful, run_id: 'second' }, ...excluded] });
  await page.goto('/#matrix?pid=report&detail=optimization');
  const measured = page.getByLabel('实测耗时');
  await expect(measured).toContainText('最近 8 条记录中，当前版本有 2 次正式执行计入统计');
  await expect(measured).toContainText('平均 4.0 秒 · 最长 6.0 秒');
});
