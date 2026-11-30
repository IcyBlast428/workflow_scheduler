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
async function checkLogSpacing(dialog) {
  await expect(dialog.locator('.execution-output')).toHaveText(logText);
  const geometry=await dialog.locator('.execution-log-panel').evaluate(panel=>{
    const [navigation,search]=panel.querySelectorAll('.filter-actions');
    const output=panel.querySelector('pre');
    const n=navigation.getBoundingClientRect(),s=search.getBoundingClientRect(),o=output.getBoundingClientRect();
    return {firstGap:s.top-n.bottom,secondGap:o.top-s.bottom,overflow:panel.scrollWidth-panel.clientWidth};
  });
  expect(geometry.firstGap).toBeGreaterThanOrEqual(10);
  expect(geometry.secondGap).toBeGreaterThanOrEqual(10);
  expect(geometry.overflow).toBeLessThanOrEqual(1);
  const follow=dialog.locator('.execution-log-follow');
  const alignment=await follow.evaluate(label=>{
    const checkbox=label.querySelector('input').getBoundingClientRect();
    const range=document.createRange();range.selectNode(label.lastChild);const text=range.getBoundingClientRect();
    return {textHeight:text.height,centerDifference:Math.abs((checkbox.top+checkbox.bottom-text.top-text.bottom)/2)};
  });
  expect(alignment.textHeight).toBeLessThan(28);
  expect(alignment.centerDifference).toBeLessThan(4);
}

test('whole-log search continues through empty windows, opens exact context and returns to the live tail',async({page})=>{
  const query='查询耗时', before='上文\n', hit={before, text:query, after:' 180ms', offset:12007, context_offset:12000};
  const requests=[];
  await page.route('**/api/taskinfo/run-log-search',async route=>{
    const body=route.request().postDataJSON();
    requests.push(body);
    const first=body.offset===0, found=body.offset===10000;
    await route.fulfill({json:{code:20000,data:{
      matches:found?[hit]:[], next_offset:first?10000:found?14000:15000, snapshot_size:15000,has_more:first||found
    }}});
  });
  await page.route('**/api/taskinfo/run?**',route=>{
    const history=new URL(route.request().url()).searchParams.get('offset')==='12000';
    return route.fulfill({json:{code:20000,data:{
      record:{pid:'acceptance__slow',task_name:'日志检索检查',status:'success'},
      content:history?before+query+' 180ms\n更多上下文':'最新输出',start_offset:history?12000:14988,
      next_offset:15000,log_size:15000,log_unavailable:false,has_more:false
    }}});
  });
  await login(page,'matrix?tab=logs&run='+runId);
  const dialog=page.locator('.execution-modal');
  const field=dialog.getByLabel('搜索当前日志片段');
  await expect(dialog.locator('.execution-output')).toHaveText('最新输出');
  await field.fill(query);
  await field.press('Enter');
  const result=dialog.getByRole('button',{name:/字节 12007/});
  await expect(result).toContainText(query);
  expect(requests.map(r=>[r.run_id,r.offset,r.snapshot_size])).toEqual([[runId,0,null],[runId,10000,15000]]);
  await dialog.getByRole('button',{name:'下一批匹配'}).click();
  await expect(dialog.getByRole('status')).toContainText('共找到 1 处匹配');
  await dialog.getByRole('button',{name:'上一批匹配'}).click();
  await result.click();
  await expect(dialog.locator('.execution-output mark')).toHaveText(query);
  await expect(dialog.locator('.execution-output')).toContainText('更多上下文');
  await dialog.getByRole('button',{name:'最新日志'}).click();
  await expect(dialog.locator('.execution-output')).toHaveText('最新输出');
});

test('switching away from logs pauses a search and editing clears the old result',async({page})=>{
  await mockExecution(page);
  let release;
  const wait=new Promise(resolve=>{release=resolve;});
  await page.route('**/api/taskinfo/run-log-search',async route=>{
    await wait;
    await route.fulfill({json:{code:20000,data:{matches:[{offset:0,context_offset:0,before:'',text:'旧',after:''}],next_offset:3,snapshot_size:3,has_more:false}}}).catch(()=>{});
  });
  await login(page,'matrix?tab=logs&run='+runId);
  const dialog=page.locator('.execution-modal'), field=dialog.getByLabel('搜索当前日志片段');
  await field.fill('旧');
  await field.press('Enter');
  await expect(dialog.getByRole('button',{name:'暂停搜索'})).toBeVisible();
  await dialog.getByRole('button',{name:'输出文件',exact:true}).click();
  release();
  await dialog.getByRole('button',{name:'执行日志',exact:true}).click();
  await expect(dialog.getByRole('button',{name:'继续搜索'})).toBeVisible();
  await field.fill('business_date');
  await expect(dialog.getByRole('button',{name:'继续搜索'})).toHaveCount(0);
  await expect(dialog.getByLabel('日志匹配位置')).toHaveCount(0);
  await expect(dialog.locator('.execution-output')).toContainText('business_date');
  await expect(dialog.locator('.execution-output')).not.toContainText('long-log');
});
for(const embedded of [false,true]) test(`${embedded?'embedded':'standalone'} execution keeps tool gaps and wraps long logs at desktop and narrow widths`,async({page})=>{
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
    await page.setViewportSize(size);await checkLogSpacing(dialog);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  }
  await dialog.getByRole('button',{name:'输出文件',exact:true}).click();
  const outputs=dialog.getByLabel('本次执行输出文件');
  await expect(outputs).toContainText('此目录还没有输出文件');
  expect(await outputs.locator(':scope > .loading-status').evaluate(el=>el.getBoundingClientRect().height)).toBeLessThanOrEqual(4);
  expect(await outputs.locator(':scope > .filter-actions').count()).toBe(1);
  await dialog.getByRole('button',{name:'执行日志',exact:true}).click();
  await checkLogSpacing(dialog);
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
