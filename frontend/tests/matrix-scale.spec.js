import {test, expect} from '@playwright/test';

test('150-task matrix scrolls to the last task and buffers deltas until the reader is ready', async ({page}) => {
  await page.setViewportSize({width:1100, height:850});
  const tasks = Array.from({length:150}, (_, i) => ({
    pid:'scale-' + i, group:'组' + Math.floor(i / 15), name:'任务 ' + (i + 1),
    records:Array.from({length:25}, (_, j) => ({
      key:i + '-' + j, pid:'scale-' + i, status:'success', time:'2026-11-05 12:00:00',
    })),
  }));
  const last = tasks[149];
  const updated = {...last, records:[{...last.records[0], status:'failed'}, ...last.records.slice(1)]};
  let version = 1;
  let requestedCursor;
  await page.route('**/api/taskinfo/matrix-recent?*', async route => {
    const params = new URL(route.request().url()).searchParams;
    const limit = Number(params.get('limit'));
    requestedCursor = params.get('cursor');
    const cursor = limit + '-v' + version;
    let data = {cursor, limit, incremental:false, tasks:version === 1 ? tasks : [...tasks.slice(1,-1), updated]};
    if (requestedCursor && version !== 3) {
      data = {cursor, limit, incremental:true, tasks:[], removed:[]};
      if (version === 2 && requestedCursor !== cursor) {
        data.tasks = [updated];
        data.removed = [tasks[0].pid];
        data.order = tasks.slice(1).map(task => task.pid);
      }
    }
    await route.fulfill({json:{code:20000, data}});
  });
  await page.goto('/#matrix?tab=recent');
  await page.getByLabel('用户名',{exact:true}).fill('admin');
  await page.getByLabel('密码',{exact:true}).fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  const chart = page.locator('.recent-executions');
  await chart.getByLabel('执行次数').selectOption('25');
  await expect(chart.getByRole('heading',{name:'最近 25 次执行结果'})).toBeVisible();
  const viewport = chart.locator('.recent-scroll');
  const cells = chart.locator('.recent-cell');
  const firstColumn = chart.locator('[data-task="scale-0"]');
  const lastColumn = chart.locator('[data-task="scale-149"]');
  await expect(firstColumn.locator('.recent-cell')).toHaveCount(25);
  expect(await cells.count()).toBeLessThan(1500);
  await expect(lastColumn).toHaveCount(0);
  await viewport.evaluate(el => {el.scrollLeft = el.scrollWidth;});
  await expect(lastColumn.locator('.recent-cell')).toHaveCount(25);
  await expect(firstColumn).toHaveCount(0);
  const newest = lastColumn.locator('.recent-cell').last();
  await newest.focus();
  await expect(newest).toHaveClass(/success/);
  version = 2;
  await page.evaluate(() => window.dispatchEvent(new CustomEvent('wfs:matrix-refresh',{detail:{silent:true}})));
  await expect(chart.getByRole('button',{name:'有新的执行结果 · 更新图表'})).toBeVisible();
  expect(requestedCursor).toBe('25-v1');
  await expect(newest).toBeFocused();
  await expect(newest).toHaveClass(/success/);
  await chart.getByRole('button',{name:'有新的执行结果 · 更新图表'}).click();
  await expect(newest).toHaveClass(/failed/);
  await chart.getByLabel('最近执行分类').selectOption('组0');
  await expect(chart.locator('.recent-task')).toHaveCount(14);
  await expect(firstColumn).toHaveCount(0);
  // A replacement worker may lack the old cursor and send a full snapshot.
  version = 3;
  await chart.getByRole('button',{name:'刷新结果'}).click();
  await expect.poll(() => requestedCursor).toBe('25-v2');
  await expect(chart.getByLabel('最近执行分类')).toHaveValue('组0');
  await expect(chart.locator('.recent-cell')).toHaveCount(14 * 25);
});
