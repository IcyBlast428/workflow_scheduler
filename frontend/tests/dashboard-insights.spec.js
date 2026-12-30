import { expect, test } from '@playwright/test';

const pid = 'acceptance__slow';
const failure = { pid, name: '入库检查', run_id: 'b'.repeat(32), last_status: -9, end_time: '2026-11-02 21:20:18.900018' };
const recent = { ...failure, pid: 'old-job', name: '月报归档', run_id: 'old-id', last_status: 0 };
const reply = data => ({ json: { code: 20000, data } });
const fixture = () => ({
  summary: { total: 3, running: 2, paused: 0, stopped: 0, invalid: 1, pending: 0, failed_jobs: 1 },
  cpu_timeline: {},
  insights: {
    as_of: '2026-11-03 21:41:00',
    failures: [failure],
    recent: [recent, failure],
    upcoming: [{ pid, name: '入库检查', next_run_time: '2026-11-03 22:00:00' }],
    trend: Array.from({ length: 24 }, (_, i) => ({
      hour: new Date(Date.UTC(2026, 10, 2, 22 + i)).toISOString().slice(0, 19).replace('T', ' '),
      success: (i * 7) % 11, failed: i % 4 === 0 ? 1 : 0, other: i === 21 ? 1 : 0,
    })),
  },
});

async function login(page, data) {
  const requests = [];
  await page.route('**/api/taskinfo/dashboard*', route => {
    requests.push(new URL(route.request().url()).searchParams);
    return route.fulfill(reply(data));
  });
  await page.goto('/#dashboard');
  await page.getByLabel('用户名', { exact: true }).fill('admin');
  await page.getByLabel('密码', { exact: true }).fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await expect(page.locator('.dashboard-summary')).toHaveAttribute('aria-busy', 'false');
  expect(requests[0].get('insights')).toBe('true');
  expect(requests[0].get('compact')).toBe('true');
}

test('health overview separates task counts from instance counts and limits reruns to confirmation', async ({page}) => {
  const data = fixture();
  data.insights.activity = { active: 3, maximum: 8, waiting: 6 };
  data.insights.failures = [{ ...failure, failed_times: 4 }];
  data.insights.trend.forEach(row => Object.assign(row, { success: 3, failed: 1, other: 1 }));
  const calls = [];
  let pending = true;
  await page.route('**/api/taskinfo/state?**', route => route.fulfill(reply({
    items: [{id:pid, state:'true', pending, last_status:failure.last_status}],
  })));
  await page.route('**/api/taskinfo/call_task?**', route => {
    calls.push(new URL(route.request().url()).searchParams.get('pid'));
    return route.fulfill(reply({ message:'模拟排队' }));
  });
  await login(page, data);
  const band = page.getByRole('region', {name:'运行概况'});
  await expect(band).toContainText('3 / 8');
  await expect(band.getByRole('button', {name:/今日执行/})).toContainText('110');
  await expect(band).toContainText('75.00%');
  await expect(band.locator('.rate')).toContainText('成功 66 · 失败 22');
  const alerts = page.getByRole('region', {name:'异常任务'});
  await expect(alerts).toContainText('连败 4 次');
  const again = alerts.getByRole('button', {name:'重新执行'});
  await again.click();
  await expect(page.getByRole('dialog')).toContainText('异常执行结束于 2026-11-02 21:20:18');
  await page.getByRole('dialog').getByRole('button', {name:'取消'}).click();
  expect(calls).toEqual([]);
  await again.click();
  await page.getByRole('dialog').getByRole('button', {name:'确认执行'}).click();
  await expect(page.getByText('未提交执行', {exact:true})).toBeVisible();
  expect(calls).toEqual([]);
  pending = false;
  await again.click();
  await page.getByRole('dialog').getByRole('button', {name:'确认执行'}).click();
  await expect.poll(() => calls).toEqual([pid]);
  await band.getByRole('button', {name:/等待派发/}).click();
  await expect(page).toHaveURL(/tab=queue.*status=pending/);
});

test('dashboard opens the verified failure and preserves the archived execution timestamp', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 970 });
  const calls = [];
  await page.route('**/api/taskinfo/run?**', route => {
    calls.push(new URL(route.request().url()).searchParams.get('run_id'));
    return route.fulfill(reply({
      record: { pid, run_id: failure.run_id, task_name: failure.name, status: 'timed_out' },
      content: '本次执行超时', start_offset: 0, next_offset: 0, log_size: 0, has_more: false,
    }));
  });
  await page.route('**/api/taskinfo/taskLogDetail?**', route => route.fulfill(reply('归档正文')));
  await login(page, fixture());
  const entry = page.getByRole('region', { name: '异常任务' }).getByRole('button', { name: /查看日志/ });
  await expect(entry).toContainText('11-02 21:20:18');
  await page.getByRole('button', { name: '即将执行' }).click();
  await expect(page.getByRole('region', { name: '即将执行' })).toContainText('今天 22:00:00');
  await expect(page.getByRole('region', { name: '即将执行' })).toContainText('约 19 分钟后');
  await page.screenshot({ path: 'test-results/dashboard-activity.png' });
  await page.getByRole('button', { name: /^异常任务/ }).click();
  await entry.press('Enter');
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByLabel('执行日志', { exact: true })).toHaveText('本次执行超时');
  expect(calls).toEqual([failure.run_id]);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(page).toHaveURL(/#dashboard$/);

  const request = page.waitForRequest('**/api/taskinfo/taskLogDetail?**');
  await page.getByRole('button', { name: '最近执行' }).click();
  await page.getByRole('button', { name: /月报归档/ }).click();
  expect(Object.fromEntries(new URL((await request).url()).searchParams)).toMatchObject({
    pid: recent.pid, id: recent.run_id, end_time: recent.end_time,
  });
  await expect(dialog.getByLabel('执行日志', { exact: true })).toHaveText('归档正文');
});

test('successful bars, counts and recent outcomes use the dashboard greens in both themes', async ({ page }) => {
  await login(page, fixture());
  await page.getByRole('button', { name: '最近执行', exact: true }).click();
  const overview = page.locator('.dashboard-overview');
  for (const theme of ['dark', 'light']) {
    if (theme === 'light') await page.getByRole('button', { name: '亮色主题' }).click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    const green = await overview.evaluate(el => getComputedStyle(el).getPropertyValue('--chart-green').trim());
    const bar = overview.locator('.trend-stack .success:visible').first();
    await expect(bar).toHaveCSS('--tone', green);
    const swatch = await overview.locator('.trend-legend .success dt').evaluate(el =>
      getComputedStyle(el, '::before').backgroundColor);
    await expect(bar).toHaveCSS('background-color', swatch);
    const success = await overview.locator('.run .marker.success').evaluate(el => getComputedStyle(el).backgroundColor);
    await expect(overview.locator('.trend-legend .success dd')).toHaveCSS('color', success);
    await expect(overview.locator('.trend-breakdown .success')).toHaveCSS('color', success);
    await expect(overview.locator('.run').getByText('成功', { exact: true })).toHaveCSS('color', success);
  }
});

test('recent actions share one button style and keep a single keyboard target per row', async ({ page }) => {
  const data = fixture();
  data.insights.recent[0].name = '区域销售月报汇总与历史数据归档';
  await login(page, data);
  await page.getByRole('button', { name: '最近执行', exact: true }).click();
  const panel = page.getByRole('region', { name: '最近执行' });
  const history = panel.getByRole('button', { name: '近 7 天记录', exact: true });
  const rows = panel.getByRole('button', { name: /查看日志$/ });
  await expect(rows).toHaveCount(2);
  await expect(rows.first().locator('button, a, [tabindex]')).toHaveCount(0);
  await page.mouse.move(0, 0);
  for (const theme of ['dark', 'light']) {
    if (theme === 'light') await page.getByRole('button', { name: '亮色主题' }).click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    for (const width of [1440, 768, 540, 390, 320]) {
      await page.setViewportSize({ width, height: 850 });
      const layout = await panel.evaluate(root => {
        const actions = [...root.querySelectorAll('.more, .action')];
        return actions.map(action => {
          const css = getComputedStyle(action);
          const rect = action.getBoundingClientRect();
          const row = action.closest('button');
          return {
            style: [css.fontSize, css.borderRadius, css.backgroundColor, css.color, css.borderColor],
            framed: css.borderStyle === 'solid' && css.textDecorationLine === 'none',
            icon: !!action.querySelector('svg[aria-hidden="true"] path[d]'),
            fits: rect.right <= root.getBoundingClientRect().right && rect.height >= 32 &&
              action.scrollWidth <= action.clientWidth && row.scrollWidth <= row.clientWidth,
          };
        });
      });
      expect(layout, theme + ' ' + width).toEqual(Array(3).fill({
        style: layout[0].style, framed: true, icon: true, fits: true,
      }));
      if ([1440, 320].includes(width)) {
        await panel.screenshot({ path: `test-results/recent-actions-${theme}-${width}.png`, animations: 'disabled' });
      }
    }
  }
  await history.press('Tab');
  await expect(rows.first()).toBeFocused();
  await expect(rows.first()).toHaveCSS('outline-style', 'solid');
  await page.keyboard.press('Shift+Tab');
  await expect(history).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('button', { name: '执行记录', exact: true })).toHaveAttribute('aria-pressed', 'true');
});

test('dashboard rows reach the frame and task counters keep even gutters', async ({ page }) => {
  await login(page, fixture());
  const panel = page.locator('.dashboard-insights');
  const select = name => panel.getByRole('button', { name, exact: true }).click();
  for (const width of [1440, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 900 });
    await select('最近执行');
    const first = panel.locator('li').first();
    await panel.scrollIntoViewIfNeeded();
    await first.hover({ position: { x: 2, y: 16 } });
    const row = await first.evaluate(li => {
      const panel = li.closest('section');
      const frame = panel.getBoundingClientRect();
      const bounds = li.getBoundingClientRect();
      const button = li.querySelector('button').getBoundingClientRect();
      return {
        highlighted: getComputedStyle(li).backgroundColor !== 'rgba(0, 0, 0, 0)',
        full: bounds.left === frame.left + panel.clientLeft && bounds.width === panel.clientWidth,
        clickable: button.left === bounds.left && button.right === bounds.right,
        aligned: li.querySelector('.marker').getBoundingClientRect().left ===
          panel.querySelector('.dashboard-tabs').getBoundingClientRect().left,
      };
    });
    expect(row, 'row at ' + width).toEqual({ highlighted: true, full: true, clickable: true, aligned: true });
    if (width === 1440 || width === 390) {
      await panel.screenshot({ path: `test-results/dashboard-row-hover-${width}.png`, animations: 'disabled' });
    }
    await select('任务概况');
    const cards = panel.locator('.task-counts .metric-card');
    await expect(cards).toHaveCount(4);
    await panel.scrollIntoViewIfNeeded();
    await cards.first().hover();
    const accent = await cards.first().locator('svg').evaluate(icon => getComputedStyle(icon).stroke);
    await expect(cards.first()).toHaveCSS('border-top-color', accent);
    const layout = await panel.evaluate(root => {
      const boxes = [...root.querySelectorAll('.task-counts .metric-card')].map(card => card.getBoundingClientRect());
      const [a, b, c, d] = boxes;
      const gaps = [a.top - root.querySelector('header').getBoundingClientRect().bottom,
        b.left - a.right, c.top > a.top ? c.top - a.bottom : c.left - b.right, d.left - c.right,
        root.querySelector('.distribution').getBoundingClientRect().top - d.bottom];
      return { gaps, padding: parseFloat(getComputedStyle(root).paddingLeft), fits: root.scrollWidth <= root.clientWidth };
    });
    expect(layout.fits).toBe(true);
    expect(layout.padding).toBeGreaterThanOrEqual(10);
    for (const gap of layout.gaps) expect(gap, 'spacing at ' + width).toBeCloseTo(layout.padding, 1);
    if (width === 1440 || width === 390) {
      await panel.screenshot({ path: `test-results/dashboard-counters-${width}.png`, animations: 'disabled' });
    }
  }
});

test('unmatched failures and upcoming plans open task details without guessing a run on mobile', async ({ page }) => {
  const data = fixture();
  const longName = '采购数据合并'.repeat(14);
  data.insights.failures = [{ ...failure, name: longName, run_id: '', end_time: '' }];
  data.insights.upcoming[0].name = longName;
  data.insights.recent[0] = { ...recent, name: longName };
  const runs = [];
  page.on('request', request => { if (new URL(request.url()).pathname === '/api/taskinfo/run') runs.push(request.url()); });
  await page.setViewportSize({ width: 360, height: 780 });
  await login(page, data);
  await expect(page.locator('.failure')).toContainText('查看任务');
  await page.locator('.dashboard-insights').screenshot({ path: 'test-results/dashboard-activity-mobile.png' });
  for (const selector of ['.failure', '.schedule']) {
    if (selector === '.schedule') await page.getByRole('button', { name: '即将执行' }).click();
    const entry = page.locator('.dashboard-insights ' + selector);
    const detail = page.waitForRequest('**/api/taskinfo/detail?**');
    await entry.click();
    expect(new URL((await detail).url()).searchParams.get('pid')).toBe(pid);
    await expect(page.getByRole('dialog', { name: /任务详情/ })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(0);
  }
  expect(runs).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole('button', { name: /^异常任务/ }).click();
  await page.getByRole('button', { name: /配置异常.*查看列表/ }).click();
  await expect(page.getByLabel('任务状态', { exact: true })).toHaveValue('invalid');
});

test('partial data shows unavailable counts and leaves schedules and resource review usable', async ({ page }) => {
  const data = fixture();
  data.summary.failed_jobs = null;
  Object.assign(data.insights, { failures: null, recent: null, trend: null });
  await login(page, data);
  await expect(page.locator('.metric-card.today strong')).toHaveText('—');
  await expect(page.getByText('暂时无法读取执行趋势')).toBeVisible();
  await expect(page.getByText('暂时无法读取异常任务')).toBeVisible();
  await page.getByRole('button', { name: '最近执行' }).click();
  await expect(page.getByText('暂时无法读取最近执行')).toBeVisible();
  await page.getByRole('button', { name: '任务概况' }).click();
  await expect(page.locator('.metric-card.failed_jobs strong')).toHaveText('—');
  await page.getByRole('button', { name: '资源使用' }).click();
  await expect(page.getByRole('region', { name: '资源使用' })).toBeVisible();
  await page.getByRole('button', { name: '即将执行' }).click();
  await page.getByRole('button', { name: '已启用的任务' }).click();
  await expect(page.getByLabel('任务状态', { exact: true })).toHaveValue('enabled');
});

test('closing an execution restores its entry and Back skips the closed drawer', async ({ page }) => {
  await page.route('**/api/taskinfo/run?**', route => route.fulfill(reply({
    record: { pid, run_id: failure.run_id, task_name: failure.name, status: 'timed_out' },
    content: '超时', start_offset: 0, next_offset: 0, log_size: 0, has_more: false,
  })));
  await login(page, fixture());
  await page.getByRole('button', { name: '异常列表', exact: false }).click();
  await expect(page.getByLabel('任务状态', { exact: true })).toHaveValue('failed');
  await page.getByRole('button', { name: '总览', exact: true }).click();
  const entry = page.locator('.dashboard-insights .failure');
  await entry.click();
  await expect(page).toHaveURL(new RegExp('dashboard\\?run=' + failure.run_id));
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(/#dashboard$/);
  await expect(entry).toBeFocused();
  await page.goBack();
  await expect(page).toHaveURL(/#tasks\?overview=failed/);
  await expect(page.getByRole('dialog')).toHaveCount(0);
});
