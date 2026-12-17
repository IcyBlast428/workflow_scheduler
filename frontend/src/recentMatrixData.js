// The layout uses a 36px task column, a 6px gutter and a sticky 36px rank column.
export const stride = 42;
const groupGap = 24;

export function resultTone(record) {
  if (!record) return 'empty';
  if (record.status === 'failed' || record.status === 'timed_out') return 'failed';
  return record.status === 'success' ? 'success' : 'other';
}

export function recentView(tasks, { category, search, failuresOnly, hideSuccess, order = 'group' }) {
  const query = search.trim().toLowerCase();
  const categories = new Map();
  const columns = [], failures = [];
  const metrics = new Map();
  const counts = { success: 0, failed: 0, other: 0 };
  for (const task of tasks) {
    if (category && task.group !== category) continue;
    if (query && !task.name.toLowerCase().includes(query) && !task.pid.toLowerCase().includes(query)) continue;
    const index = task.records.findIndex(record => resultTone(record) === 'failed');
    if (failuresOnly && index < 0) continue;
    if (hideSuccess && task.records.length && task.records.every(record => record.status === 'success')) continue;
    const previous = counts.failed, successes = counts.success;
    for (const record of task.records) counts[resultTone(record)]++;
    if (index >= 0) failures.push({ task, index, count: counts.failed - previous });
    let streak = 0;
    while (resultTone(task.records[streak]) === 'failed') streak++;
    metrics.set(task.pid, {
      failures: counts.failed - previous, streak,
      rate: task.records.length ? (counts.success - successes) / task.records.length : null,
    });
    const group = order === 'group' ? task.group : '全部任务';
    if (!categories.has(group)) categories.set(group, []);
    categories.get(group).push(task);
  }

  let offset = 36 + groupGap;
  const groups = [];
  for (const [name, items] of categories) {
    if (order !== 'group') items.sort((a, b) => {
      const left = metrics.get(a.pid), right = metrics.get(b.pid);
      return order === 'rate' ? (left.rate ?? 2) - (right.rate ?? 2) : right[order] - left[order];
    });
    const width = Math.max(94, items.length * stride - 6);
    groups.push({ name, tasks: items, total: items.length, offset, width });
    items.forEach((task, i) => columns.push({ task, left: offset + i * stride }));
    offset += width + groupGap;
  }
  failures.sort((a, b) => b.count - a.count ||
    b.task.records[b.index].time.localeCompare(a.task.records[a.index].time));
  return { groups, columns, failures, counts, metrics };
}

export function visibleGroups(groups, left, width) {
  return groups.map(group => {
    const first = Math.max(0, Math.min(group.total, Math.floor((left - group.offset) / stride) - 3));
    const end = Math.ceil((left + width - group.offset) / stride) + 3;
    return { ...group, first, tasks: group.tasks.slice(first, Math.max(first, end)) };
  });
}
