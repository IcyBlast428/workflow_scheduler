import {test, expect} from '@playwright/test';
import {detailTab} from './navigation-helpers.js';

async function openTask(page) {
  await page.goto('/#tasks');
  await page.getByLabel('用户名', {exact: true}).fill('admin');
  await page.getByLabel('密码', {exact: true}).fill('browser-test-password');
  await page.getByRole('button', {name: '登录', exact: true}).click();
  await page.locator('.task-table tbody tr').filter({hasText: 'acceptance__slow'}).locator('.task-name-link').click();
  await expect(page.locator('.task-metadata')).toBeVisible();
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
    await detailTab(page, '版本历史');
    await expect(dialog.locator('.release-preview')).toHaveCount(0);
    const current = dialog.locator('.version-list li').filter({has: page.locator('.version-state.current'), hasText:'任务代码'});
    await current.getByRole('button', {name:'查看版本'}).click();
    const entry = dialog.getByLabel('当前代码详情');
    await expect(entry).toContainText('Python 入口');
    await expectWithinBody(dialog.getByRole('button', {name:'返回版本列表'}), body);
    await expect(entry.locator('select, .release-gates')).toHaveCount(0);
    const close = await dialog.locator(':scope > .modal-head').getByTitle('关闭').boundingBox();
    expect(close.y).toBeGreaterThanOrEqual(0);
    expect(close.y + close.height).toBeLessThanOrEqual(viewport.height);
    await detailTab(page, '查看代码');
    await expect(dialog.locator('.source-code')).toContainText('print');
    await expectWithinBody(dialog.getByRole('button', {name: '下一页内容', exact: true}), body);
    expect(await body.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
  }
});

test('schedule editing opens from the task row menu and keeps the right drawer layout', async ({page}) => {
  await openTask(page);
  const row = page.locator('.task-table tbody tr').filter({hasText: 'acceptance__slow'});
  const more = row.getByRole('button', {name: '更多', exact: true});
  const dialog = page.locator('.task-workbench');
  const summary = dialog.getByLabel('任务运行摘要');
  const toolbar = dialog.locator('.detail-toolbar');
  for (const viewport of [{width: 1440, height: 900}, {width: 320, height: 568}]) {
    await page.setViewportSize(viewport);
    await detailTab(page, '说明与配置');
    const summaryTop = (await summary.boundingBox()).y;
    const toolbarTop = (await toolbar.boundingBox()).y;
    await detailTab(page, '版本历史');
    await expect(dialog.getByRole('tabpanel', {name: '版本历史', exact: true})).toBeVisible();
    await expect(dialog.getByRole('tab', {name:'版本历史'})).toHaveAttribute('aria-selected','true');
    await expect(dialog.getByRole('button', {name: '编辑调度配置', exact: true})).toHaveCount(0);
    expect((await summary.boundingBox()).y).toBe(summaryTop);
    expect((await toolbar.boundingBox()).y).toBe(toolbarTop);
    await dialog.getByRole('button',{name:'关闭', exact:true}).click();
    await more.click();
    await page.getByLabel('任务更多操作').getByRole('button',{name:'配置',exact:true}).click();
    const schedule = page.getByRole('dialog', {name: /任务配置/});
    await expect(schedule.getByLabel('任务名称', {exact: true})).toBeVisible();
    const inset = viewport.width > 600 ? 12 : 0;
    const backdrop = page.locator('.drawer-backdrop').filter({has: schedule});
    await expect.poll(async () => {
      const bounds = await schedule.boundingBox();
      const available = await backdrop.boundingBox();
      return Math.abs(bounds.x + bounds.width - (available.x + available.width - inset));
    }).toBeLessThan(1);
    const drawer = await schedule.boundingBox();
    expect(drawer.y).toBe(inset);
    expect(drawer.height).toBe(viewport.height - inset * 2);
    const body = await schedule.locator('.schedule-body').boundingBox();
    const firstSection = await schedule.locator('.schedule-overview').boundingBox();
    expect(firstSection.y - body.y).toBeLessThan(24);
    await expect(schedule.getByText('配置分工', {exact: true})).toHaveCount(0);
    await schedule.getByRole('button', {name: '取消', exact: true}).click();
    await expect(more).toBeFocused();
    await row.locator('.task-name-link').click();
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
  await detailTab(page, '版本历史');
  await page.locator('.version-list').getByRole('button',{name:'查看版本'}).first().click();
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
  await expect(dialog.getByRole('button', {name: '刷新详情', exact: true})).toBeFocused();
  expect(await toolbar.boundingBox()).toEqual(initialToolbar);
});


test('nested release trial settings fit inside a narrow task dialog', async ({page}) => {
  await page.setViewportSize({width: 320, height: 568});
  await openTask(page);
  await detailTab(page, '版本历史');
  const release = page.locator('.release-body');
  await release.locator('summary').filter({hasText: '试运行设置与执行请求'}).click();
  const operations = release.locator('.task-operations');
  await expect(operations.getByRole('button', {name: '保存运行策略', exact: true})).toBeEnabled();
  const overflow = await operations.evaluate(element => [element, ...element.querySelectorAll('.filter-grid')]
    .map(item => ({width: item.clientWidth, scrollWidth: item.scrollWidth})));
  for (const bounds of overflow) expect(bounds.scrollWidth).toBeLessThanOrEqual(bounds.width + 1);
  await expectWithinBody(operations.getByRole('button', {name: '保存运行策略', exact: true}), page.locator('.task-detail-body'));
});
