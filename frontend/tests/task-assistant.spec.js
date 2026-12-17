import {test,expect} from '@playwright/test';

const ok = data=>({json:{code:20000,data}});
const tasks=['诊断 · 订单金额汇总','诊断 · 仓库库存导入','示例 · 多文件参数报表','示例 · 排队与资源观察'].map((name,i)=>({
  name,pid:'task'+i,version:['c'.repeat(32),'main.py'],state:i===0?'ready':'pending',
  summary:i===0?'按订单汇总金额':'',files:['main.py']
}));
async function setup(page,offline=false,runs=[]){
  let chats=[], posted=[];
  await page.route('**/api/**',route=>{
    const req=route.request(), path=new URL(req.url()).pathname;
    if(path==='/api/user/info') return route.fulfill(ok({name:'admin',roles:['admin'],csrf_token:'test'}));
    if(path==='/api/ai/status') return route.fulfill(ok({status:offline?'unavailable':'ready'}));
    if(path==='/api/ai/assistant'){
      if(req.method()==='GET') return route.fulfill(ok({model:'Inkling-2',precompute:true,tasks,chats}));
      const body=req.postDataJSON();
      if(body.action==='delete'){chats=[];return route.fulfill(ok({deleted:true}));}
      posted.push(body);
      const sources=tasks.filter(t=>body.pids.includes(t.pid));
      if(!chats.length)chats.push({id:'chat',title:body.question,turns:[]});
      chats[0].turns.push({question:body.question,answer:'回答 '+posted.length,sources,runs,model:'Inkling-2',timing:{total_ms:5250}});
      return route.fulfill(ok({id:'job',status:'running',chat_id:'chat',answer:'正在汇总',sources,runs}));
    }
    if(path==='/api/ai/job')return route.fulfill(ok({id:'job',status:'done',chat_id:'chat'}));
    return route.fulfill(ok({ready:true,status:'ok'}));
  });
  await page.goto('/admin/#assistant');
  await expect(page.getByRole('heading',{name:'想了解哪个任务？'})).toBeVisible();
  return posted;
}
test('指定多个任务，流式对话、追问、重开和删除历史',async({page})=>{
  await page.setViewportSize({width:1440,height:900});
  const requests=await setup(page);
  if(process.env.WFS_CAPTURE)await page.screenshot({path:'/tmp/wfs-assistant-desktop.png'});
  const text=page.getByLabel('向任务助手提问');
  await text.fill('@');
  await page.getByLabel('筛选任务').fill('订单');
  await page.locator('.option').first().click();
  await page.getByRole('button',{name:'@ 指定任务'}).click();
  await page.locator('.option').nth(1).click();
  await text.fill('输入有哪些？');
  await text.press('Enter');
  await expect(page.getByText('正在汇总',{exact:true})).toBeVisible();
  await expect(page.getByText('回答 1')).toBeVisible();
  await text.fill('再具体一些');
  await page.getByRole('button',{name:'发送'}).click();
  await expect(page.getByText('回答 2')).toBeVisible();
  expect(requests[1]).toMatchObject({pids:['task0','task1'],turn:1,chat_id:'chat'});
  await page.reload();
  await page.locator('.history-row .title').click();
  await expect(page.getByText('回答 2')).toBeVisible();
  await page.getByRole('button',{name:/删除对话/}).click();
  await page.getByRole('button',{name:'删除',exact:true}).click();
  await expect(page.locator('.history-row')).toHaveCount(0);
});
test('离线可查阅任务知识，窄屏可操作',async({page})=>{
  await page.setViewportSize({width:390,height:844});
  await setup(page,true);
  if(process.env.WFS_CAPTURE)await page.screenshot({path:'/tmp/wfs-assistant-mobile.png'});
  await page.locator('.suggestion').first().click();
  await expect(page.getByRole('button',{name:'发送'})).toBeDisabled();
  await page.getByRole('button',{name:'知识库',exact:true}).click();
  await page.getByLabel('搜索知识库').fill('汇总');
  await page.locator('.entry summary').click();
  await expect(page.getByText('按订单汇总金额')).toBeVisible();
  await expect(page.getByRole('button',{name:'重新学习'})).toBeDisabled();
  expect(await page.evaluate(()=>document.body.scrollWidth<=innerWidth)).toBeTruthy();
});

test('引用最近失败并打开准确的执行日志，后续成功单独显示',async({page})=>{
  const id='a'.repeat(32);
  const snapshot={pid:'task0',summary:'最近 10 次 · 已结束 2 次 · 成功率 50.0%',focus:id,log:true,items:[
    {id:'b'.repeat(32),time:'2026-12-08 20:43:07',status:'success',label:'成功',retry:1,seconds:.317},
    {id,time:'2026-12-08 20:42:53',status:'failed',label:'失败',seconds:.365}]};
  const requests=await setup(page,false,[snapshot]);
  await page.locator('.suggestion').first().click();
  await page.getByRole('button',{name:'发送'}).click();
  const card=page.getByRole('region',{name:'平台执行记录'});
  await expect(card).toContainText('成功率 50.0%');
  await expect(card.locator('.focused')).toContainText('失败');
  await expect(page.getByText('回答 1')).toBeVisible();
  expect(requests[0].question).toContain('执行失败');
  await page.reload();
  await page.locator('.history-row .title').click();
  await expect(card.locator('.run-row').first()).toContainText('第 1 次重试');
  if(process.env.WFS_CAPTURE)await page.screenshot({path:'/tmp/wfs-run-chat.png'});
  await page.setViewportSize({width:390,height:844});
  await expect(card).toBeVisible();
  expect(await card.evaluate(el=>el.scrollWidth<=el.clientWidth)).toBeTruthy();
  await page.route('**/api/taskinfo/run?*',route=>{
    const run=new URL(route.request().url()).searchParams.get('run_id');
    return route.fulfill(ok({record:{pid:'task0',task_name:'订单金额汇总',status:'failed'},content:run,
      start_offset:0,next_offset:32,log_size:32,log_unavailable:false,has_more:false}));
  });
  await page.route('**/api/ai/result',route=>route.fulfill(ok({status:'done',answer:'已诊断'})));
  await card.locator('.focused').click();
  await expect(page.locator('.execution-modal .execution-output')).toHaveText(id);
  await expect(page).toHaveURL(new RegExp('#assistant.*run='+id));
});
