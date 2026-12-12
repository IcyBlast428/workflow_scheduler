export function readPreference(key, fallback) {
  try { const value = JSON.parse(localStorage.getItem(key) || 'null'); return value ?? fallback; }
  catch { return fallback; }
}
export function writePreference(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* Storage is optional. */ }
}
export function mergeMatrixSnapshot(previous, incoming) {
  if (!incoming.incremental || !previous || incoming.date !== previous.date) return incoming;
  if (!incoming.records.length && !incoming.removed?.length) return { ...incoming, records: previous.records };
  const records = new Map(previous.records.map(row => [row.key, row]));
  for (const key of incoming.removed || []) records.delete(key);
  for (const row of incoming.records) records.set(row.key, row);
  return { ...incoming, records: [...records.values()] };
}
export function matrixQuery(live, date, cursor = '') { return { ...(live ? {} : { date }), cursor }; }

export function mergeRecentSnapshot(previous, incoming) {
  if (!incoming.incremental || previous?.limit !== incoming.limit) return incoming;
  if (previous.cursor === incoming.cursor) return previous;
  const tasks = new Map(previous.tasks.map(task => [task.pid, task]));
  for (const pid of incoming.removed || []) tasks.delete(pid);
  for (const task of incoming.tasks) tasks.set(task.pid, task);
  return {...incoming, tasks: incoming.order ? incoming.order.map(pid => tasks.get(pid)) : [...tasks.values()]};
}
export function matrixViewMode(saved) {
  return saved === '3d' ? '3d' : '2d';
}
