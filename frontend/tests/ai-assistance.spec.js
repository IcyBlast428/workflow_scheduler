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
    return route.fulfill(ok({id:'complete',status:'done',answer, diagnosis:body.kind === 'failure'
      ? {with_code:true,reused:true,rerun_check:'核对数据库已提交的批次'} : undefined}));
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
  await expect(dialog.getByText(/已复用同版本相同错误/)).toBeVisible();
  await expect(dialog.getByText(/核对数据库已提交的批次/)).toBeVisible();
  await expect(dialog.getByRole('button',{name:'AI 分析失败原因'})).toHaveCount(0);
  await expect(dialog.getByRole('button',{name:'检查分析更新'})).toHaveCount(0);
  expect(requests.filter(item => item.kind === 'failure')).toEqual([{kind:'failure',run_id:runId}]);
  await expect(dialog.locator('.execution-output')).toHaveText('LOG_TAIL');
});

test('truncated diagnosis keeps partial text and allows one manual retry without losing logs', async ({page}) => {
  let attempts = 0;
  await page.route('**/api/taskinfo/run?*', route => route.fulfill(ok({
    record:{status:'failed',pid:'batch',task_name:'测试报表'},content:'LOG_TAIL',
    start_offset:0,next_offset:8,log_size:8,log_unavailable:false,has_more:false,
  })));
  await page.route('**/api/ai/jobs', route => {
    if (route.request().postDataJSON().kind !== 'failure') return route.fulfill(ok({status:'done'}));
    return route.fulfill(ok(++attempts === 1
      ? {id:'cut',status:'failed',message:'AI 诊断达到 2048 tokens 上限',answer:'初步判断'}
      : {id:'retry',status:'done',answer:'完整分析'}));
  });
  await page.goto('/#matrix?tab=recent');
  await page.locator('.recent-cell:enabled').click();
  const dialog = page.locator('.execution-modal');
  await expect(dialog.locator('.ai-error')).toContainText('2048 tokens');
  await expect(dialog.locator('.ai-answer')).toHaveText('初步判断');
  await expect(dialog.locator('.ai-result summary')).toContainText('部分内容');
  expect(attempts).toBe(1);
  await dialog.getByRole('button',{name:'重试诊断'}).click();
  await expect(dialog.locator('.ai-answer')).toHaveText('完整分析');
  await expect(dialog.locator('.ai-error')).toHaveCount(0);
  await expect(dialog.locator('.execution-output')).toHaveText('LOG_TAIL');
  expect(attempts).toBe(2);
});

test('重新分析只显示一份诊断，流式更新并在失败时保留上次结果', async ({page}) => {
  const previous = {id:'before',status:'done',answer:'原先结论',model:'Qwen',
    timing:{first_text_ms:5000,queue_ms:2000,total_ms:20000},diagnosis:{prompt_id:'a1234567'}};
  const current = {id:'after',status:'done',answer:'新提示词的结论',model:'Qwen',previous,
    timing:{first_text_ms:2000,queue_ms:1000,total_ms:12000},diagnosis:{prompt_id:'b1234567'}};
  await page.route('**/api/taskinfo/run?*', route => route.fulfill(ok({
    record:{status:'failed',pid:'batch',task_name:'测试报表'},content:'LOG_TAIL',
    start_offset:0,next_offset:8,log_size:8,log_unavailable:false,has_more:false,
  })));
  await page.route('**/api/ai/result', route => route.fulfill(ok(
    route.request().postDataJSON().kind === 'failure' ? previous : {status:'missing'})));
  const submissions = [];
  await page.route('**/api/ai/jobs', route => {
    const body = route.request().postDataJSON();
    if (body.kind !== 'failure') return route.fulfill(ok({status:'done'}));
    submissions.push(body);
    return route.fulfill(ok(submissions.length === 1
      ? {id:'after',status:'running',previous,answer:'生成中'}
      : {id:'failed',status:'failed',previous:current,answer:'未完成的正文',message:'服务中断'}));
  });
  await page.route('**/api/ai/job?*', route => route.fulfill(ok(current)));
  await page.goto('/#matrix?tab=recent');
  await page.locator('.recent-cell:enabled').click();
  const dialog = page.locator('.execution-modal');
  const button = dialog.getByRole('button',{name:'重新分析'});
  await button.click();
  await expect(button).toBeDisabled();
  const answer = dialog.locator('.ai-answer');
  await expect(answer).toHaveText('生成中');
  await expect(dialog).not.toContainText('原先结论');
  await expect(answer).toHaveText('新提示词的结论');
  await expect(dialog.locator('.ai-heading')).toContainText('首段 2.0 秒 · 总耗时 12.0 秒');
  await expect(dialog).not.toContainText('诊断对比');
  expect(submissions).toEqual([{kind:'failure',run_id:runId,reanalyze:true}]);
  await button.click();
  await expect(dialog.locator('.ai-error')).toContainText('服务中断');
  await expect(answer).toHaveText('新提示词的结论');
  await expect(dialog).toContainText('显示上次完成的分析');
  await expect(dialog.locator('.execution-output')).toHaveText('LOG_TAIL');
});

test('Inkling 快速诊断可以单次切换深度分析，重新分析恢复默认模式', async ({page}) => {
  const fast = {id:'fast',status:'done',model:'Inkling-2',answer:'快速结论',diagnosis:{inkling_mode:'fast'}};
  await page.route('**/api/taskinfo/run?*', route => route.fulfill(ok({
    record:{status:'failed',pid:'batch',task_name:'测试报表'},content:'LOG_TAIL',
    start_offset:0,next_offset:8,log_size:8,log_unavailable:false,has_more:false,
  })));
  await page.route('**/api/ai/result', route => route.fulfill(ok(
    route.request().postDataJSON().kind === 'failure' ? fast : {status:'missing'})));
  const submissions = [];
  await page.route('**/api/ai/jobs', route => {
    const body = route.request().postDataJSON();
    if (body.kind !== 'failure') return route.fulfill(ok({status:'done'}));
    submissions.push(body);
    return route.fulfill(ok(body.deep ? {...fast,id:'deep',previous:fast,answer:'深度结论',
      diagnosis:{inkling_mode:'deep'}} : fast));
  });
  await page.goto('/#matrix?tab=recent');
  await page.locator('.recent-cell:enabled').click();
  const dialog = page.locator('.execution-modal');
  await dialog.getByRole('button',{name:'深度分析'}).click();
  await expect(dialog.locator('.ai-heading')).toContainText('深度诊断');
  await expect(dialog.locator('.ai-answer')).toHaveText('深度结论');
  await expect(dialog).not.toContainText('快速结论');
  await dialog.getByRole('button',{name:'重新分析'}).click();
  await expect(dialog.getByRole('button',{name:'深度分析'})).toBeEnabled();
  expect(submissions).toEqual([{kind:'failure',run_id:runId,reanalyze:true,deep:true},
    {kind:'failure',run_id:runId,reanalyze:true}]);
});

test('同类故障在执行详情展示真实计数，已有分析完成前不会再提交', async ({page}) => {
  await page.route('**/api/taskinfo/run?*', route => route.fulfill(ok({
    record:{status:'failed',pid:'batch',task_name:'测试报表'},content:'LOG_TAIL',
    start_offset:0,next_offset:8,log_size:8,log_unavailable:false,has_more:false,
  })));
  const stats = {fingerprint:'c3fe930f71',days:30,first_at:'2026-12-12 08:00:00',
    last_at:'2026-12-12 08:01:00',occurrences:2,analyses:0};
  let submitted = 0, reads = 0;
  await page.route('**/api/ai/jobs', route => {
    if (route.request().postDataJSON().kind === 'failure') submitted++;
    return route.fulfill(ok({status:'done'}));
  });
  await page.route('**/api/ai/result', route => {
    if (route.request().postDataJSON().kind !== 'failure') return route.fulfill(ok({status:'missing'}));
    return route.fulfill(ok(++reads === 1 ? {status:'matching',fault_stats:stats} :
      {status:'done',answer:'检查文件名',diagnosis:{reused:true},fault_stats:{...stats,analyses:1}}));
  });
  await page.goto('/#matrix?tab=recent');
  await page.locator('.recent-cell:enabled').click();
  const dialog = page.locator('.execution-modal');
  const counts = dialog.getByRole('region',{name:'同类故障统计'});
  await expect(counts).toContainText('累计发生 2 次');
  await expect(counts).toContainText('AI 实际分析 0 次');
  await expect(dialog).toContainText('无需再次排队');
  await expect(counts).toContainText('AI 实际分析 1 次');
  await expect(counts).toContainText('c3fe930f71');
  await expect(counts).toContainText('最近 2026-12-12 08:01:00');
  await expect(dialog.locator('.ai-answer')).toHaveText('检查文件名');
  await expect(dialog.getByRole('button',{name:'重新分析'})).toBeEnabled();
  expect(submitted).toBe(0);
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
  const preview = page.getByLabel('发布版本预览');
  await expect(preview.locator('.ai-answer')).toHaveText('报表的写入逻辑发生变化。');
  await preview.getByRole('button',{name:/修改 report\.py/}).click();
  await expect(preview.locator('.release-code pre')).toHaveText('+write_report()');
  expect(requests).toEqual([{kind:'release',pid:'batch',version:'v2'}]);
});
