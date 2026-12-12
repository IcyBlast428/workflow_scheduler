import assert from 'node:assert/strict';
import { businessDate, businessDateTime, recentDates, timestamp } from '../src/timebase.js';
import { readRoute, routeHash } from '../src/routeLocation.js';
import { abnormalCount, heatmapRows, timelineView } from '../src/heatmapData.js';
for (const timezone of ['UTC','America/New_York','Asia/Shanghai']) {
  process.env.TZ=timezone;
  assert.equal(businessDate(new Date('2026-10-04T18:00:00Z')),'2026-10-05');
  assert.equal(businessDateTime(new Date('2026-10-04T18:03:00Z')),'2026-10-05T02:03');
  assert.deepEqual(recentDates(7,new Date('2026-10-04T18:00:00Z')),{start:'2026-09-29',end:'2026-10-05'});
  assert.equal(timestamp('2026-10-05 02:03:00'),Date.parse('2026-10-04T18:03:00Z'));
}
const hash=routeHash('taskLogs',{pid:'group__one',taskname:'日报 & 汇总',start:'2026-10-04'});
assert.equal(readRoute(hash).params.get('taskname'),'日报 & 汇总');
assert.equal(readRoute(hash).pid,'group__one');
assert.equal(readRoute(routeHash('matrix')).view,'taskLogs');
assert.equal(readRoute('#matrix?tab=logs').view,'taskLogs');
assert.equal(readRoute('#matrix?tab=unknown').view,'taskLogs');
assert.equal(readRoute('#matrix?taskid=batch&scope=archive').params.get('scope'),'archive');
for (const tab of ['recent','timeline','queue']) {
  const route=readRoute(routeHash('matrix',{tab}));
  assert.equal(route.view,'matrix');
  assert.equal(route.params.get('tab'),tab);
}
assert.equal(readRoute('#unknown?pid=../../etc').pid,'');
assert.equal(readRoute('#tasks?run=invalid').run,'');
const data={server_time:'2026-10-04 10:20:00',tasks:[{pid:'one',name:'one'}],active:[],records:[
  {pid:'one',time:'2026-10-04 10:00:00',status:'failed',count:2},
  {pid:'one',time:'2026-10-04 10:30:00',status:'success',count:3}]};
const cell=heatmapRows(data)[0].cells[10];assert.equal(cell.count,5);assert.equal(cell.status,'failed');assert.equal(cell.record.status,'failed');
assert.equal(cell.abnormal,2);
assert.equal(heatmapRows({...data,records:[]})[0].cells[10],null);

const mark = (pid, time, status) => ({ pid, time: '2026-10-04 ' + time, status, count: 1 });
const daily = {
  date: '2026-10-04', server_time: '2026-10-04 11:00:00',
  tasks: [{ pid: 'a1', name: 'Report A', group: '日报' }, { pid: 'a2', name: '报告', group: '日报' },
    { pid: 'b1', name: 'Report B', group: '月报' }],
  records: [
    mark('a1', '09:59:59', 'failed'), mark('a1', '10:00:00', 'timed_out'),
    mark('a1', '10:04:00', 'interrupted'), mark('a1', '10:30:00', 'missed'),
    mark('a2', '10:45:00', 'cancelled'), mark('a2', '10:46:00', 'success'),
    mark('b1', '10:50:00', 'unknown'), mark('b1', '10:55:00', 'skipped'),
  ],
  active: [mark('a1', '11:00:00', 'queued'), mark('a2', '11:00:00', 'running')],
  pending: [mark('a1', '12:00:00', 'pending')],
};
const scope = { category: '日报', timeWindow: '60' };
const scoped = timelineView(daily, scope);
const hours = Array(24).fill(0);
hours[10] = 3;
assert.deepEqual(scoped.summary, { completed: 5, running: 1, abnormal: 3, affected: 1, hours });
assert.equal(scoped.pending.length, 1);
assert.equal(heatmapRows(scoped)[0].cells[10].record.status, 'timed_out', 'A later interruption or miss must not hide a timeout');
const filtered = timelineView(daily, { ...scope, onlyAbnormal: true });
assert.deepEqual(filtered.summary, scoped.summary);
assert.deepEqual(filtered.tasks.map(t => t.pid), ['a1']);
assert.deepEqual(filtered.records.map(r => r.status), ['timed_out', 'interrupted', 'missed']);
assert.deepEqual([filtered.active, filtered.pending], [[], []]);
assert.equal(timelineView(daily, { search: ' repORT ', timeWindow: '360' }).summary.abnormal, 6);
assert.equal(timelineView(daily, { search: 'A2' }).summary.completed, 2);
assert.equal(timelineView(daily, { category: '月报', search: 'a2' }).tasks.length, 0);
assert.equal(timelineView(daily).summary.affected, 2);
assert.equal(daily.records.length, 8);

// A whole mixed bucket belongs to the hour of the last completion. The next bucket
// starts just after the inclusive microsecond range used to open the original logs.
const mixed = Object.freeze({
  ...mark('a1', '22:59:59', 'failed'), run_id: '', start_time: '2026-10-04 21:30:00',
  end_time: '2026-10-04 23:00:00', query_end: '2026-10-04 22:59:59.999999',
  count: 12, success: 4, failed: 3, timed_out: 2, cancelled: 1, interrupted: 1, skipped: 1, missed: 1,
});
const next = Object.freeze({
  ...mark('a1', '23:00:00', 'cancelled'), run_id: '', query_start: '2026-10-04 23:00:00',
  count: 3, success: 1, cancelled: 1, failed: 0,
});
assert.equal(abnormalCount(mixed), 7, 'Includes the residual unknown once and does not double count timeouts');
assert.equal(abnormalCount(next), 1, 'A cancelled representative can also contain an unknown result');
const yesterday = { ...daily, server_time: '2026-10-05 12:30:00', records: [mixed, next], active: [], pending: [], aggregated: true };
const all = timelineView(yesterday, { onlyAbnormal: true });
assert.deepEqual(all.summary.hours.slice(21), [0, 7, 1]);
assert.equal(all.summary.completed, 15);
assert.equal(all.summary.affected, 1);
assert.equal(heatmapRows(all)[0].cells[22].count, 12);
assert.equal(heatmapRows(all)[0].cells[22].abnormal, 7);
assert.equal(heatmapRows(all)[0].cells[23].status, 'failed');
assert.deepEqual(timelineView(yesterday, { timeWindow: '60' }).records, [next]);

const tied = { ...mark('a2', '10:05:00', 'failed'), run_id: 'a', query_end: '2026-10-04 10:05:00.000002' };
const earlier = { ...tied, run_id: 'b', query_end: '2026-10-04 10:05:00.000001', status: 'timed_out' };
const page = heatmapRows({ ...daily, records: [earlier, tied, ...daily.records] }, 1, 1);
assert.equal(page.length, 1);
assert.equal(page[0].task.pid, 'a2');
assert.equal(page[0].cells[10].record, tied);
assert.equal(page[0].cells[10].abnormal, 2);
assert.equal(page[0].cells[11].status, 'running');
assert.deepEqual(heatmapRows(daily, 1, 3), []);
console.log('Timezone-independent dates, deep links, timeline filters, bucket boundaries and heatmap paging passed.');
