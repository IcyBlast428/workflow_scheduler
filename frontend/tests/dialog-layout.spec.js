import {test, expect} from '@playwright/test';
import {detailTab} from './navigation-helpers.js';

async function openTask(page) {
  await page.goto('/#tasks');
  await page.getByLabel('用户名', {exact: true}).fill('admin');
  await page.getByLabel('密码', {exact: true}).fill('browser-test-password');
  await page.getByRole('button', {name: '登录', exact: true}).click();
  await page.locator('.task-table tbody tr').filter({hasText: 'acceptance__slow'}).locator('.task-name-link').click();
  await expect(page.locator('.task-metadata')).toBeVisible();
  await expect(page.getByRole('button', {name: '刷新详情', exact: true})).toBeEnabled();
}

async function expectWithinBody(control, body) {
  await control.scrollIntoViewIfNeeded();
  const bounds = await control.boundingBox(), viewport = await body.boundingBox();
  expect(bounds.y).toBeGreaterThanOrEqual(viewport.y);
  expect(bounds.y + bounds.height).toBeLessThanOrEqual(viewport.y + viewport.height);
}

test('short and narrow task dialogs keep publication and source controls reachable', async ({page}) => {
  await openTask(page);
  const dialog = page.locator('.task-workbench'), body = dialog.locator('.task-detail-body');
  for (const viewport of [{width: 320, height: 568}, {width: 844, height: 390}]) {
    await page.setViewportSize(viewport);
    await detailTab(page, '代码版本');
    const entry = dialog.getByLabel('Python 入口', {exact: true});
    await expect(entry).toBeVisible();
    expect((await dialog.locator('.detail-panels').boundingBox()).height).toBeGreaterThan(200);
    await expectWithinBody(entry, body);
    const close = await dialog.locator(':scope > .modal-head').getByTitle('关闭').boundingBox();
    expect(close.y).toBeGreaterThanOrEqual(0);
    expect(close.y + close.height).toBeLessThanOrEqual(viewport.height);
    await detailTab(page, '查看代码');
    await expect(dialog.locator('.source-code')).toContainText('print');
    await expectWithinBody(dialog.getByRole('button', {name: '下一页内容', exact: true}), body);
    expect(await body.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
  }
});

test('schedule editing stays in the task header when switching groups', async ({page}) => {
  await openTask(page);
  const dialog = page.locator('.task-workbench');
  const summary = dialog.getByLabel('任务运行摘要');
  const groups = dialog.getByRole('navigation', {name: '任务工作区'});
  const edit = dialog.getByRole('button', {name: '编辑调度', exact: true});
  const header = dialog.locator(':scope > .modal-head');
  for (const viewport of [{width: 1440, height: 900}, {width: 320, height: 568}]) {
    await page.setViewportSize(viewport);
    await detailTab(page, '调度时间');
    await expect(header.getByRole('button', {name: '编辑调度', exact: true})).toBeVisible();
    const initial = await edit.boundingBox();
    const summaryTop = (await summary.boundingBox()).y;
    const groupsTop = (await groups.boundingBox()).y;
    await detailTab(page, '代码版本');
    await expect(groups.getByRole('button', {name: '发布', exact: true})).toHaveAttribute('aria-pressed', 'true');
    await expect(edit).toHaveCount(1);
    expect(await edit.boundingBox()).toEqual(initial);
    expect((await summary.boundingBox()).y).toBe(summaryTop);
    expect((await groups.boundingBox()).y).toBe(groupsTop);
    expect(initial.x + initial.width).toBeLessThan(viewport.width);
    await edit.click();
    const schedule = page.getByRole('dialog', {name: /任务配置/});
    await expect(schedule).toBeVisible();
    await schedule.getByRole('button', {name: '取消', exact: true}).click();
    await expect(edit).toBeFocused();
  }
});

test('release gates, release notes and long SDK hashes retain space at mobile width', async ({page}) => {
  await page.setViewportSize({width: 390, height: 844});
  const candidateVersion = 'c'.repeat(32);
  const sdkHash = 'e'.repeat(64);
  await page.route('**/api/taskinfo/packages/preview?*', async route => {
    const response = await route.fetch();
    const payload = await response.json();
    Object.assign(payload.data.release, {version: candidateVersion, status: 'ready', published_at: ''});
    Object.assign(payload.data.preflight, {candidate_version: candidateVersion, shared_sdk_candidate: sdkHash});
    await route.fulfill({response, json: payload});
  });
  await openTask(page);
  await detailTab(page, '代码版本');
  const preview = page.locator('.release-preview');
  await expect(preview.locator('.release-gates')).toBeVisible();
  const spacing = await preview.evaluate(element => {
    const gates = element.querySelector('.release-gates').getBoundingClientRect();
    const label = element.querySelector('.release-reason');
    const input = label.querySelector('input').getBoundingClientRect();
    const text = document.createRange();
    text.selectNode(label.firstChild);
    return {section: label.getBoundingClientRect().top - gates.bottom, field: input.top - text.getBoundingClientRect().bottom};
  });
  expect(spacing.section).toBeGreaterThanOrEqual(12);
  expect(spacing.field).toBeGreaterThanOrEqual(6);
  const sdk = preview.locator('.release-checklist').getByText(/^公共 SDK/);
  await expect(sdk).toBeHidden();
  await preview.getByText('检查详情', {exact: true}).click();
  await expect(sdk).toBeVisible();
  await expect(sdk).toHaveAttribute('title', sdkHash);
  await expect(sdk).toContainText('公共 SDK eeeeeeee');
  expect(await sdk.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
});

test('desktop task toolbar remains fixed during a delayed detail refresh', async ({page}) => {
  await page.setViewportSize({width: 1440, height: 900});
  await openTask(page);
  const dialog = page.locator('.task-workbench'), toolbar = dialog.locator('.detail-toolbar');
  const initialDialog = await dialog.boundingBox(), initialToolbar = await toolbar.boundingBox();
  let release;
  const gate = new Promise(resolve => {release = resolve;});
  await page.route('**/api/taskinfo/detail?*', async route => {
    const response = await route.fetch();
    await gate;
    await route.fulfill({response});
  });
  try {
    await dialog.getByRole('button', {name: '刷新详情', exact: true}).click();
    await expect(dialog.getByRole('button', {name: '刷新中…', exact: true})).toBeDisabled();
    await expect(dialog.locator('.task-detail-body > .loading-status')).toHaveClass(/is-loading/);
    expect(await toolbar.boundingBox()).toEqual(initialToolbar);
    expect(await dialog.boundingBox()).toEqual(initialDialog);
  } finally {
    release();
  }
  await expect(dialog.getByRole('button', {name: '刷新详情', exact: true})).toBeEnabled();
  expect(await toolbar.boundingBox()).toEqual(initialToolbar);
});


test('nested release trial settings fit inside a narrow task dialog', async ({page}) => {
  await page.setViewportSize({width: 320, height: 568});
  await openTask(page);
  await detailTab(page, '代码版本');
  const release = page.locator('.release-body');
  await release.locator('summary').filter({hasText: '试运行设置与执行请求'}).click();
  const operations = release.locator('.task-operations');
  await expect(operations.getByRole('button', {name: '保存运行策略', exact: true})).toBeEnabled();
  const overflow = await operations.evaluate(element => [element, ...element.querySelectorAll('.filter-grid')]
    .map(item => ({width: item.clientWidth, scrollWidth: item.scrollWidth})));
  for (const bounds of overflow) expect(bounds.scrollWidth).toBeLessThanOrEqual(bounds.width + 1);
  await expectWithinBody(operations.getByRole('button', {name: '保存运行策略', exact: true}), page.locator('.task-detail-body'));
});
