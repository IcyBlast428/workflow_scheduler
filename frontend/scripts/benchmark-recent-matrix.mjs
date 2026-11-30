// Isolated Vite component and real Chromium; no platform account or running service is needed.
import {createServer} from 'vite';
import {chromium} from '@playwright/test';
import {fileURLToPath} from 'node:url';

const root = fileURLToPath(new URL('..', import.meta.url));
const server = await createServer({root, optimizeDeps:{include:['vue']}, server:{host:'127.0.0.1',port:0}, plugins:[{
  name:'matrix-benchmark',
  configureServer(vite) {
    vite.middlewares.use('/bench.html', (_request, response) => {
      response.setHeader('Content-Type','text/html');
      response.end('<meta charset="utf-8"><main id="bench" style="max-width:1000px"></main><script type="module" src="/@id/virtual:matrix-bench"></script>');
    });
  },
  resolveId(id) { if(id === 'virtual:matrix-bench') return id; },
  load(id) { if(id === 'virtual:matrix-bench') return `
    import {createApp} from 'vue';
    import Recent from '/src/components/RecentExecutionMatrix.vue';
    import '/src/styles.css';
    localStorage.setItem('wfs:recent-results:v1:bench',JSON.stringify({limit:25}));
    createApp(Recent,{active:true,userKey:'bench'}).mount('#bench');`; },
}]});
let browser;
try {
  await server.listen();
  browser = await chromium.launch();
  const page = await browser.newPage({viewport:{width:1100,height:900}});
  let revision=0;
  const tasks=Array.from({length:150},(_,i)=>({pid:'task-'+i,name:'任务 '+i,group:'组 '+Math.floor(i/15),
    records:Array.from({length:25},(_,j)=>({key:i+'-'+j,run_id:i+'-'+j,pid:'task-'+i,status:'success',time:'2026-11-30 12:00:00'}))}));
  await page.route('**/api/**',async route=>{
    const url=new URL(route.request().url());
    if(!url.pathname.endsWith('matrix-recent'))return route.fulfill({json:{code:20000,data:{}}});
    const incremental=Boolean(url.searchParams.get('cursor'));
    const data={tasks:incremental?[tasks[0]]:tasks,limit:25,cursor:String(revision),incremental,removed:[]};
    await route.fulfill({json:{code:20000,data}});
  });
  await page.goto('http://127.0.0.1:'+server.httpServer.address().port+'/bench.html');
  await page.locator('.recent-task').first().waitFor();
  const count=await page.locator('.recent-cell').count();
  const elapsed=[];
  for(let i=0;i<6;i++){
    revision++;tasks[0].name='变更任务 '+revision;
    const value=await page.evaluate(name=>new Promise((resolve,reject)=>{
      const start=performance.now();
      const timeout=setTimeout(()=>reject(new Error('matrix update did not render within 10 seconds')),10000);
      const observe=new MutationObserver(()=>{
        if(document.querySelector('.recent-task-name')?.textContent.trim()!==name)return;
        observe.disconnect();
        clearTimeout(timeout);
        requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(performance.now()-start)));
      });
      observe.observe(document.querySelector('.recent-executions'),{subtree:true,childList:true,characterData:true});
      window.dispatchEvent(new CustomEvent('wfs:matrix-refresh'));
    }),tasks[0].name);
    if(i)elapsed.push(value);
  }
  console.log(JSON.stringify({tasks:150,depth:25,buttons:count,update_ms_median:elapsed.sort((a,b)=>a-b)[2]}));
} finally {
  await browser?.close();
  await server.close();
}
