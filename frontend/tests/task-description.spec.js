import { expect, test } from '@playwright/test';
import { openTaskDetailMore } from './navigation-helpers.js';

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
  await expect(page.getByRole('button', { name: '编辑调度配置' })).toHaveCount(0);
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
  await (await openTaskDetailMore(page)).getByRole('button', { name: '刷新详情' }).click();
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
  await page.getByRole('tablist', { name: '详情内容' }).getByRole('tab', { name: '执行记录', exact: true }).click();
  await page.getByRole('button', { name: '继续编辑' }).click();
  await expect(editor).toHaveValue('尚未保存');
  await section.getByRole('button', { name: '取消编辑' }).click();
  await page.getByRole('button', { name: '放弃修改', exact: true }).click();
  await expect(section.locator('.markdown-content')).toHaveText(original.text);
});

test('a legacy optimization link opens the source pane without a separate tab', async ({ page }) => {
  await mockWorkspace(page, () => original);
  await page.goto('/#matrix?pid=report&detail=optimization');
  await expect(page).toHaveURL(/detail=source/);
  await expect(page.getByRole('tab', {name:'查看代码',exact:true})).toHaveAttribute('aria-selected','true');
  await expect(page.getByRole('tab', {name:'优化建议',exact:true})).toHaveCount(0);
});

test('editing a schedule from details keeps description drafts and refreshes the saved rule', async ({ page }) => {
  await mockWorkspace(page, () => original, { admin: false, permissions: ['schedule'] });
  let schedule = {
    pid: 'report', configured: true, enabled: false, main_file: 'main.py', version: 3,
    form: { task_name: '日报', schedule_type: 'daily_fixed', fixed_time: '09:30', version: 3 },
    application: { status: 'applied' },
  };
  await page.route('**/api/taskinfo/detail?*', route => route.fulfill(ok({
    pid: 'report', task_name: '日报', task_description: original, permissions: ['schedule'],
    schedule, runs: [failedRun], current_version: '1234567890abcdef',
  })));
  await page.route('**/api/taskinfo/schedule**', route => {
    const request = route.request();
    if (request.method() === 'POST') return route.fulfill(ok({ preview: [] }));
    if (request.method() === 'PUT') {
      const body = request.postDataJSON();
      expect(body).toMatchObject({ pid: 'report', version: 3, schedule_type: 'interval_minutes', interval_minutes: 15 });
      schedule = { ...schedule, version: 4, form: { ...body, version: 4 }, application: { status: 'pending' } };
    }
    return route.fulfill(ok(schedule));
  });
  await page.goto('/#matrix?pid=report&detail=description');
  const detail = page.locator('.task-workbench');
  const edit = detail.getByRole('button', { name: '编辑调度配置' });
  await expect(detail.locator('.schedule-rule')).toContainText('每天 09:30');
  await page.screenshot({ path: 'test-results/task-detail-schedule.png' });
  await detail.getByRole('button', { name: '编辑说明' }).click();
  const draft = detail.locator('.description-input');
  await draft.fill('未保存的说明');
  await edit.click();
  const dialog = page.locator('.schedule-modal');
  await expect(dialog.locator('#fixed-time')).toHaveValue('09:30');
  await page.keyboard.press('Escape');
  await expect(edit).toBeFocused();
  await edit.click();
  await dialog.getByRole('button', { name: /周期间隔/ }).click();
  await dialog.getByLabel('策略类型').selectOption('interval_minutes');
  await dialog.getByRole('button', { name: '15 分钟', exact: true }).click();
  await dialog.getByRole('button', { name: '查看 1 项变更' }).click();
  const review = dialog.getByLabel('保存前变更摘要');
  await expect(review).toBeFocused();
  await expect(review).toContainText('每天 09:30');
  await expect(review).toContainText('每 15 分钟执行');
  await dialog.getByRole('button', { name: '保存配置' }).click();
  await expect(page.locator('.toast.success')).toContainText('等待调度器应用配置');
  await expect(edit).toBeFocused();
  await expect(detail.locator('.schedule-rule')).toContainText('每 15 分钟执行');
  await expect(detail.getByLabel('任务运行摘要')).toContainText('待生效');
  await expect(draft).toHaveValue('未保存的说明');
  await expect(page).toHaveURL(/pid=report&detail=description/);
});
