import assert from 'node:assert/strict';
import { mergeMatrixSnapshot, mergeRecentSnapshot, matrixQuery, matrixViewMode, readPreference, writePreference } from '../src/workspacePreferences.js';
import { emptyExecutionLog } from '../src/executionLabels.js';
import { readRoute } from '../src/routeLocation.js';
import { filterValues, investigationHash, readEventFilter, readFilter, validDay } from '../src/investigationRoutes.js';
const store=new Map();globalThis.localStorage={getItem:key=>store.get(key),setItem:(key,value)=>store.set(key,value)};
writePreference('alice',{favorites:['one']});writePreference('bob',{favorites:['two']});
assert.deepEqual(readPreference('alice',{}).favorites,['one']);
store.set('broken','{');assert.deepEqual(readPreference('broken',{}),{});
const old={date:'2026-10-03',records:[{key:'one',count:1},{key:'two',count:2}]};
const incoming={date:old.date,incremental:true,records:[{key:'two',count:3},{key:'three',count:1}],removed:['one']};
assert.deepEqual(mergeMatrixSnapshot(old,incoming).records,[{key:'two',count:3},{key:'three',count:1}]);
const nextDay={date:'2026-10-04',incremental:false,records:[]};assert.equal(mergeMatrixSnapshot(old,nextDay),nextDay);
const fresh = mergeMatrixSnapshot(old, {date:old.date, incremental:true, records:[], active:[{pid:'job'}]});
assert.equal(fresh.records,old.records);
assert.equal(fresh.active[0].pid,'job');
const baseline={limit:25,cursor:'a',tasks:[{pid:'a'},{pid:'b'},{pid:'c'}]};
assert.equal(mergeRecentSnapshot(baseline,{limit:25,incremental:true,cursor:'a',tasks:[]}),baseline);
const replacement={pid:'b',group:'新组'};
const changed=mergeRecentSnapshot(baseline,{limit:25,cursor:'b',incremental:true,
  tasks:[replacement,{pid:'d'}],removed:['c'],order:['d','b','a']});
assert.deepEqual(changed.tasks.map(t=>t.pid),['d','b','a']);
assert.equal(changed.tasks[1],replacement);
assert.equal(changed.tasks[2],baseline.tasks[0]); // retained columns keep their Vue identity
const reset={limit:10,cursor:'c',incremental:false,tasks:[]};
assert.equal(mergeRecentSnapshot(changed,reset),reset);
assert.equal('date' in matrixQuery(true,'2026-10-03','old'),false);
assert.equal(matrixQuery(false,'2026-10-03').date,'2026-10-03');
assert.equal(matrixViewMode(undefined,390),'2d');
assert.equal(matrixViewMode(undefined,1440),'2d');
assert.equal(matrixViewMode('3d',390),'3d');
assert.equal(matrixViewMode('invalid',390),'2d');
assert.equal(emptyExecutionLog('success'),'本次执行没有日志输出。');
assert.equal(emptyExecutionLog('running'),'等待任务输出…');
// UTC 16:00 is already the next business day. A task filter must not open a drawer.
const eventRoute = readRoute(investigationHash({ target:'events', pid:'job_1', at:'2026-12-08T16:00:00Z' }));
assert.equal(eventRoute.view, 'systemLogs');
assert.equal(eventRoute.pid, '');
assert.deepEqual(readEventFilter(eventRoute.params), {
  systemids:'job_1', startDate:'2026-12-09', endDate:'2026-12-09', currentPage:1, pagesize:10, kind:'',
});
assert.equal(validDay('2026-02-29'), false);
const alertRoute = readRoute(investigationHash({ target:'alerts', pid:'job_1', status:'unknown' }));
assert.deepEqual(readFilter(alertRoute.params, 'alerts'), { pid:'job_1', status:'', query:'', page:1 });
assert.equal(readFilter(new URLSearchParams('status=resolved&page=-3'), 'queue').status, '');
assert.equal(readFilter(new URLSearchParams('page=-3'), 'queue').page, 1);
const window_end = '2026-12-29 10:11:12.345678';
const queueRoute = readRoute(investigationHash({ target:'queue', status:'expired', window_end }));
queueRoute.params.set('page', '2');
assert.deepEqual(filterValues(readFilter(queueRoute.params, 'queue')), {taskid:'', query:'', status:'expired', page:2, window_end});
assert.equal(readFilter(new URLSearchParams({status:'pending', window_end}), 'queue').window_end, '');
assert.equal(readFilter(new URLSearchParams({status:'rejected', window_end:'2026-02-29 00:00:00'}), 'queue').window_end, '');
assert.equal(readFilter(new URLSearchParams('status=merged'), 'queue').window_end, '');
console.log('Workspace preferences, delta reconciliation and midnight follow checks passed');
