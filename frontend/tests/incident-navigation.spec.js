import { expect, test } from '@playwright/test';

const pid = 'ledger_100';
const manualId = 'manual_' + pid + '_' + 'a'.repeat(32);
const day = '2026-12-08';
const stamp = day + ' 23:59:59.999999';
const kinds = ['missed', 'error', 'concurrency', 'other'];
const tasks = Array.from({ length: 100 }, (_, i) => ({
  id: i === 0 ? 'regional_' + 'daily_report_'.repeat(14) : 'ledger_' + (i + 1),
  name: i === 0 ? '跨区域分公司合并报表与历史流水核验'.repeat(8) : '日终对账 ' + (i + 1),
}));
const rows = tasks.map((task, index) => ({
  ...task, id: index === 99 ? manualId : task.id, logid: 'event-' + index,
  datetime: stamp, systeminfo: index === 99 ? '错过派发窗口 <em>原文</em>' : '调度返回消息'.repeat(16),
  kind: index === 99 ? 'missed' : kinds[index % 4],
}));
const locationParams = page => Object.fromEntries(new URLSearchParams(new URL(page.url()).hash.split('?')[1]));

async function workspace(page, role = 'admin') {
  const calls = { events: [], queues: [], notices: [], history: [], writes: [], faults: [] };
  page.on('pageerror', error => calls.faults.push(error.message));
  await page.route('**/api/**', async route => {
    const { pathname, searchParams } = new URL(route.request().url());
    const params = Object.fromEntries(searchParams);
    const reply = data => route.fulfill({ json: { code: 20000, data } });
    if (pathname === '/api/user/info') return reply({ name: role, roles: [role], csrf_token: 'ui-test-token' });
    if (pathname === '/api/user/ready') return reply({ ready: true });
    if (pathname === '/api/user/health') return reply({ status: 'ok' });
    if (pathname === '/api/taskinfo/systemids') return reply(tasks);
    if (pathname === '/api/taskinfo/taskLogs') {
      calls.history.push(params);
      return reply({ data: [], total: 0 });
    }
    if (pathname === '/api/taskinfo/systemLogs') {
      calls.events.push({ ...params, dates: searchParams.getAll('datetimeval[]') });
      const hold = calls.hold;
      calls.hold = null;
      if (hold) await hold;
      const size = Number(params.pagesize), offset = (Number(params.currentPage) - 1) * size;
      const matching = rows.filter(row => (!params.kind || row.kind === params.kind) &&
        (!params.systemids || row.id === params.systemids ||
          (params.include_manual === '1' && row.id === manualId && params.systemids === pid)));
      return reply({ total: matching.length, data: matching.slice(offset, offset + size), has_more: offset + size < matching.length });
    }
    if (pathname === '/api/admin/operational/dispatch') {
      calls.queues.push(params);
      return reply({ max_active: 4, active: 0, counts: { unknown: 25 }, total: params.pid ? 1 : 26,
        page: Number(params.page), page_size: 25,
        items: [{ id: 'req', pid, task_name: '日终对账 100', status: 'unknown', kind: 'manual', created_at: stamp }] });
    }
    if (pathname === '/api/admin/operational/notifications' && route.request().method() === 'GET') {
      calls.notices.push(params);
      return reply({ total: 1, page: 1, page_size: 10, items: [
        { id: 'notice', status: 'unknown', pid, created_at: stamp, channel: 'email', message: '等待网关核对' },
      ] });
    }
    if (route.request().method() === 'POST' && pathname.startsWith('/api/admin/operational/')) calls.writes.push(pathname);
    return reply({});
  });
  return calls;
}

test('queue, scheduler events, notification and run links keep task identity and the source page', async ({page}) => {
  const calls = await workspace(page);
  await page.goto('/#matrix?tab=queue&query=ledger&status=unknown&page=2');
  const queue = page.locator('.execution-queue');
  await queue.locator('.queue-investigate').click();
  await queue.locator('.queue-related').getByText('平台事件').click();
  const panel = page.locator('.events-workspace');
  const event = panel.locator('.event-row');
  await expect(event).toHaveCount(1);
  await expect(event).toContainText('日终对账 100');
  await expect(event).toContainText('错过调度');
  expect(calls.events).toHaveLength(1);
  expect(calls.events[0]).toMatchObject({ systemids: pid, include_manual: '1', dates: [day + ' 00:00:00', stamp] });
  await event.getByRole('button', { name: '详情', exact: true }).click();
  await expect(page.getByRole('dialog')).toContainText('错过派发窗口 <em>原文</em>');
  await page.keyboard.press('Escape');
  await event.getByRole('button', { name: '关联排查' }).click();
  await event.getByText('通知告警').click();
  const notice = page.locator('.notification-review');
  await expect(notice.locator('.linked-task')).toContainText(pid);
  await notice.locator('.review-row').click();
  expect(calls.notices).toEqual([{ pid, page: '1' }]);
  await notice.getByRole('button', { name: '执行队列', exact: true }).click();
  await expect(queue.locator('.exact-filter')).toContainText(pid);
  expect(calls.queues.at(-1).pid).toBe(pid);
  await page.goBack();
  await expect(notice.locator('.linked-task')).toContainText(pid);
  await page.goBack();
  await expect(event).toHaveCount(1);
  await page.goBack();
  await expect(queue.locator('.queue-table')).toBeVisible();
  expect(calls.queues.at(-1)).toMatchObject({ status: 'unknown', page: '2', query: 'ledger' });
  await queue.locator('.queue-investigate').click();
  await queue.locator('.queue-related').getByText('执行记录').click();
  await expect.poll(() => calls.history.length).toBe(1);
  expect(calls.history[0]).toMatchObject({ taskid: pid, scope: 'all' });
  expect(locationParams(page)).toMatchObject({ start: day, end: day, tab: 'logs' });
  expect(calls.writes).toEqual([]);
  expect(calls.faults).toEqual([]);
});

test('100 platform events fit long names across widths and keep drafts independent of applied filters', async ({page}) => {
  const calls = await workspace(page);
  await page.goto('/#systemLogs');
  const panel = page.locator('.events-workspace'), events = panel.locator('.event-row');
  const input = panel.locator('#system-log-id');
  const search = panel.getByRole('button', {name:'搜索', exact:true});
  await expect(events).toHaveCount(10);
  await events.first().getByText('关联排查').click();
  for (const width of [1366, 820, 390, 320]) {
    await page.setViewportSize({width, height:900});
    await expect(events.first().getByText('通知告警')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect(await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
    await page.screenshot({path:'test-results/events-' + width + '.png'});
  }
  await input.fill(pid);
  await panel.getByRole('button', { name: '下一页' }).click();
  await expect(events.first()).toContainText('日终对账 11');
  expect(calls.events.at(-1).systemids).toBeUndefined();
  await expect(input).toHaveValue(pid);
  await panel.locator('#system-log-start').fill('2026-12-09');
  await search.click();
  await expect(panel.getByRole('alert')).toContainText('同时填写');
  await panel.locator('#system-log-end').fill(day);
  await search.click();
  await expect(panel.getByRole('alert')).toContainText('不能晚于');
  expect(calls.events).toHaveLength(2);
  await panel.locator('#system-log-start').fill(day);
  await panel.getByLabel('事件类型').selectOption('missed');
  await search.click();
  await expect(events).toHaveCount(1);
  expect(calls.events.at(-1)).toMatchObject({ currentPage:'1', systemids:pid, kind:'missed', dates:[day+' 00:00:00', stamp] });
  expect(locationParams(page)).toMatchObject({taskid:pid, start:day, end:day, kind:'missed'});
  await page.reload();
  await expect(events).toHaveCount(1);
  await expect(input).toHaveValue(pid);
  await panel.getByRole('button', {name:'清空',exact:true}).click();
  await expect(events).toHaveCount(10);
  await panel.locator('.pagination select').selectOption('100');
  await expect(events).toHaveCount(100);
  await expect(events.last()).toContainText('日终对账 100');
  await events.last().getByText('关联排查').click();
  await events.last().getByText('执行队列').click();
  await expect(page.locator('.exact-filter')).toContainText(pid);
  expect(calls.faults).toEqual([]);
});

test('event presets follow the business day and exact investigation links leave them intact', async ({page}) => {
  const calls = await workspace(page);
  await page.clock.setFixedTime(new Date('2026-12-30T23:58:00+08:00'));
  await page.goto('/#systemLogs');
  const panel = page.locator('.events-workspace');
  const size = panel.getByLabel('每页条数');
  await size.selectOption('20');
  await panel.getByRole('button', { name: '近 7 天', exact: true }).click();
  await expect.poll(() => calls.events.at(-1)?.dates[0]).toBe('2026-12-24 00:00:00');
  await page.clock.setFixedTime(new Date('2026-12-31T00:02:00+08:00'));
  await page.reload();
  await expect(size).toHaveValue('20');
  await expect(panel.locator('#system-log-start')).toHaveValue('2026-12-25');
  await expect(panel.locator('#system-log-end')).toHaveValue('2026-12-31');
  await page.goto('/#systemLogs?taskid=' + pid + '&start=' + day + '&end=' + day + '&size=50');
  await expect(size).toHaveValue('50');
  await expect(panel.locator('#system-log-start')).toHaveValue(day);
  await page.goto('/#systemLogs');
  await expect(size).toHaveValue('20');
  await expect(panel.locator('#system-log-start')).toHaveValue('2026-12-25');
  await expect(panel.locator('#system-log-id')).toHaveValue('');
  await panel.getByRole('button', { name: '全部日期' }).click();
  await page.reload();
  await expect(panel.locator('#system-log-start')).toHaveValue('');
  expect(calls.faults).toEqual([]);
});

test('a late platform event response never replaces a newer search', async ({page}) => {
  const calls = await workspace(page);
  await page.goto('/#systemLogs');
  const panel = page.locator('.events-workspace');
  await expect(panel.locator('.event-row')).toHaveCount(10);
  let release;
  calls.hold = new Promise(resolve => { release = resolve; });
  await panel.locator('#system-log-id').fill('ledger_5');
  await panel.getByText('搜索', {exact:true}).click();
  await expect.poll(() => calls.events.length).toBe(2);
  await expect(panel.locator('.event-row')).toHaveCount(0);
  await panel.locator('#system-log-id').fill(pid);
  await panel.getByText('搜索', {exact:true}).click();
  await expect(panel.locator('.event-row')).toContainText('日终对账 100');
  const complete = page.waitForResponse('**/systemLogs?*systemids=ledger_5*');
  release();
  await complete;
  await expect(panel.locator('.event-row')).toContainText('日终对账 100');
});

test('overview attention links select a specific queue or notification status', async ({page}) => {
  const calls = await workspace(page);
  await page.route('**/api/taskinfo/attention', route => route.fulfill({ json: { code: 20000, data: {
    scheduler: { healthy: true }, issues: [
      { key:'alerts-unknown', title:'通知需要核对' },
      { key:'queue-expired', title:'计划未能启动', window_end:'2026-12-29 10:01:13.103947' },
    ],
  } } }));
  await page.goto('/#dashboard');
  const trigger = page.getByRole('button', { name: '待处理 2 项' });
  await trigger.click();
  await page.getByRole('button', { name: '查看通知', exact: true }).click();
  await expect(page.locator('.notification-review select[aria-label="通知状态"]')).toHaveValue('unknown');
  await expect.poll(() => calls.notices.at(-1)?.status).toBe('unknown');
  await page.goBack();
  await trigger.click();
  await page.getByRole('button', { name:'查看未接收' }).click();
  await expect(page.getByLabel('请求状态', { exact:true })).toHaveValue('rejected');
  await expect.poll(() => calls.queues.at(-1)?.status).toBe('rejected');
  expect(calls.queues.at(-1).window_end).toBe('2026-12-29 10:01:13.103947');
  await expect(page.locator('.queue-context')).toContainText('2026-12-28 10:01:13 至 2026-12-29 10:01:13');
  expect(calls.writes).toEqual([]);
  expect(calls.faults).toEqual([]);
});

test('an acknowledgement stays with the observed requests and cannot close an active incident', async ({page}) => {
  await workspace(page);
  const writes = [];
  const issue = { key:'queue-unknown', active:true, title:'执行请求需要核对', resolution_key:'event-first' };
  await page.route('**/api/taskinfo/attention', route => route.fulfill({ json: { code:20000,
    data:{ scheduler:{healthy:true}, issues:[issue] } } }));
  await page.route('**/api/admin/operational/issue', route => {
    const body = route.request().postDataJSON();
    writes.push(body);
    issue.resolution = {note:body.note, actor:'admin'};
    return route.fulfill({ json:{code:20000, data:issue.resolution} });
  });
  await page.goto('/#dashboard');
  const trigger = page.getByRole('button', {name:'待处理 1 项', exact:true});
  await trigger.click();
  const drawer = page.getByRole('dialog', {name:'需要处理'});
  await drawer.getByText('记录处理结果').click();
  await drawer.getByLabel('异常处理说明').fill('仅核对第一批');
  await drawer.getByText('保存处理结果').click();
  await expect(drawer).toContainText('已记录，仍待核对');
  expect(writes).toEqual([{key:'event-first', note:'仅核对第一批'}]);
  issue.resolution_key = 'event-second';
  issue.resolution = {};
  const refresh = drawer.getByRole('button', {name:'刷新', exact:true});
  await refresh.click();
  await expect(drawer).not.toContainText('仅核对第一批');
  await drawer.getByText('记录处理结果').click();
  await drawer.getByLabel('异常处理说明').fill('未提交的第二批说明');
  issue.resolution_key = 'event-third';
  await refresh.click();
  await expect(drawer.getByLabel('异常处理说明')).toBeHidden();
  await drawer.getByRole('button', {name:'关闭', exact:true}).click();
  await expect(trigger).toBeVisible();
  expect(writes).toHaveLength(1);
});

test('viewer links cannot load administrator events, alerts or dispatch', async ({page}) => {
  const calls = await workspace(page, 'viewer');
  for (const route of ['systemLogs?taskid=ledger_100', 'admin?section=runtime&panel=alerts&status=failed', 'matrix?tab=queue&taskid=ledger_100']) {
    await page.goto('/#' + route);
    await expect(page.locator('.app-shell')).toBeVisible();
    await expect(page.locator('.events-workspace, .notification-review, .execution-queue')).toHaveCount(0);
  }
  expect([...calls.queues, ...calls.events, ...calls.notices]).toEqual([]);
});
