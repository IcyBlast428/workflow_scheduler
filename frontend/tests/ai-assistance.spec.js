import { test, expect } from '@playwright/test';

const ok = data => ({json:{code:20000,data}});
const runId = 'a'.repeat(32);
const recent = {pid:'batch', run_id:runId, key:runId, status:'failed', time:'2026-11-01 09:00:00', query_end:'2026-11-01 09:00:00'};

test.beforeEach(async ({page}) => {
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url());
    const fixtures = {
      '/api/user/info': {name:'admin',roles:['admin'],csrf_token:'ui-test-token'},
      '/api/user/health': {status:'ok'},
      '/api/user/ready': {ready:true},
      '/api/ai/status': {status:'ready'},
      '/api/ai/result': {status:'missing'},
      '/api/admin/task-publishing/examples': {items:[]},
      '/api/taskinfo/matrix-recent': {limit:10,tasks:[{pid:'batch',name:'测试报表',group:'报表',records:[recent]}]},
    };
    return route.fulfill(ok(fixtures[url.pathname] || {}));
  });
});

test('documentation stays usable offline and streams a plain answer without source lists', async ({page}) => {
  const requests = [];
  await page.route('**/api/ai/jobs', route => {
    requests.push(route.request().postDataJSON());
    if (requests.length === 1) return route.fulfill({status:503,json:{code:50300,message:'模型未启用'}});
    return route.fulfill(ok({id:'example',status:'queued',position:1}));
  });
  let finish;
  const afterPartial = new Promise(resolve => { finish = resolve; });
  let reads = 0;
  await page.route('**/api/ai/job?*', async route => {
    if (++reads === 1) return route.fulfill(ok({id:'example',status:'running',answer:'<img src=x onerror=alert(1)>'}));
    await afterPartial;
    return route.fulfill(ok({id:'example',status:'done',answer:'<img src=x onerror=alert(1)> 请按业务连接标识授权 [E1]。',
      evidence:[{id:'E1',label:'连接授权',text:'任务通过 NewDB 连接业务库。'}]}));
  });
  await page.goto('/#packages');
  const question = page.getByLabel('项目文档问答', {exact:true});
  await expect(question).toBeVisible();
  expect(requests).toEqual([]);
  await question.fill('NewDB 如何授权？');
  const ask = page.getByRole('button',{name:'询问 AI'});
  await ask.click();
  await expect(page.getByRole('alert').filter({hasText:'模型未启用'})).toBeVisible();
  await expect(page.getByRole('heading',{name:'完整项目示例'})).toBeVisible();
  await ask.click();
  await expect(page.getByText('分析已排队', {exact:false})).toBeVisible();
  await expect(page.locator('.ai-answer')).toContainText('<img src=x');
  await expect(page.locator('.ai-answer img')).toHaveCount(0);
  await expect(page.getByText('AI 正在生成回答')).toBeVisible();
  finish();
  await expect(page.locator('.ai-answer')).toContainText('请按业务连接标识授权。');
  await expect(page.getByText('分析依据',{exact:true})).toHaveCount(0);
  await expect(page.getByText('E1 · 连接授权')).toHaveCount(0);
  expect(requests[1]).toEqual({kind:'docs',question:'NewDB 如何授权？'});
});

test('source displays a saved recommendation while the model is unavailable', async ({page}) => {
  const pid = 'batch';
  await page.route('**/api/taskinfo/detail?*', route => route.fulfill(ok({pid, task_name:'测试报表', current_version:'v4'})));
  let submissions = 0;
  await page.route('**/api/ai/jobs', route => { submissions++; return route.fulfill(ok({status:'missing'})); });
  await page.route('**/api/ai/status', route => route.fulfill(ok({status:'unavailable',retry_after:30})));
  let lookups = 0;
  await page.route('**/api/ai/result', route => {
    if (route.request().postDataJSON().kind !== 'optimization') return route.fulfill(ok({status:'missing'}));
    lookups++;
    return route.fulfill(ok({id:'cached',status:'done',model:'local-model',saved_at:1760000000,answer:'合并重复查询，再测量耗时。',
      evidence:[{id:'E1',label:'查询位置',text:'query()'}]}));
  });
  await page.goto('/#matrix?pid=batch&detail=optimization');
  const tab = page.getByRole('tabpanel',{name:'查看代码'});
  await expect(tab.locator('.ai-answer')).toHaveText('合并重复查询，再测量耗时。');
  await expect(page).toHaveURL(/detail=source/);
  await expect(tab.getByRole('button',{name:'检查分析更新'})).toHaveCount(0);
  await expect(tab.getByText(/保存于|local-model/)).toHaveCount(0);
  await expect(tab.getByText('E1 · 查询位置')).toHaveCount(0);
  expect(submissions).toBe(0);
  expect(lookups).toBe(1);
});

test('matrix groups by category and failed runs explain where to look', async ({page}) => {
  const requests = [];
  await page.route('**/api/ai/jobs', route => {
    const body = route.request().postDataJSON();
    requests.push(body);
    const answer = body.kind === 'matrix' ? '报表组有一次执行失败。' : 'report.py 第 42 行读取数据时超时 [E11000]，请先检查连接。';
    return route.fulfill(ok({id:'complete',status:'done',answer}));
  });
  await page.route('**/api/taskinfo/run?*', route => {
    return route.fulfill(ok({record:{status:'failed',pid:'batch',task_name:'测试报表'},content:'LOG_TAIL',
      start_offset:0,next_offset:120,log_size:120,log_unavailable:false,has_more:false}));
  });
  await page.goto('/#matrix?tab=recent');
  await expect.poll(() => requests).toContainEqual({kind:'matrix',limit:10,category:''});
  await page.getByLabel('最近执行分类').selectOption('报表');
  await expect.poll(() => requests).toContainEqual({kind:'matrix',limit:10,category:'报表'});
  await expect(page.locator('.ai-answer')).toHaveText('报表组有一次执行失败。');
  await page.locator('.recent-cell:enabled').click();
  const dialog = page.locator('.execution-modal');
  await expect(dialog.locator('.execution-output')).toHaveText('LOG_TAIL');
  await expect(dialog.locator('.ai-answer')).toHaveText('report.py 第 42 行读取数据时超时 [E11000]，请先检查连接。');
  await expect(dialog.getByRole('button',{name:'AI 分析失败原因'})).toHaveCount(0);
  await expect(dialog.getByRole('button',{name:'检查分析更新'})).toHaveCount(0);
  expect(requests.filter(item => item.kind === 'failure')).toEqual([{kind:'failure',run_id:runId}]);
  await expect(dialog.locator('.execution-output')).toHaveText('LOG_TAIL');
});

test('release summary leaves the original file diff available for review', async ({page}) => {
  const file = 'report.py';
  const release = {version:'v2',status:'staged',main_file:file,manifest:[{path:file}]};
  await page.route('**/api/taskinfo/detail?*',route => route.fulfill(ok(
    new URL(route.request().url()).searchParams.get('section') === 'versions' ? [] : {pid:'batch',task_name:'测试报表'})));
  await page.route('**/api/taskinfo/packages/gitlab*',route => route.fulfill(ok({items:[]})));
  await page.route('**/api/taskinfo/packages?*',route => route.fulfill(ok({task:{active_version:'v1'},versions:[release]})));
  await page.route('**/api/taskinfo/packages/preview?*',route => route.fulfill(ok(
    new URL(route.request().url()).searchParams.has('path') ? {diff:'+write_report()'} : {release,changes:[{path:file,kind:'modified'}]})));
  const requests = [];
  await page.route('**/api/ai/jobs', route => {
    const body = route.request().postDataJSON();
    requests.push(body);
    return route.fulfill(ok({id:'done',status:'done',answer:'报表的写入逻辑发生变化。'}));
  });
  await page.goto('/#matrix?pid=batch&detail=releases');
  await page.locator('.version-list li').filter({hasText:'v2'}).getByRole('button',{name:'查看版本'}).click();
  const preview = page.getByLabel('发布版本预览');
  await expect(preview.locator('.ai-answer')).toHaveText('报表的写入逻辑发生变化。');
  await preview.getByRole('button',{name:/修改 report\.py/}).click();
  await expect(preview.locator('.release-code pre')).toHaveText('+write_report()');
  expect(requests).toEqual([{kind:'release',pid:'batch',version:'v2'}]);
});
