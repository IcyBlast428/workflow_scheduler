import { expect, test } from '@playwright/test';
import { displayDateTime } from '../src/timebase.js';

const cpuRun = 'a'.repeat(32);
const memoryRun = 'b'.repeat(32);
const success = data => ({ code: 20000, data });

async function login(page) {
  await page.goto('/#dashboard');
  await page.getByLabel('用户名', { exact: true }).fill('admin');
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
}

async function expectChartSpace(resources, minimumHeight) {
  const { width: cardWidth } = await resources.boundingBox();
  for (const name of ['CPU 曲线', '内存曲线']) {
    const chart = resources.getByRole('slider', { name, exact: true });
    await expect(chart).toBeVisible();
    const { width, height } = await chart.boundingBox();
    expect(height).toBeGreaterThanOrEqual(minimumHeight);
    expect(width).toBeGreaterThanOrEqual(cardWidth - 100);
  }
}

test('cluster charts align to their nodes and look up only the selected node', async ({page}) => {
  await page.setViewportSize({width: 1440, height: 900});
  const now = Date.now();
  const time = seconds => displayDateTime(new Date(now + seconds * 1000).toISOString());
  const nodes = ['a', 'b', 'c'].map((id, index) => ({
    name: 'worker-' + id, online: id !== 'c',
    runs: id === 'a' ? [{run_id: cpuRun, task_name: '节点 A 正在执行'}] : [],
    timeline: {samples: [
      {time: time(-600 + 10 * index), cpu: 10, memory: 56 - index},
      {time: time(-200 + 10 * index), cpu: 71 + index, memory: 55 - index, gap_before: true},
    ]},
  }));
  await page.route('**/api/taskinfo/dashboard?*', route => route.fulfill({json: success({
    summary: {total: 1}, cluster: {nodes, leader: 'worker-a', window_end: time(0)},
  })}));
  const lookups = [];
  await page.route('**/api/taskinfo/resource-peak?**', route => {
    lookups.push(Object.fromEntries(new URL(route.request().url()).searchParams));
    return route.fulfill({json: success({items: [{run_id: memoryRun, task_name: 'B 的峰值任务',
      start_time: time(-290), end_time: time(-150)}]})});
  });
  await login(page);
  const region = id => page.getByRole('region', {name: '节点 ' + id + ' 资源趋势', exact: true});
  const a = region('A'), b = region('B'), c = region('C');
  const slider = card => card.getByRole('slider', {name: '资源趋势曲线', exact: true});
  async function expectTasksBelowTrends() {
    for (const trend of [a, b, c]) {
      const node = page.getByRole('article').filter({has: trend});
      const [chart, tasks] = await Promise.all([trend.boundingBox(), node.locator('.node-workload').boundingBox()]);
      expect(tasks.y).toBeCloseTo(chart.y + chart.height, 0);
    }
  }
  await expect(slider(c)).toBeVisible();
  await expectTasksBelowTrends();
  await expect(page.getByRole('region', {name: '资源使用', exact: true})).toHaveCount(0);
  const [left, middle, right] = await Promise.all([a,b,c].map(card => slider(card).boundingBox()));
  expect(left.y).toBe(middle.y);
  expect(middle.y).toBe(right.y);
  expect(left.x + left.width).toBeLessThan(middle.x);
  expect(middle.x + middle.width).toBeLessThan(right.x);
  expect(await a.locator('.resource-axis').innerText()).toBe(await c.locator('.resource-axis').innerText());
  expect(await b.locator('path.plot-line.cpu').getAttribute('d')).toMatch(/M.*M/);
  expect(lookups).toEqual([]);
  await b.getByRole('button', {name: 'CPU 峰值', exact: true}).click();
  await expect(b.getByRole('button', {name: 'B 的峰值任务', exact: true})).toBeVisible();
  expect(lookups).toEqual([{node:'worker-b', at:time(-190)}]);
  await expect(a.getByRole('region', {name:'关联执行'})).toHaveCount(0);
  await page.setViewportSize({width: 390, height: 844});
  await expectTasksBelowTrends();
  const secondNode = page.getByRole('article').filter({has: b});
  expect((await a.boundingBox()).y + (await a.boundingBox()).height).toBeLessThanOrEqual((await secondNode.boundingBox()).y);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

async function mockResourceHistory(page, { includeSurges = false } = {}) {
  const recent = Math.floor(Date.now() / 5000) * 5000 - 20000;
  const at = seconds => displayDateTime(new Date(recent + seconds * 1000).toISOString());
  const firstTime = at(-15);
  const cpuTime = at(-10);
  const memoryTime = at(-5);
  const cpuSample = { time: cpuTime, cpu: 95.1, memory: 56.8 };
  const memorySample = { time: memoryTime, cpu: 46.9, memory: 94.2 };
  const surges = [
    { ...memorySample, metric: 'memory', from: cpuTime, before: 56.8, after: 94.2 },
    { ...cpuSample, metric: 'cpu', from: firstTime, before: 21.1, after: 95.1 },
  ];
  const requests = [];
  await page.route('**/api/taskinfo/dashboard*', route => {
    requests.push(new URL(route.request().url()).searchParams);
    return route.fulfill({
      json: success({
        summary: { total: 4, pending: 1, failed_jobs: 0, invalid: 0 },
        cpu_timeline: {
          current: 20.3,
          current_memory: 51.0,
          sample_interval_seconds: 5,
          samples: [
            { time: firstTime, cpu: 21.1, memory: 51.5 },
            cpuSample,
            memorySample,
            { time: at(0), cpu: 20.3, memory: 51.0 },
          ],
          ...(includeSurges ? { surges } : {}),
        },
      }),
    });
  });
  return {
    requests, firstTime, cpuTime, memoryTime, at,
    cpuTask: {
      run_id: cpuRun, pid: 'reports', task_name: '峰值报表任务', start_time: at(-14), end_time: at(-8),
    },
    memoryTask: {
      run_id: memoryRun, pid: 'archive', task_name: '峰值归档任务', start_time: at(-7), end_time: at(-1),
    },
  };
}

test('dashboard compares resource peaks inline and opens the selected execution on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const { requests, firstTime, cpuTime, memoryTime, cpuTask, memoryTask } = await mockResourceHistory(page);
  const lookups = [];
  await page.route('**/api/taskinfo/resource-peak?**', route => {
    const time = new URL(route.request().url()).searchParams.get('at');
    lookups.push(time);
    return route.fulfill({
      json: success({ items: time === cpuTime ? [cpuTask] : time === memoryTime ? [memoryTask] : [], truncated: false }),
    });
  });
  const log = '峰值归档执行详情日志';
  await page.route('**/api/taskinfo/run?**', route => route.fulfill({
    json: success({
      record: { ...memoryTask, status: 'success' },
      content: log, start_offset: 0, next_offset: 0, log_size: 0, log_unavailable: false, has_more: false,
    }),
  }));

  await login(page);
  const resources = page.getByRole('region', { name: '资源使用', exact: true });
  const cpuTaskLink = resources.getByRole('button', { name: cpuTask.task_name, exact: true });
  const memoryTaskLink = resources.getByRole('button', { name: memoryTask.task_name, exact: true });
  await expect(cpuTaskLink).toBeVisible();
  await expectChartSpace(resources, 150);
  expect(requests[0].get('compact')).toBe('true');
  expect(requests[0].get('resource_history')).toBe('true');
  expect(lookups[0]).toBe(cpuTime);
  await expect(resources).toContainText('峰值时运行');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await resources.getByRole('slider', { name: 'CPU 曲线', exact: true }).press('Home');
  await expect.poll(() => lookups.at(-1)).toBe(firstTime);
  await expect(cpuTaskLink).toHaveCount(0);
  await resources.getByRole('button', { name: 'CPU 峰值', exact: true }).click();
  await expect(cpuTaskLink).toBeVisible();

  await page.setViewportSize({ width: 390, height: 844 });
  await expectChartSpace(resources, 120);
  await resources.getByRole('button', { name: '内存峰值', exact: true }).click();
  await expect(memoryTaskLink).toBeVisible();
  await expect(cpuTaskLink).toHaveCount(0);
  expect(lookups.at(-1)).toBe(memoryTime);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);

  const runRequest = page.waitForRequest(request => new URL(request.url()).pathname === '/api/taskinfo/run');
  await memoryTaskLink.click();
  expect(new URL((await runRequest).url()).searchParams.get('run_id')).toBe(memoryRun);
  const drawer = page.getByRole('dialog', { name: /峰值归档任务/ });
  await expect(drawer).toHaveClass(/\bmodal-drawer\b/);
  await expect(drawer.getByLabel('执行日志', { exact: true })).toHaveText(log);
});

test('a slower CPU peak lookup cannot overwrite a newer memory peak', async ({ page }) => {
  const { cpuTime, memoryTime, cpuTask, memoryTask } = await mockResourceHistory(page);
  let releaseCpu, finishCpu;
  const cpuGate = new Promise(resolve => { releaseCpu = resolve; });
  const cpuFinished = new Promise(resolve => { finishCpu = resolve; });
  const cpuRequestDone = new Promise(resolve => {
    const check = request => {
      const url = new URL(request.url());
      if (url.pathname === '/api/taskinfo/resource-peak' && url.searchParams.get('at') === cpuTime) resolve();
    };
    page.on('requestfinished', check);
    page.on('requestfailed', check);
  });
  const lookups = [];
  await page.route('**/api/taskinfo/resource-peak?**', async route => {
    const time = new URL(route.request().url()).searchParams.get('at');
    lookups.push(time);
    if (time === cpuTime) {
      await cpuGate;
      try {
        await route.fulfill({ json: success({ items: [cpuTask], truncated: false }) });
      } finally {
        finishCpu();
      }
      return;
    }
    await route.fulfill({ json: success({ items: time === memoryTime ? [memoryTask] : [], truncated: false }) });
  });
  try {
    await login(page);
    await expect.poll(() => lookups.includes(cpuTime)).toBe(true);
    const resources = page.getByRole('region', { name: '资源使用', exact: true });
    await resources.getByRole('button', { name: '内存峰值', exact: true }).click();
    await expect(resources.getByRole('button', { name: memoryTask.task_name, exact: true })).toBeVisible();
    releaseCpu();
    await Promise.all([cpuFinished, cpuRequestDone]);
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await expect(resources.getByRole('button', { name: memoryTask.task_name, exact: true })).toBeVisible();
    await expect(resources.getByRole('button', { name: cpuTask.task_name, exact: true })).toHaveCount(0);
  } finally {
    releaseCpu();
  }
});

test('dashboard separates multiple resource surges and shows when candidate tasks started', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const { firstTime, cpuTime, memoryTime, at, cpuTask, memoryTask } = await mockResourceHistory(page, { includeSurges: true });
  const newerTask = {
    run_id: 'c'.repeat(32), pid: 'recent', task_name: '刚启动的任务', start_time: at(-21), end_time: at(-11),
  };
  const longTask = {
    run_id: 'd'.repeat(32), pid: 'long', task_name: '长时间运行的任务', start_time: at(-60), end_time: at(-6),
  };
  const lookups = [];
  await page.route('**/api/taskinfo/resource-peak?**', route => {
    const params = new URL(route.request().url()).searchParams;
    const lookup = { at: params.get('at'), from: params.get('from') };
    lookups.push(lookup);
    const items = lookup.at === memoryTime ? [memoryTask] : lookup.from ? [cpuTask, newerTask, longTask] : [cpuTask];
    return route.fulfill({ json: success({ items, truncated: false }) });
  });

  await login(page);
  const resources = page.getByRole('region', { name: '资源使用', exact: true });
  const surge = (metric, time) => resources.getByRole('button', {
    name: new RegExp(`(?=.*${metric})(?=.*${time.slice(11)})(?=.*个百分点)`),
  });
  const taskRow = task => resources.getByRole('listitem').filter({
    has: page.getByRole('button', { name: task.task_name, exact: true }),
  });

  await expect(resources).toContainText('资源突增');
  await expect(surge('内存', memoryTime)).toBeVisible();
  await expect(surge('CPU', cpuTime)).toBeVisible();
  await expect(taskRow(memoryTask)).toContainText('突增期间启动');
  expect(lookups.at(-1)).toEqual({ at: memoryTime, from: cpuTime });

  await surge('CPU', cpuTime).click();
  await expect(resources).toContainText('突增时运行');
  await expect(taskRow(cpuTask)).toContainText('突增期间启动');
  await expect(taskRow(newerTask)).toContainText('突增前刚启动');
  await expect(taskRow(longTask)).toContainText('此前已在运行');
  await expect(taskRow(memoryTask)).toHaveCount(0);
  expect(lookups.at(-1)).toEqual({ at: cpuTime, from: firstTime });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);

  await resources.getByRole('button', { name: 'CPU 峰值', exact: true }).click();
  await expect(taskRow(newerTask)).toHaveCount(0);
  await expect(taskRow(cpuTask)).toBeVisible();
  expect(lookups.at(-1)).toEqual({ at: cpuTime, from: null });
});
