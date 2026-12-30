import { routeHash } from './routeLocation.js';
import { businessDate, recentDates, timestamp } from './timebase.js';

const statuses = {
  queue: ['pending', 'dispatching', 'accepted', 'expired', 'rejected', 'unknown', 'reviewed', 'merged', 'cancelled'],
  alerts: ['pending', 'sending', 'unknown', 'failed', 'resolved', 'resolved_sent', 'resolved_not_sent', 'resolved_manual'],
};
export const eventKinds = { missed: '错过调度', concurrency: '并发跳过', error: '执行错误', other: '其他事件' };
export const recentQueueStatuses = ['expired', 'rejected', 'merged'];

// Keep the exact server timestamp (including microseconds) across reloads.
export function queueWindow(status, value) {
  if (!recentQueueStatuses.includes(status) || !/^\d{4}-\d\d-\d\d ([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d{6})?$/.test(value)) return '';
  return validDay(value.slice(0, 10)) ? value : '';
}

// 'pid' opens a task drawer. Keep contextual filters in 'taskid' so following
// a link never opens a drawer on top of the selected results.
const text = value => (value || '').trim().slice(0, 200);
function pageNumber(params) {
  const value = Number(params.get('page'));
  return Number.isInteger(value) && value >= 1 && value <= 100000 ? value : 1;
}
export function readFilter(params, target) {
  const status = params.get('status');
  return {
    pid: text(params.get('taskid')), query: text(params.get('query')),
    status: statuses[target].includes(status) ? status : '', page: pageNumber(params),
    ...(target === 'queue' ? { window_end: queueWindow(status, params.get('window_end')) } : {}),
  };
}
export function filterValues({ pid, query, status, page, window_end }) {
  return { taskid: pid, query, status, page: page > 1 ? page : '',
    ...(window_end !== undefined ? { window_end } : {}) };
}

export function validDay(value) {
  if (!/^\d{4}-\d\d-\d\d$/.test(value)) return false;
  const date = new Date(value + 'T00:00:00+08:00');
  return Number.isFinite(date.valueOf()) && businessDate(date) === value;
}
export function readEventFilter(params) {
  const start = params.get('start'), end = params.get('end'), size = Number(params.get('size'));
  const kind = params.get('kind');
  return {
    systemids: text(params.get('taskid')), kind: Object.hasOwn(eventKinds, kind) ? kind : '',
    startDate: validDay(start) ? start : '', endDate: validDay(end) ? end : '',
    currentPage: pageNumber(params), pagesize: [10, 20, 50, 100].includes(size) ? size : 10,
  };
}
export function eventValues({ systemids, kind, startDate, endDate, currentPage, pagesize, period }) {
  // A shortcut is relative to the business date, also after a reload tomorrow.
  return { taskid: systemids, kind, period, start: period == null ? startDate : '', end: period == null ? endDate : '',
    page: currentPage > 1 ? currentPage : '', size: pagesize !== 10 ? pagesize : '' };
}

export function investigationHash({ target, pid, at, status, window_end }) {
  // Overview counts link to a status. Row links start a fresh task filter,
  // independent of the status of the originating panel.
  const selected = !pid && statuses[target]?.includes(status) ? status : '';
  if (target === 'queue') return routeHash('matrix', {
    tab: 'queue', taskid: pid, status: selected, window_end: queueWindow(selected, window_end),
  });
  if (target === 'alerts') return routeHash('admin', { section: 'runtime', panel: 'alerts', taskid: pid, status: selected });
  if (!pid) return '';
  const instant = timestamp(at);
  const day = Number.isFinite(instant) ? businessDate(new Date(instant)) : '';
  const range = day ? { start: day, end: day } : recentDates();
  if (target === 'events') return routeHash('systemLogs', { taskid: pid, ...range });
  if (target === 'history') return routeHash('taskLogs', { taskid: pid, scope: 'all', ...range });
  return '';
}
