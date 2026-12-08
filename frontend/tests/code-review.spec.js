import { expect, test } from '@playwright/test';

const ok = data => ({ json: { code: 20000, data } });
const pid = 'audit-task', release = 'v4', entry = 'main.py', path = 'jobs/unused.py';
const digest = 'a'.repeat(64);
const finding = { path, start_line: 205, end_line: 207, sha256: digest, priority: 'high',
  title: '逐行查询会重复访问数据库', detail: '每次循环都查询同一张表。', suggestion: '先按批查询，再按键匹配。' };
const report = { id: 'scan', status: 'done', model: 'fixture-review-model', saved_at: 1760000000,
  timing: { queue_ms: 250, total_ms: 6500 }, answer: '有一处读取可合并。',
  review: { release, entry, findings: [finding], budget: { batches: 3, context_window: 8192, output_tokens: 1600 },
    coverage: { files_total: 3, files_reviewed: 2, files_partial: 1, partial: true,
    files: [{ file: path, status: 'reviewed' }, { file: 'daily.sql', status: 'partial', reason: '达到检查上限' }] } } };
const sourceText = Array.from({ length: 221 }, (_, i) => i === 204 ? 'db.query(row)' : `# sample ${i + 1}`).join('\n');

async function routes(page, { result = report, source = {}, permissions = ['view_code'] } = {}) {
  const counts = { lookups: 0, submissions: 0 };
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url());
    const fixtures = {
      '/api/user/info': { name:'reader', roles:['maintainer'], csrf_token:'ui-token' },
      '/api/user/ready': { ready:true }, '/api/user/health': { status:'ok' },
      '/api/ai/status': { status:'ready' },
      '/api/taskinfo/detail': { pid, task_name:'报表', current_version:release, schedule:{ main_file:entry }, runs:[], permissions },
    };
    if (url.pathname === '/api/ai/result') {
      counts.lookups++;
      return route.fulfill(ok(result));
    }
    if (url.pathname === '/api/ai/jobs') { counts.submissions++; return route.fulfill(ok(report)); }
    if (url.pathname === '/api/taskinfo/source') {
      const file = url.searchParams.get('file');
      if (file) return route.fulfill(ok({ path:file, sha256:digest, kind:'text', content:sourceText, size:3300, release, entry, ...source }));
      const entries = url.searchParams.get('dir') === 'jobs' ? [{ name:'unused.py', path, type:'file' }] :
        [{ name:'jobs', path:'jobs', type:'directory' }, { name:entry, path:entry, type:'file', is_entry:true }];
      return route.fulfill(ok({ entries, main_file:entry, release, entry }));
    }
    return route.fulfill(ok(fixtures[url.pathname] || {}));
  });
  return counts;
}

test('a suggestion opens its nested source and exact page, with a verified gutter marker and inline action', async ({ page }) => {
  const counts = await routes(page);
  await page.goto('/#matrix?pid=' + pid + '&detail=optimization');
  const overview = page.getByRole('tabpanel', { name:'查看代码' });
  await expect(overview.getByText(/部分覆盖 · 2 \/ 3/)).toBeVisible();
  await expect(overview.getByText(/总耗时|审阅窗口|每批输出上限|保存于|fixture-review-model/)).toHaveCount(0);
  await overview.locator('.review-report > summary').click();
  await overview.getByText('查看文件覆盖情况').click();
  await expect(overview.getByText(/达到检查上限/)).toBeVisible();
  await overview.getByRole('button', { name:/逐行查询.*jobs\/unused.py:205–207/ }).click();
  const code = page.getByRole('tabpanel', { name:'查看代码' });
  await expect(page).toHaveURL(/detail=source/);
  await expect(code.getByText('第 2 / 2 页', { exact:false })).toBeVisible();
  await expect(code.getByRole('button', { name:'查看第 205 行的优化建议' })).toBeFocused();
  await expect(code.locator('.source-line.review-line')).toHaveCount(3);
  const note = code.getByRole('complementary', { name:'此处的优化建议' });
  await expect(note).toContainText(finding.detail);
  await expect(note).toContainText(finding.suggestion);
  await code.getByRole('button', { name:'查看第 205 行的优化建议' }).click();
  await expect(note).toHaveCount(0);
  await code.getByRole('button', { name:'上级目录' }).click();
  await expect(code.locator('.source-files').getByRole('button', { name:/目录 jobs 1 条优化建议/ })).toBeVisible();
  expect(counts).toEqual({ lookups:1, submissions:0 });
});

test('viewing files first shows directory indicators and never marks a stale file, release or entry', async ({ page }) => {
  const actual = {};
  await routes(page, { source:actual });
  for (const patch of [{ sha256: 'b'.repeat(64) }, { release:'v5' }, { entry:'other.py' }]) {
    Object.assign(actual, { sha256:digest, release, entry }, patch);
    await page.goto('/#matrix?pid=' + pid + '&detail=source');
    await page.reload();
    const code = page.getByRole('tabpanel', { name:'查看代码' });
    await code.locator('.source-files').getByRole('button', { name:/目录 jobs 1 条优化建议/ }).click();
    await code.locator('.source-files').getByRole('button', { name:/文件 unused.py 1 条优化建议/ }).click();
    await expect(code.getByText(/此文件与分析时的版本或内容不一致/)).toBeVisible();
    await code.getByRole('button', { name:'下一页内容' }).click();
    await expect(code.locator('.review-marker,.inline-review,.review-line')).toHaveCount(0);
    await expect(code.locator('.source-code')).toContainText('db.query(row)');
  }
});

test('a background review adds marks without moving the selected file, search or focus', async ({ page }) => {
  const counts = await routes(page, { result: { id:'progress', status:'running', progress:{ completed:1, total:3 } } });
  let complete;
  const gate = new Promise(resolve => { complete = resolve; });
  await page.route('**/api/ai/job?*', async route => { await gate; return route.fulfill(ok(report)); });
  await page.goto('/#matrix?pid=' + pid + '&detail=source');
  const code = page.getByRole('tabpanel', { name:'查看代码' });
  await expect(code.getByText(/已完成 1 \/ 3 批/)).toBeVisible();
  await code.locator('.source-files').getByRole('button', { name:/目录 jobs/ }).click();
  await code.locator('.source-files').getByRole('button', { name:/文件 unused.py/ }).click();
  await expect(code.locator('.source-toolbar').getByText(path, { exact:true })).toBeVisible();
  await expect(code.getByText(/当前部署的任务文件|修改于|KiB|校验 /)).toHaveCount(0);
  const search = code.getByLabel('搜索文件内容');
  await search.fill('db.query');
  await expect(code.locator('.source-match')).toHaveText(/205.*db.query/);
  complete();
  await expect(code.getByRole('button', { name:'查看第 205 行的优化建议' })).toBeVisible();
  await expect(search).toBeFocused();
  await expect(search).toHaveValue('db.query');
  await expect(code.locator('.inline-review')).toHaveCount(0);
  expect(counts.submissions).toBe(0);
});

test('without code access neither code nor optimization probes are available', async ({ page }) => {
  const counts = await routes(page, { permissions:[] });
  await page.goto('/#matrix?pid=' + pid + '&detail=optimization');
  await expect(page).toHaveURL(/detail=description/);
  await expect(page.getByRole('tab', { name:'优化建议' })).toHaveCount(0);
  expect(counts).toEqual({ lookups:0, submissions:0 });
});

test('a cache miss waits for the code pane to be active before starting inference', async ({ page }) => {
  const counts = await routes(page, { result:{status:'missing'} });
  let resolveLookup;
  const delayed = new Promise(resolve => { resolveLookup = resolve; });
  await page.route('**/api/ai/result', async route => {
    await delayed;
    return route.fallback();
  });
  const lookup = page.waitForRequest('**/api/ai/result');
  await page.goto('/#matrix?pid=' + pid + '&detail=source');
  await lookup;
  await page.getByRole('tab', {name:'说明与配置'}).click();
  const response = page.waitForResponse('**/api/ai/result');
  resolveLookup();
  await response;
  await expect(page.getByRole('tabpanel', {name:'查看代码'})).toHaveCount(0);
  expect(counts).toEqual({lookups:1, submissions:0});
  await page.getByRole('tab', {name:'查看代码'}).click();
  await expect(page.getByText('代码优化建议 · 1 条')).toBeVisible();
  expect(counts).toEqual({lookups:1, submissions:1});
});

test('verified findings can be opened before later batches finish and survive an interrupted review', async ({ page }) => {
  const partial = { release, entry, findings:[finding] };
  await routes(page, { result:{ id:'stream', status:'running', progress:{ completed:1, total:3 }, review:partial } });
  let fail, releaseFile, fileRequested;
  const interrupt = new Promise(resolve => { fail = resolve; });
  const delayedFile = new Promise(resolve => { releaseFile = resolve; });
  const requestStarted = new Promise(resolve => { fileRequested = resolve; });
  await page.route('**/api/ai/job?*', async route => {
    await interrupt;
    return route.fulfill(ok({ id:'stream', status:'failed', message:'模型连接中断', review:partial }));
  });
  await page.route('**/api/taskinfo/source?*', async route => {
    if (new URL(route.request().url()).searchParams.get('file') === path) {
      fileRequested();
      await delayedFile;
    }
    return route.fallback();
  });
  await page.goto('/#matrix?pid=' + pid + '&detail=optimization');
  await expect(page.getByText('已定位的建议 · 1 条')).toBeVisible();
  await page.locator('.review-report > summary').click();
  await expect(page.getByText('查看文件覆盖情况')).toHaveCount(0);
  await page.getByRole('button', { name:/逐行查询.*jobs\/unused/ }).click();
  await requestStarted;
  fail();
  await expect(page.getByRole('alert')).toContainText('模型连接中断');
  releaseFile();
  await expect(page.getByRole('button', { name:'查看第 205 行的优化建议' })).toBeFocused();
  await expect(page.getByRole('complementary', { name:'此处的优化建议' })).toContainText(finding.suggestion);
  await expect(page.getByText('查看文件覆盖情况')).toHaveCount(0);
});

test('single-file scope applies to fresh and cached analysis without replacing the full report on a late response', async ({page}) => {
  await routes(page);
  await page.route('**/api/ai/review-files?*', route => {
    expect(new URL(route.request().url()).searchParams.get('pid')).toBe(pid);
    return route.fulfill(ok({files:[entry, path], truncated:false}));
  });
  const cases = [];
  const scoped = { ...report, id:'file-job', review:{ ...report.review, file:path,
    findings:[{...finding, title:'仅审阅选中的文件'}],
    coverage:{files_total:1, files_reviewed:1, files:[{file:path, status:'reviewed'}]} } };
  let scopedFinished = false;
  await page.route('**/api/ai/result', route => {
    const body = route.request().postDataJSON();
    cases.push(body);
    return route.fulfill(ok(body.file ? (scopedFinished ? scoped : {status:'missing'}) : report));
  });
  await page.route('**/api/ai/jobs', route => {
    expect(route.request().postDataJSON()).toEqual({kind:'optimization', pid, file:path});
    return route.fulfill(ok({id:scoped.id, status:'running'}));
  });
  let sendResult;
  const delayed = new Promise(resolve => { sendResult = resolve; });
  await page.route('**/api/ai/job?*', async route => {
    expect(new URL(route.request().url()).searchParams.get('id')).toBe(scoped.id);
    await delayed;
    scopedFinished = true;
    return route.fulfill(ok(scoped));
  });
  await page.goto('/#matrix?pid=' + pid + '&detail=optimization');
  const panel = page.getByRole('tabpanel', {name:'查看代码'});
  const scope = panel.getByLabel('审阅范围', {exact:true});
  await panel.locator('.review-report > summary').click();
  await expect(panel.getByRole('button', {name:/逐行查询/})).toBeVisible();
  const ready = page.waitForRequest('**/api/ai/job?*');
  await scope.selectOption(path);
  await expect.poll(() => cases.some(body => body.file === path)).toBe(true);
  await expect(panel.getByRole('button', {name:/逐行查询/})).toHaveCount(0);
  await ready;
  await scope.selectOption('');
  await panel.locator('.review-report > summary').click();
  await expect(panel.getByRole('button', {name:/逐行查询/})).toBeVisible();
  const response = page.waitForResponse('**/api/ai/job?*');
  sendResult();
  await response;
  await expect(panel.getByRole('button', {name:/仅审阅选中的文件/})).toHaveCount(0);
  await scope.selectOption(path);
  await panel.locator('.review-report > summary').click();
  await expect(panel.getByRole('button', {name:/仅审阅选中的文件/})).toBeVisible();
  await expect(panel).toContainText('已检查 · 1 / 1 个代码文件');
  expect(cases).toEqual([{kind:'optimization', pid}, {kind:'optimization', pid, file:path},
    {kind:'optimization', pid}, {kind:'optimization', pid, file:path}]);
});
