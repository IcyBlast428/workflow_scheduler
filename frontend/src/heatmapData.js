import { timestamp } from './timebase.js';

const abnormalStatuses = new Set(['failed', 'timed_out', 'interrupted', 'skipped', 'missed', 'unknown']);

export function abnormalCount(record) {
  const count = record.count ?? 1;
  // 聚合片的 failed 已含超时。扣掉成功和取消，既不重复计数，也保留未知状态。
  if (record.success != null) return Math.max(0, count - record.success - (record.cancelled || 0));
  return abnormalStatuses.has(record.status) ? count : 0;
}

// 跨小时的聚合片按最后一条记录的业务时间定位，不能从总数推断片内的分时分布。
function representativeTime(record, data) {
  return record.time || record.start_time || data.server_time;
}

function hourOf(record, data) {
  const value = representativeTime(record, data).slice(11, 13);
  return /^([01]\d|2[0-3])$/.test(value) ? Number(value) : -1;
}

export function timelineView(data, { category, timeWindow = 'day', onlyAbnormal, search = '' } = {}) {
  if (!data) return null;
  const query = search.trim().toLowerCase();
  const tasks = data.tasks.filter(task => (!category || task.group === category)
    && (!query || task.pid.toLowerCase().includes(query) || (task.name || '').toLowerCase().includes(query)));
  const pids = new Set(tasks.map(task => task.pid));
  const today = data.server_time.slice(0, 10);
  const end = data.date && data.date !== today
    ? timestamp(data.date + 'T00:00:00') + 86400000
    : timestamp(data.server_time);
  const cutoff = timeWindow === 'day' ? null : end - Number(timeWindow) * 60000;
  const matches = record => pids.has(record.pid)
    && (cutoff == null || timestamp(representativeTime(record, data)) >= cutoff);

  const affected = new Set();
  const hours = Array(24).fill(0);
  const records = [];
  let completed = 0, abnormal = 0;
  for (const record of data.records) {
    if (!matches(record)) continue;
    completed += record.count ?? 1;
    const count = abnormalCount(record);
    if (count) {
      abnormal += count;
      affected.add(record.pid);
      const hour = hourOf(record, data);
      if (hour >= 0) hours[hour] += count;
    }
    if (!onlyAbnormal || count) records.push(record);
  }
  const active = data.active.filter(matches);
  const running = active.filter(record => record.status === 'running').length;
  return {
    ...data,
    tasks: onlyAbnormal ? tasks.filter(task => affected.has(task.pid)) : tasks,
    records,
    active: onlyAbnormal ? [] : active,
    pending: onlyAbnormal ? [] : (data.pending || []).filter(matches),
    summary: { completed, running, abnormal, affected: affected.size, hours },
  };
}

function priority(record) {
  if (record.status === 'failed' || record.status === 'timed_out') return 4;
  if (abnormalCount(record)) return 3;
  if (record.status === 'running' || record.status === 'queued') return 2;
  return record.status === 'cancelled' ? 1 : 0;
}
const tones = ['success', 'cancelled', 'running', 'failed', 'failed'];

function isLater(record, previous, data) {
  // 单条记录的 query_end 保留微秒，聚合片的 query_end 则是查询边界。
  const preciseTime = row => (row.run_id && row.query_end) || representativeTime(row, data);
  const time = preciseTime(record), prior = preciseTime(previous);
  return time === prior ? record.run_id > previous.run_id : time > prior;
}

export function heatmapRows(data, limit = 50, offset = 0) {
  const rows = data.tasks.slice(offset, offset + limit).map(task => ({ task, cells: Array(24).fill(null) }));
  const byPid = new Map(rows.map(row => [row.task.pid, row.cells]));
  for (const series of [data.records, data.active]) {
    for (const record of series) {
      const cells = byPid.get(record.pid);
      if (!cells) continue;
      const hour = hourOf(record, data);
      if (hour < 0) continue;
      const cell = cells[hour] ??= { count: 0, abnormal: 0, status: 'success', record: null };
      cell.count += record.count ?? 1;
      cell.abnormal += abnormalCount(record);
      const rank = priority(record);
      const previous = cell.record ? priority(cell.record) : -1;
      if (rank > previous || (rank === previous && isLater(record, cell.record, data))) {
        cell.status = tones[rank];
        cell.record = record;
      }
    }
  }
  return rows;
}
