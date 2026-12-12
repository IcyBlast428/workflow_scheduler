import assert from 'node:assert/strict';
import {readFile,writeFile,unlink} from 'node:fs/promises';
import {createRenderer,ref,reactive} from 'vue';
import {recentDates} from '../src/timebase.js';
const files=['api','logs','live'].map(name=>new URL(`.log-updates-${process.pid}-${name}.mjs`,import.meta.url));
const [mock,logModule,liveModule]=files;
const timers=new Map();let id=0,app;
const renderer = createRenderer({
 insert() {}, remove() {}, createElement: () => ({}), createText: () => ({}), createComment: () => ({}),
 setText() {}, setElementText() {}, parentNode: () => null, nextSibling: () => null, patchProp() {},
});
globalThis.setTimeout=fn=>{timers.set(++id,fn);return id;};globalThis.clearTimeout=id=>timers.delete(id);
globalThis.window={addEventListener(){},removeEventListener(){}};
globalThis.document={visibilityState:'visible',hidden:false,addEventListener(){},removeEventListener(){}};
const flush=async()=>{for(let i=0;i<12;i++)await Promise.resolve();};
try{
 await writeFile(mock,`export const logs=[],events=[];export const api={taskLogs:params=>new Promise((resolve,reject)=>logs.push({params,resolve,reject})),events:params=>new Promise((resolve,reject)=>events.push({params,resolve,reject}))};`);
 await writeFile(logModule,(await readFile(new URL('../src/composables/useLogWorkspace.js',import.meta.url),'utf8')).replace("'../api.js'",JSON.stringify(mock.href)).replace("'../timebase.js'",JSON.stringify(new URL('../src/timebase.js',import.meta.url).href)));
 await writeFile(liveModule,(await readFile(new URL('../src/composables/useLiveUpdates.js',import.meta.url),'utf8')).replace("'../api.js'",JSON.stringify(mock.href)).replace("'../timebase.js'",JSON.stringify(new URL('../src/timebase.js',import.meta.url).href)).replace("'./useRefreshLoop.js'",JSON.stringify(new URL('../src/composables/useRefreshLoop.js',import.meta.url).href)));
 const {logs,events}=await import(mock.href),{useLogWorkspace}=await import(logModule.href),{useLiveUpdates}=await import(liveModule.href);
 const token=ref('token'),view=ref('taskLogs'),tasks=reactive({loaded:false,loading:false,error:''});
 const taskReads=[],failures=[];
 const options={markBackendHealthy(){},handleRequestFailure(error){failures.push(error.message);},syncRoute(){}};
 let failTasks=false;
 async function loadTasks(resetPage,options){
  taskReads.push({resetPage,...options});
  tasks.error=failTasks?'temporary':'';
  if (!failTasks) tasks.loaded=true;
 }
 let workspace;
 app=renderer.createApp({setup() {
  workspace=useLogWorkspace(options);
  useLiveUpdates({...options,token,view,tasks,taskLogs:workspace.taskLogs,loadTasks,loadTaskLogs:workspace.loadTaskLogs});
  return () => null;
 }});
 app.mount({});
 const row=id=>({logid:id,id:'task',datetime:id});
 const result=rows=>({data:rows,total:rows.length,next_cursor:'next',has_more:true});
 await flush();
 assert.deepEqual(events[0].params,{scope:'logs'});
 events[0].resolve({logs:{revision:1}});await flush();
 assert.equal(logs.length,0,'A marker before initial loading must not populate rows ahead of the foreground request');
 const initial=workspace.loadTaskLogs();
 assert.equal(logs.length,1,'A live marker during initial loading must not replace its request');
 logs[0].resolve(result([row('old')]));await initial;
 const tick=[...timers.values()][0],next=tick();await flush();
 events[1].resolve({logs:{revision:1}});await next;await flush();
 assert.equal(logs.length,2,'An unchanged marker is retried after initial loading; it must not be lost');
 logs[1].resolve(result([row('new'),row('old')]));await flush();
 assert.deepEqual(workspace.taskLogs.rows.map(row=>row.logid),['old']);
 assert.equal(workspace.taskLogs.newRecords,true);
 assert.equal(workspace.taskLogs.loading,false);
 const apply=workspace.loadTaskLogs(true);logs[2].resolve(result([row('new'),row('old')]));await apply;
 assert.equal(workspace.taskLogs.newRecords,false);assert.equal(workspace.taskLogs.rows[0].logid,'new');
 workspace.taskLogs.draft.taskname='未提交的筛选';
 assert.equal(workspace.taskLogs.hasDraft,true);
 const background=workspace.loadTaskLogs(false,{silent:true,buffer:true});
 assert.equal(logs[3].params.taskname,'','Background reads must retain the applied search');
 logs[3].reject(new Error('temporary'));await background;
 assert.equal(workspace.taskLogs.error,'');assert.ok(workspace.taskLogs.refreshError);assert.equal(workspace.taskLogs.rows[0].logid,'new');
 const pageTwo=workspace.setTaskLogPage(2);
 assert.equal(logs[4].params.taskname,'','Pagination must keep the applied filters');
 assert.equal(logs[4].params.cursor,'next','The previous page cursor stays bound to its original query');
 logs[4].resolve(result([row('page-two')]));await pageTwo;
 const subsequent=tick();await flush();events[2].resolve({logs:{revision:2},tasks:[]});await subsequent;await flush();
 assert.equal(logs.length,5,'New results on page two must not trigger a replacement history query');
 assert.equal(workspace.taskLogs.newRecords,true);assert.equal(workspace.taskLogs.rows[0].logid,'page-two');
 assert.equal(workspace.taskLogs.params.currentPage,2);

 const update=workspace.loadTaskLogs(true);
 assert.equal(logs[5].params.taskname,'','Explicitly refreshing new records must preserve applied filters');
 assert.equal(logs[5].params.cursor,'');
 logs[5].resolve(result([row('newest')]));await update;

 const search=workspace.searchTaskLogs();
 assert.equal(logs[6].params.taskname,'未提交的筛选');
 assert.equal(logs[6].params.cursor,'');
 assert.equal(workspace.taskLogs.rows.length,0,'An in-flight query must not present rows from the previous filters');
 assert.equal(workspace.taskLogs.hasDraft,false);
 logs[6].resolve(result([]));await search;

 workspace.taskLogs.draft.taskstate='失败';
 const sameRoute=new URLSearchParams({taskname:'未提交的筛选'});
 await workspace.applyTaskLogRoute(sameRoute);
 assert.equal(logs.length,7,'Opening a detail on the same query must not reload the list');
 assert.equal(workspace.taskLogs.draft.taskstate,'失败','Details must not discard an unrelated draft');

 const archive=new URLSearchParams({scope:'archive',start:'2026-11-12',end:'2026-11-18'});
 const applyArchive=workspace.applyTaskLogRoute(archive);
 assert.equal(workspace.taskLogs.hasDraft,false,'A changed route restores the corresponding form');
 assert.equal(logs[7].params.scope,'archive');
 assert.deepEqual(logs[7].params.datetimeval,['2026-11-12','2026-11-18']);
 logs[7].resolve(result([]));await applyArchive;

 const snapshotCount=events.length;
 const currentArchive=workspace.applyTaskLogRoute(new URLSearchParams({scope:'archive'}));
 logs.at(-1).resolve(result([]));await currentArchive;
 tick();await flush();
 assert.equal(events.length,snapshotCount,'Archive queries skip live reads even when the date range ends today');

 const historical=workspace.applyTaskLogRoute(new URLSearchParams({scope:'online',start:'2000-01-01',end:'2000-01-05'}));
 logs.at(-1).resolve(result([]));await historical;
 tick();await flush();
 assert.equal(events.length,snapshotCount,'An ended online range has no live reads');

 const today=recentDates().end;
 const matrixRange=['2000-01-05T00:00:00.000001','2000-01-05T00:05:00.000002'];
 const exact=workspace.applyTaskLogRoute(new URLSearchParams({end:today,taskid:'task-123',from:matrixRange[0],to:matrixRange[1]}));
 assert.deepEqual(logs.at(-1).params.datetimeval,matrixRange,'Matrix links keep their precise time range');
 assert.equal(logs.at(-1).params.taskid,'task-123');
 logs.at(-1).resolve(result([]));await exact;
 tick();await flush();
 assert.equal(events.length,snapshotCount,'An ended matrix interval takes precedence over the date picker');

 const future=workspace.applyTaskLogRoute(new URLSearchParams({scope:'all',end:'2099-12-31'}));
 logs.at(-1).resolve(result([]));await future;
 tick();await flush();
 assert.equal(events.length,snapshotCount,'A future date starts making requests only after it becomes current');

 const current=workspace.applyTaskLogRoute(new URLSearchParams({scope:'all'}));
 logs.at(-1).resolve(result([row('current')]));await current;await flush();
 assert.equal(events.length,snapshotCount+1,'Returning to a current range resumes snapshot polling');
 const returning=events.at(-1);
 returning.resolve({logs:{revision:3},tasks:[]});await flush();
 logs.at(-1).resolve(result([row('current')]));await flush();

 async function poll(scope,payload){
  const before=events.length;
  tick();await flush();
  assert.equal(events.length,before+1);
  assert.deepEqual(events.at(-1).params,{scope});
  events.at(-1).resolve(payload);await flush();
 }
 const logCount=logs.length;
 await poll('logs',{logs:{revision:3},tasks:[{id:'unrelated'}]});
 assert.equal(logs.length,logCount,'Legacy task changes do not refresh the execution log');
 await poll('logs',{logs:{revision:4}});
 logs.at(-1).reject(new Error('background read failed'));await flush();
 assert.ok(workspace.taskLogs.refreshError);
 await poll('logs',{logs:{revision:4}});
 assert.equal(logs.length,logCount+2,'A failed background read retries the same marker');
 logs.at(-1).resolve(result([row('current')]));await flush();
 assert.equal(workspace.taskLogs.refreshError,'');

 const snapshot=(task_revision,revision)=>({task_revision,logs:{revision}});
 view.value='tasks';await flush();
 assert.deepEqual(events.at(-1).params,{scope:'tasks'});
 events.at(-1).resolve(snapshot('a',4));await flush();
 assert.deepEqual(taskReads,[{resetPage:false,silent:false}]);
 await poll('tasks',snapshot('a',4));
 assert.equal(taskReads.length,1,'An unchanged marker does not reload paged task data');
 await poll('tasks',snapshot('a',5));
 assert.deepEqual(taskReads[1],{resetPage:false,silent:true},'A short run can change only the log marker');
 tasks.loading=true;
 await poll('tasks',snapshot('b',5));
 assert.equal(taskReads.length,2,'A live update never replaces an in-flight search');
 tasks.loading=false;failTasks=true;
 await poll('tasks',snapshot('b',5));
 assert.equal(taskReads.length,3,'An update blocked by a search remains pending');
 failTasks=false;
 await poll('tasks',snapshot('b',5));
 await poll('tasks',snapshot('b',5));
 assert.equal(taskReads.length,4,'Failed task refresh retries once, then acknowledges the marker');
 const legacy=state=>({tasks:[{id:'task',state}],logs:{revision:5}});
 await poll('tasks',legacy('true'));
 await poll('tasks',legacy('true'));
 await poll('tasks',legacy('pause'));
 assert.equal(taskReads.length,6,'Legacy snapshots refresh only when their content changes');

 tick();await flush();
 const oldTasks=events.at(-1);
 view.value='taskLogs';await flush();
 assert.equal(events.at(-1),oldTasks,'A view switch waits for the pending read');
 oldTasks.resolve(snapshot('late',6));await flush();
 assert.equal(taskReads.length,6);
 assert.deepEqual(events.at(-1).params,{scope:'logs'},'The new scope refreshes without waiting for the next timer');
 const oldLogs=events.at(-1);
 view.value='tasks';await flush();
 oldLogs.reject(new Error('stale scope'));await flush();
 assert.deepEqual(failures,[]);
 assert.deepEqual(events.at(-1).params,{scope:'tasks'});
 const oldSession=events.at(-1);
 token.value='second';await flush();
 oldSession.reject(new Error('stale account'));await flush();
 assert.deepEqual(failures,[]);
 assert.notEqual(events.at(-1),oldSession);
 events.at(-1).reject(new Error('unavailable'));await flush();
 assert.deepEqual(failures,['unavailable']);
 await poll('tasks',legacy('pause'));
 assert.equal(taskReads.length,7,'The new session reloads even if the old marker matches');

 console.log('Scoped event polling, retry, stale reads, execution log buffering and pagination passed.');
}finally{app?.unmount();await Promise.all(files.map(file=>unlink(file).catch(()=>{})));}
