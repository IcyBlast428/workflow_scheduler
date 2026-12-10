import { test, expect } from '@playwright/test';

async function openTasks(page, username = 'admin') {
  await page.goto('/#tasks');
  await page.getByLabel('用户名', {exact: true}).fill(username);
  await page.getByLabel('密码', {exact: true}).fill('browser-test-password');
  await page.getByRole('button', {name: '登录', exact: true}).click();
}
const group = (page, task) => page.getByRole('group', {name: task + ' 的执行节点', exact: true});
const checkbox = (row, node) => row.getByRole('checkbox', {name: node, exact: true});

async function inventory(page) {
  const rows = [
    {id: 'daily', name: '日报', permissions: ['schedule'], placement: {nodes: [], revision: 0}},
    {id: 'private', name: '结算', permissions: [], placement: {nodes: [], revision: 1}},
    {id: 'locked', name: '推理', permissions: ['schedule'], placement: {node: 'worker-a', revision: 0, locked: true}},
    {id: 'retired', name: '归档', permissions: ['schedule'], placement: {nodes: ['old-worker', 'worker-b'], revision: 4, eligible: false}},
    {id: 'local', name: '本机任务', permissions: []},
  ];
  const requests = [];
  let conflict = false, wait = null;
  const ok = data => ({code: 20000, data});
  await page.route('**/api/taskinfo/state?**', route => {
    const query = new URL(route.request().url()).searchParams.get('taskname');
    const items = rows.filter(row => !query || row.name.includes(query));
    return route.fulfill({json: ok({items, total: items.length,
      placement_nodes: ['a', 'b', 'c'].map(id => ({name: 'worker-' + id, online: id !== 'b'}))})});
  });
  await page.route('**/api/taskinfo/placement', async route => {
    expect(route.request().method()).toBe('PUT');
    const body = route.request().postDataJSON();
    requests.push(body);
    const row = rows.find(row => row.id === body.pid);
    if (wait) await wait;
    if (conflict) {
      row.placement = {...row.placement, nodes: ['worker-c'], revision: row.placement.revision + 1};
      return route.fulfill({status: 409, json: {message: '节点分配已被其他人修改。'}});
    }
    expect(body.revision).toBe(row.placement.revision);
    row.placement = {...row.placement, nodes: body.nodes, revision: body.revision + 1};
    return route.fulfill({json: ok(row.placement)});
  });
  return {requests, setConflict: () => { conflict = true; }, hold: () => {
    let release;
    wait = new Promise(resolve => { release = resolve; });
    return release;
  }};
}

test('task rows retain rapid multi-selection and distinguish all nodes from automatic', async ({page}) => {
  const state = await inventory(page);
  await page.addInitScript(() => localStorage.setItem('wfs:task-table:v1:admin', JSON.stringify({view: 'placement'})));
  await openTasks(page);
  await expect(page.getByRole('button', {name: '列表', exact: true})).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('button', {name: '节点连线'})).toHaveCount(0);
  const daily = group(page, '日报');
  const [a,b,c] = ['worker-a','worker-b','worker-c'].map(node => checkbox(daily, node));
  await expect(page.locator('.task-table thead th').last()).toHaveText('节点');
  await expect(page.locator('.task-table tbody tr').first().locator('td:last-child')).toContainText('A');
  const row = page.locator('tr').filter({has: daily});
  expect((await daily.boundingBox()).x).toBeGreaterThan((await row.locator('.action-cell').boundingBox()).x);
  await expect(daily).not.toContainText('自动分配');
  const [first, second, third] = await Promise.all([a, b, c].map(input => input.boundingBox()));
  expect(first.x).toBe(second.x);
  expect(second.x).toBe(third.x);
  expect(first.y + first.height).toBeLessThan(second.y);
  expect(second.y + second.height).toBeLessThan(third.y);
  await expect(checkbox(group(page, '推理'), 'worker-a')).toBeChecked();
  await expect(checkbox(group(page, '推理'), 'worker-a')).toBeDisabled();
  await expect(group(page, '本机任务')).toHaveCount(0);
  const release = state.hold();
  try {
    await a.check();
    await expect.poll(() => state.requests.length).toBe(1);
    await b.check();
    await c.press('Space');
    await expect(c).toBeChecked();
    expect(state.requests).toHaveLength(1);
  } finally { release(); }
  await expect(daily).toHaveAttribute('aria-busy', 'false');
  expect(state.requests).toEqual([
    {pid: 'daily', nodes: ['worker-a'], revision: 0},
    {pid: 'daily', nodes: ['worker-a','worker-b','worker-c'], revision: 1},
  ]);
  await expect(daily).not.toContainText('自动分配');
  await a.uncheck(); await b.uncheck(); await c.uncheck();
  await expect(daily).toHaveAttribute('aria-busy', 'false');
  await expect(daily.locator('input:checked')).toHaveCount(0);
  expect(state.requests.at(-1).nodes).toEqual([]);
  state.setConflict();
  await b.check();
  await expect(page.locator('.toast-root')).toContainText('其他人');
  await expect(c).toBeChecked();
  await expect(b).not.toBeChecked();
  const compact = page.getByRole('switch', {name: /任务列表密度/});
  await compact.click();
  await expect(page.getByRole('columnheader', {name: '节点', exact: true})).toHaveCount(0);
  await expect(daily).toHaveCount(0);
  await page.getByRole('button', {name: '网格', exact: true}).click();
  await expect(daily).toHaveCount(0);
  await page.getByRole('button', {name: '列表', exact: true}).click();
  await compact.click();
  await expect(c).toBeChecked();
});

test.describe('mobile node selection', () => {
  test.use({hasTouch: true, viewport: {width: 390, height: 844}});
  test('grid cards and list rows share choices, permissions and removed-node handling', async ({page}) => {
    const {requests} = await inventory(page);
    await openTasks(page, 'browser-maintainer');
    await expect(checkbox(group(page, '结算'), 'worker-a')).toBeDisabled();
    const mobileRow = page.locator('tr').filter({has: group(page, '日报')});
    const [mobileNodes, mobileActions] = await Promise.all([
      mobileRow.locator('.node-choices').boundingBox(), mobileRow.locator('.task-actions').boundingBox(),
    ]);
    expect(mobileNodes.x).toBeGreaterThanOrEqual(mobileActions.x + mobileActions.width);
    await checkbox(group(page, '日报'), 'worker-b').tap();
    await page.getByRole('button', {name: '网格', exact: true}).tap();
    const grid = page.getByRole('list', {name: '任务网格'});
    const daily = group(grid, '日报');
    const card = grid.getByRole('listitem').filter({has: group(page, '日报')});
    const [cardNodes, cardActions] = await Promise.all([daily.boundingBox(), card.locator('.task-actions').boundingBox()]);
    expect(cardNodes.x).toBeGreaterThanOrEqual(cardActions.x + cardActions.width);
    await expect(checkbox(daily, 'worker-b')).toBeChecked();
    await checkbox(daily, 'worker-a').tap();
    await expect(daily).toHaveAttribute('aria-busy', 'false');
    expect(requests.at(-1).nodes).toEqual(['worker-a','worker-b']);
    const retired = group(grid, '归档');
    await expect(checkbox(retired, 'worker-a')).toBeDisabled();
    await checkbox(retired, 'old-worker').tap();
    await expect(checkbox(retired, 'old-worker')).toHaveCount(0);
    await checkbox(retired, 'worker-b').uncheck();
    await expect(retired).toHaveAttribute('aria-busy', 'false');
    expect(requests.at(-1).nodes).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
});

test('single-node task lists have no placement controls', async ({page}) => {
  await openTasks(page);
  await expect(page.locator('.task-table tbody tr').first()).toBeVisible();
  await expect(page.locator('.node-choices')).toHaveCount(0);
});
