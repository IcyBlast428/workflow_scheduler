const views = new Set(['queue','dashboard','tasks','taskLogs','systemLogs','matrix','packages','repository','admin','connections','gitlab','assistant']);
const explicitMatrixTabs = new Set(['recent', 'timeline', 'queue']);

export function readRoute(hash) {
  const [raw, query = ''] = hash.replace(/^#/, '').split('?');
  const params = new URLSearchParams(query);
  const pid = params.get('pid') || '', run = params.get('run') || '';
  const view = raw === 'matrix' && !explicitMatrixTabs.has(params.get('tab')) ? 'taskLogs' : raw;
  return { view: views.has(view) ? view : 'dashboard', params,
    pid: pid.length <= 200 && !/[\x00-\x1f/\\]/.test(pid) ? pid : '',
    run: /^[a-f0-9]{32}$/.test(run) ? run : '' };
}
export function routeHash(view, values = {}) {
  const params = new URLSearchParams();
  for (const [key,value] of Object.entries(values)) if (value !== '' && value != null) params.set(key,String(value));
  if (view === 'taskLogs') { params.set('tab','logs'); return `#matrix?${params}`; }
  return `#${views.has(view) ? view : 'dashboard'}${params.size ? '?'+params : ''}`;
}
