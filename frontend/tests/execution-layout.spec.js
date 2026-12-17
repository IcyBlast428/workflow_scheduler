import {test, expect} from '@playwright/test';

const runId='e'.repeat(32);
const logText='{"business_date":"2026-11-15","amount":100}\n'+'long-log-'.repeat(120);
async function mockExecution(page) {
  await page.route('**/api/taskinfo/run?**',route=>route.fulfill({json:{code:20000,data:{
    record:{pid:'acceptance__slow',task_name:'执行布局检查',status:'success',source:'manual',actor:'admin',start_time:'2026-11-15 12:00:00',end_time:'2026-11-15 12:00:01'},
    content:logText,start_offset:0,next_offset:logText.length,log_size:logText.length,log_unavailable:false,has_more:false,
  }}}));
  await page.route('**/api/taskinfo/artifacts?**',route=>route.fulfill({json:{code:20000,data:{entries:[],directory:'',offset:0,has_more:false,truncated:false}}}));
}
async function login(page,hash) {
  await page.goto('/#'+hash);
  await page.getByLabel('用户名',{exact:true}).fill('admin');
  await page.getByLabel('密码',{exact:true}).fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  await expect(page.locator('.app-shell')).toBeVisible();
}
async function checkLogLayout(dialog) {
  const panel=dialog.locator('.execution-log-panel');
  await expect(panel.getByLabel('日志阅读工具')).toBeVisible();
  await expect(panel.getByLabel('日志分段导航')).toHaveCount(0);
  await expect(panel.locator(':scope > .execution-output')).toHaveCount(1);
  await expect(panel.locator('.execution-output')).toBeVisible();
  await expect(panel.locator('.execution-output')).toHaveText(logText);
  expect(await panel.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
}

for(const embedded of [false,true]) test(`${embedded?'embedded':'standalone'} execution displays short logs directly at desktop and narrow widths`,async({page})=>{
  await page.setViewportSize({width:1440,height:1000});await mockExecution(page);
  await login(page,embedded?`tasks?pid=acceptance__slow&detail=runs&detailRun=${runId}`:`matrix?tab=logs&run=${runId}`);
  const dialog=page.locator(embedded?'.task-workbench .embedded-workspace':'.execution-modal');
  await expect(dialog).toBeVisible();
  if (!embedded) {
    await expect(dialog.locator('.execution-output')).toHaveText(logText);
    const unused=await dialog.evaluate(el=>{const body=el.querySelector('.execution-body'),output=el.querySelector('.execution-output');return body.getBoundingClientRect().bottom-output.getBoundingClientRect().bottom-parseFloat(getComputedStyle(body).paddingBottom);});
    expect(unused).toBeLessThan(3);
    expect(unused).toBeGreaterThanOrEqual(-1);
  }
  for(const size of [{width:1440,height:1000},{width:768,height:900},{width:390,height:844}]) {
    await page.setViewportSize(size);await checkLogLayout(dialog);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  }
  await dialog.getByRole('button',{name:'输出文件',exact:true}).click();
  const outputs=dialog.getByLabel('本次执行输出文件');
  await expect(outputs).toContainText('此目录还没有输出文件');
  expect(await outputs.locator(':scope > .loading-status').evaluate(el=>el.getBoundingClientRect().height)).toBeLessThanOrEqual(4);
  expect(await outputs.locator(':scope > .filter-actions').count()).toBe(1);
  await dialog.getByRole('button',{name:'执行日志',exact:true}).click();
  await checkLogLayout(dialog);
  await page.screenshot({path:`test-results/execution-layout-${embedded?'embedded':'standalone'}-mobile.png`});
});

for(const viewport of [{width:1440,height:1000},{width:390,height:844}]) test(`large multiline logs stay bounded and open at the tail at ${viewport.width}px`,async({page})=>{
  await page.setViewportSize(viewport);
  const content=Array.from({length:2000},(_,i)=>`Line ${i+1}: task output with diagnostic details`).join('\n');
  await page.route('**/api/taskinfo/run?**',route=>route.fulfill({json:{code:20000,data:{
    record:{pid:'acceptance__slow',task_name:'多行日志布局检查',status:'success'},content,
    start_offset:0,next_offset:content.length,log_size:content.length,log_unavailable:false,has_more:false,
  }}}));
  await login(page,`matrix?tab=logs&run=${runId}`);
  const output=page.locator('.execution-modal .execution-output');
  await expect(output).toContainText('Line 2000:');
  await expect.poll(()=>output.evaluate(el=>el.scrollHeight-el.clientHeight-el.scrollTop)).toBeLessThan(2);
  const size=await output.evaluate(el=>({height:el.clientHeight,content:el.scrollHeight,width:el.clientWidth,scrollWidth:el.scrollWidth}));
  expect(size.height).toBeGreaterThan(150);
  expect(size.height).toBeLessThan(viewport.height);
  expect(size.content).toBeGreaterThan(size.height*2);
  expect(size.scrollWidth).toBeLessThanOrEqual(size.width+1);
});

test('new output leaves a manually scrolled log in place', async ({page}) => {
  const initial = '任务运行中\n'.repeat(200);
  const latest = '任务执行结束\n';
  const initialSize = Buffer.byteLength(initial);
  const finalSize = initialSize + Buffer.byteLength(latest);
  let finished = false;
  await page.route('**/api/taskinfo/run?**', route => {
    const tail = new URL(route.request().url()).searchParams.get('offset') === 'tail';
    return route.fulfill({json: {code: 20000, data: {
      record: {pid: 'acceptance__slow', task_name: '实时日志', status: finished ? 'success' : 'running'},
      content: tail ? initial : finished ? latest : '',
      start_offset: tail ? 0 : initialSize,
      next_offset: finished ? finalSize : initialSize,
      log_size: finished ? finalSize : initialSize,
      log_unavailable: false,
      has_more: false,
    }}});
  });
  await login(page, `matrix?tab=logs&run=${runId}`);
  const output = page.locator('.execution-modal .execution-output');
  await expect(output).toContainText('任务运行中');
  await expect.poll(() => output.evaluate(el => el.scrollTop)).toBeGreaterThan(0);
  await output.evaluate(el => { el.scrollTop = 0; });
  finished = true;
  await expect(output).toContainText(latest.trim());
  expect(await output.evaluate(el => el.scrollTop)).toBe(0);
  await page.getByRole('button', { name: '跳到新输出' }).click();
  await expect.poll(() => output.evaluate(el => el.scrollHeight - el.scrollTop - el.clientHeight)).toBeLessThan(2);
  await expect(page.getByRole('button', { name: '跳到新输出' })).toBeHidden();
});

test('the wide execution drawer compares diagnosis with verified original log lines', async ({page}) => {
  await page.setViewportSize({width:1700,height:1000});
  const earlier = '较早的任务输出\r\n';
  const prefix = '开始处理业务日期\r\n';
  const problem = 'RuntimeError: 缺少测试配置 <entry>';
  const current = `${prefix}${problem}\r\n保留正常输出\r\n`;
  const tailStart = Buffer.byteLength(earlier);
  const size = tailStart + Buffer.byteLength(current);
  const start = tailStart + Buffer.byteLength(prefix);
  const end = start + Buffer.byteLength(problem);

  await page.route('**/api/taskinfo/run?**', route => {
    const first = new URL(route.request().url()).searchParams.get('offset') === '0';
    return route.fulfill({json:{code:20000,data:{
      record:{pid:'acceptance__slow',task_name:'异常执行',status:'failed'},
      content:first ? earlier : current, start_offset:first ? 0 : tailStart, log_size:size,
      next_offset:first ? tailStart : size, log_unavailable:false, has_more:first,
    }}});
  });
  await page.route(/\/api\/ai\/status(?:\?|$)/, route => route.fulfill({json:{code:20000,data:{status:'ready'}}}));
  await page.route('**/api/ai/result', route => route.fulfill({json:{code:20000,data:{
    status:'done', answer:'请核对任务配置。', highlights:[{start,end},{start:tailStart + 3,end:start - 2}],
  }}}));
  await login(page, `matrix?tab=logs&run=${runId}`);

  const drawer = page.getByRole('dialog',{name:'本次执行：异常执行'});
  const log = drawer.locator('.execution-output');
  const diagnosis = drawer.getByRole('region',{name:'AI 分析失败原因'});
  await expect(diagnosis).toContainText('请核对任务配置。');
  await expect(log.locator('.log-highlight')).toHaveText(problem);
  expect(await log.textContent()).toBe(current);
  await expect(log.locator('.log-highlight')).toHaveCSS('color','rgb(248, 113, 113)');
  await expect(log).not.toHaveCSS('color','rgb(248, 113, 113)');
  await expect.poll(() => drawer.evaluate(el => {
    const right = el.parentElement.getBoundingClientRect().right;
    return Math.round(right - el.getBoundingClientRect().right);
  })).toBe(12);
  expect((await drawer.boundingBox()).width).toBeGreaterThan(1200);
  const logBounds = await drawer.locator('.execution-log-panel').boundingBox();
  const diagnosisBounds = await diagnosis.boundingBox();
  expect(diagnosisBounds.x).toBeGreaterThanOrEqual(logBounds.x + logBounds.width);
  expect(diagnosisBounds.y).toBe(logBounds.y);

  await drawer.getByRole('button',{name:'日志开头',exact:true}).click();
  await expect(log).toHaveText(earlier.trim());
  await expect(log.locator('.log-highlight')).toHaveCount(0);
  await drawer.getByRole('button',{name:'最新日志',exact:true}).click();
  await expect(log.locator('.log-highlight')).toHaveText(problem);
  await expect(drawer.getByRole('button',{name:/再执行一次|按历史参数重跑/})).toHaveCount(0);

  await page.setViewportSize({width:390,height:844});
  const narrowLog = await drawer.locator('.execution-log-panel').boundingBox();
  const narrowDiagnosis = await diagnosis.boundingBox();
  expect(narrowDiagnosis.x).toBe(narrowLog.x);
  expect(narrowDiagnosis.y).toBeGreaterThanOrEqual(narrowLog.y + narrowLog.height);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});

test('log search and clue navigation preserve the original output and stay local', async ({ page }) => {
  const original = '初始 [v1.0]\r\n' + '继续处理任务\n'.repeat(65)
    + 'RuntimeError: 请检查配置 <entry>\r\n任务失败 [V1.0]\n' + '数据'.repeat(320);
  const size = Buffer.byteLength(original);
  let reads = 0;
  await page.route('**/api/taskinfo/run?**', route => {
    reads++;
    return route.fulfill({ json: { code: 20000, data: {
      record: { run_id: runId, pid: 'job', task_name: '报表校验', source: 'scheduled', status: 'failed',
        start_time: '2026-12-04 11:00:00', end_time: '2026-12-04 11:00:14' },
      failure_evidence: { category: '进程异常退出', log_available: true,
        log_clue: 'RuntimeError: 请检查配置 <entry>', next_check: '核对入口文件和配置。',
        log_offset: Buffer.byteLength(original.slice(0, original.indexOf('RuntimeError'))) },
      content: original, start_offset: 0, next_offset: size, log_size: size, has_more: false,
    } } });
  });
  await page.route('**/api/ai/status**', route => route.fulfill({ json: { code: 20000, data: { status: 'disabled' } } }));
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: text => { window.copiedText = text; } } });
  });
  await page.setViewportSize({ width: 1366, height: 910 });
  await login(page, 'matrix?run=' + runId);
  const dialog = page.locator('.execution-modal');
  const output = dialog.locator('.execution-output');
  const search = dialog.getByLabel('查找当前段');
  const current = output.locator('.log-current');
  await search.fill('[v1.0]');
  await expect(current).toHaveText('[v1.0]');
  await expect(current).toBeInViewport();
  await search.press('Enter');
  await expect(current).toHaveText('[V1.0]');
  await expect(current).toBeInViewport();
  await search.press('Shift+Enter');
  await expect(current).toHaveText('[v1.0]');
  await search.fill('.*');
  await expect(dialog.getByText('无匹配')).toBeVisible();
  await dialog.getByRole('button', { name: '异常关键词' }).click();
  await expect(current).toHaveText('RuntimeError');
  await expect(output.locator('.log-evidence').first()).toHaveText('RuntimeError');
  await expect(output.locator('entry')).toHaveCount(0);
  await page.screenshot({ path: 'test-results/log-reading.png' });
  await dialog.getByRole('button', { name: '下一处' }).click();
  await expect(current).toHaveText('失败');
  await dialog.getByRole('button', { name: '复制本段' }).click();
  await expect(dialog.getByRole('button', { name: '已复制' })).toBeVisible();
  expect(await page.evaluate(() => window.copiedText)).toEqual(original);
  await dialog.getByRole('button', { name: '自动换行' }).click();
  await expect(output).toHaveCSS('white-space', 'pre');
  await page.setViewportSize({ width: 320, height: 650 });
  expect(await dialog.locator('.execution-body').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  expect(await output.textContent()).toBe(original);
  expect(reads).toBe(1);
});

test('paused output ignores a pending response and resumes from the last accepted byte', async ({ page }) => {
  await page.clock.install();
  const initial = '已启动\n';
  const start = Buffer.byteLength(initial);
  const requests = [];
  let release;
  await page.route('**/api/taskinfo/run?**', async route => {
    requests.push(new URL(route.request().url()).searchParams.get('offset'));
    const index = requests.length;
    if (index === 2) await new Promise(resolve => { release = resolve; });
    const content = index === 1 ? initial : index === 2 ? '迟到的内容' : '执行完成';
    const from = index === 1 ? 0 : start;
    const next = from + Buffer.byteLength(content);
    await route.fulfill({ json: { code: 20000, data: {
      record: { pid: 'job', task_name: '实时日志', status: index > 2 ? 'success' : 'running' },
      content, start_offset: from, next_offset: next, log_size: next, has_more: false,
    } } });
  });
  await login(page, 'matrix?run=' + runId);
  const dialog = page.locator('.execution-modal');
  const output = dialog.locator('.execution-output');
  await expect(output).toHaveText(initial);
  await page.clock.fastForward(1600);
  await expect.poll(() => requests.length).toBe(2);
  await dialog.getByRole('button', { name: '暂停刷新' }).click();
  const response = page.waitForResponse('**/api/taskinfo/run?**');
  release();
  await (await response).finished();
  await page.clock.fastForward(5000);
  await expect(output).toHaveText(initial);
  expect(requests).toEqual(['tail', String(start)]);
  await dialog.getByRole('button', { name: '继续刷新' }).click();
  await expect(output).toHaveText(initial + '执行完成');
  await page.clock.fastForward(5000);
  expect(requests).toEqual(['tail', String(start), String(start)]);
});

for (const embedded of [false,true]) test('trace links historical code independently of AI ' + (embedded?'embedded':'drawer'), async ({page}) => {
  await page.setViewportSize({width:1706,height:1120});
  const file = '/old/install/task/releases/'+'a'.repeat(32)+'/code/main.py';
  const messages = ['执行来源：manual 业务日期：2026-12-08','Traceback (most recent call last):',
    '  File "/platform/worker.py", line 41, in <module>', '    runpy.run_path(args.entry)',
    '  File "'+file+'", line 13, in <module>', '    main()', '  File "'+file+'", line 10, in main',
    '    raise RuntimeError("演示失败")', 'RuntimeError: 预期的演示失败，请检查重试请求。'];
  const content=messages.join('\r\n')+'\r\n', size=Buffer.byteLength(content);
  const lines=['def main():','    settings = load_config()','    rows = fetch_rows()','    # 模拟一次任务执行',
    '    print("开始处理")','    if settings.simulate_failure:', '        raise RuntimeError("演示失败")',
    '    write_result(rows)','', 'if __name__ == "__main__": main()'];
  const frames=[4,6].map((i,n)=>{
    const start=Buffer.byteLength(content.slice(0,content.indexOf(messages[i])));
    return {file:'main.py',line:n?10:13,start,end:start+Buffer.byteLength(messages[i]),first:4,lines};
  });
  await page.route('**/api/taskinfo/run?**',route=>route.fulfill({json:{code:20000,data:{
    record:{pid:'acceptance__slow',task_name:'示例 · 失败与自动重试',status:'failed',source:'manual',
      start_time:'2026-12-08 20:42:56',end_time:'2026-12-08 20:42:56.400',code_version:{task_release:'a'.repeat(32)}},
    failure_evidence:{category:'进程异常退出',log_clue:messages.at(-1),log_available:true,log_offset:size-Buffer.byteLength(messages.at(-1))-2},
    content,start_offset:0,next_offset:size,log_size:size,log_unavailable:false,has_more:false,
  }}}));
  await page.route('**/api/taskinfo/run-frames?**',route=>route.fulfill({json:{code:20000,data:frames}}));
  await page.route(/\/api\/ai\/status(?:\?|$)/, route=>route.fulfill({json:{code:20000,data:{status:embedded?'unavailable':'ready'}}}));
  await page.route('**/api/ai/result',route=>route.fulfill({json:{code:20000,data:embedded?{status:'missing'}:
    {id:'fault',status:'done',model:'Qwen3.8-27B',diagnosis:{with_code:true},answer:'演示任务主动触发了异常。'}}}));
  await login(page,embedded?`tasks?pid=acceptance__slow&detail=runs&detailRun=${runId}`:`matrix?tab=logs&run=${runId}`);
  const dlg=page.locator(embedded?'.task-workbench .embedded-workspace':'.execution-modal');
  await expect(dlg.locator('.trace-wire')).toBeVisible();
  await expect(dlg.locator('.source-line.selected')).toContainText('raise RuntimeError');
  expect(await dlg.locator('.execution-output').textContent()).toBe(content);
  if(embedded) await expect(dlg.locator('.trace-notice')).toContainText('AI 暂不可用');
  else await expect(dlg.locator('.ai-heading')).toContainText('Qwen');
  await dlg.locator('.log-frame').first().click();
  await expect(dlg.locator('.source-line.selected')).toContainText('13');
  await dlg.getByRole('button',{name:'隐藏连线'}).click();
  await expect(dlg.locator('.trace-wire')).toHaveCount(0);
  await dlg.getByRole('button',{name:'显示连线'}).click();
  await dlg.locator('.trace-path button').nth(1).click();
  await expect(dlg.locator('.source-line.selected')).toContainText('10');
  await dlg.getByLabel('查找当前段').fill('main.py');
  expect(await dlg.locator('.execution-output').textContent()).toBe(content);
  await page.setViewportSize({width:390,height:844});
  await expect.poll(async()=>dlg.locator('.trace-wire path').getAttribute('d')).toContain('V');
  expect(await dlg.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
});
