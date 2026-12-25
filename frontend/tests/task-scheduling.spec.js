import { test, expect } from '@playwright/test';

test('task row styling and daily paired times survive saving and reopening', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto('/#tasks');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  const row = page
    .locator('.task-table tbody tr')
    .filter({ hasText: 'acceptance__slow' });
  await expect(row).toBeVisible();
  await expect(page.locator('.panel > .loading-status')).toHaveAttribute(
    'aria-busy',
    'false',
  );
  await expect(row).not.toContainText('尚未配置调度策略');
  await expect(row.locator('.action-cell .favorite-button')).toHaveCount(0);
  await expect(
    page.getByRole('button', { name: /检查更新|同步任务|全量重载/ }),
  ).toHaveCount(0);
  await expect(page.locator('.status-chip')).toHaveCount(0);
  const headingColors = await page
    .locator('.task-table thead th')
    .evaluateAll((nodes) =>
      nodes.map((el) => getComputedStyle(el).backgroundColor),
    );
  expect(new Set(headingColors).size).toBe(1);
  const nameBox = await row.locator('.task-name-link').boundingBox();
  const idBox = await row.locator('.task-row-id').boundingBox();
  expect(Math.abs(nameBox.x - idBox.x)).toBeLessThan(1);
  expect(
    await row
      .locator('.task-name-link')
      .evaluate((el) => parseFloat(getComputedStyle(el).fontSize)),
  ).toBeGreaterThanOrEqual(16);
  await expect(row.locator('.task-name-cell .favorite-button')).toHaveCount(0);
  await row.hover();
  await expect
    .poll(() =>
      row
        .locator('td')
        .evaluateAll(
          (cells) =>
            new Set(cells.map((cell) => getComputedStyle(cell).backgroundColor))
              .size,
        ),
    )
    .toBe(1);
  await row.getByRole('button', { name: '更多', exact: true }).click();
  await page
    .locator('.action-menu')
    .getByRole('button', { name: '配置', exact: true })
    .click();
  const dialog = page.locator('.schedule-modal');
  const enabled = dialog.getByLabel('启用自动调度');
  await expect(enabled).toBeEnabled();
  await enabled.uncheck();
  const cards = await dialog
    .locator('.schedule-overview > .runtime-card')
    .evaluateAll((elements) =>
      elements.map((el) => {
        const r = el.getBoundingClientRect();
        return { x: r.x, y: r.y, right: r.right, bottom: r.bottom };
      }),
    );
  expect(Math.abs(cards[0].y - cards[1].y)).toBeLessThan(2);
  expect(cards[1].x).toBeGreaterThan(cards[0].right);
  const resources = dialog.locator('.resource-settings summary');
  await resources.click();
  await expect(dialog.locator('#task-memory')).toBeVisible();
  const inputs = await dialog
    .locator('#task-memory, #task-cpu')
    .evaluateAll((elements) =>
      elements.map((el) => el.getBoundingClientRect().y),
    );
  expect(Math.abs(inputs[0] - inputs[1])).toBeLessThan(2);
  const policyBox = await dialog.locator('.schedule-editor').boundingBox();
  expect(policyBox.y).toBeGreaterThan(
    Math.max(...cards.map((card) => card.bottom)),
  );
  await resources.click();
  await dialog.getByRole('button', { name: /固定时间/ }).click();
  await dialog.getByLabel('策略类型').selectOption('daily_times');
  await dialog.getByLabel('时间点 1', { exact: true }).fill('05:05');
  await dialog.getByRole('button', { name: '添加时间点', exact: true }).click();
  await dialog.getByLabel('时间点 2', { exact: true }).fill('06:55');
  const times = dialog.locator('.preview-time > span');
  await expect
    .poll(async () => [...new Set(await times.allTextContents())].sort())
    .toEqual(['05:05:00', '06:55:00']);
  const preview = dialog.getByRole('region', { name: '未来执行时间' });
  expect(await preview.locator('.preview-times').evaluate(list => getComputedStyle(list).overflowY)).toBe('visible');
  // Changing an existing array entry must refresh the preview as well.
  await dialog.getByLabel('时间点 2', { exact: true }).fill('07:25');
  await expect
    .poll(async () => [...new Set(await times.allTextContents())].sort())
    .toEqual(['05:05:00', '07:25:00']);
  await dialog.getByLabel('时间点 2', { exact: true }).fill('06:55');
  await dialog.getByRole('button', { name: '保存配置', exact: true }).click();
  await expect(dialog).not.toBeVisible();
  const toast = page
    .locator('.toast.success')
    .filter({ hasText: '任务配置已保存' });
  await expect(toast).toBeVisible();
  // Success notifications share the semantic color of successful executions.
  await expect(toast).toHaveCSS('border-left-color', 'rgb(85, 220, 177)');
  await expect(toast.locator(':scope > svg')).toHaveCSS('stroke', 'rgb(85, 220, 177)');
  await expect(toast.getByRole('button', { name: /关闭提示/ }).locator('svg')).toBeVisible();
  await row.getByRole('button', { name: '更多', exact: true }).click();
  await page
    .locator('.action-menu')
    .getByRole('button', { name: '配置', exact: true })
    .click();
  await expect(dialog.getByLabel('策略类型')).toHaveValue('daily_times');
  await expect(dialog.getByLabel('时间点 1', { exact: true })).toHaveValue(
    '05:05',
  );
  await expect(dialog.getByLabel('时间点 2', { exact: true })).toHaveValue(
    '06:55',
  );
  await expect(enabled).not.toBeChecked();
  await expect
    .poll(async () => [...new Set(await times.allTextContents())].sort())
    .toEqual(['05:05:00', '06:55:00']);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect
    .poll(() =>
      page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
    )
    .toBe(true);
  const mobileCards = await dialog
    .locator('.schedule-overview > .runtime-card')
    .evaluateAll((elements) =>
      elements.map((el) => {
        const r = el.getBoundingClientRect();
        return { x: r.x, y: r.y, bottom: r.bottom };
      }),
    );
  expect(mobileCards[1].y).toBeGreaterThan(mobileCards[0].bottom);
  await dialog.getByRole('button', { name: '取消', exact: true }).click();
});

test('directory owners can be selected and their email preferences restored', async ({ page }) => {
  const contacts = [
    { id: 'contact-a', name: '王明', label: '王明' },
    { id: 'contact-b', name: '赵宁', label: '赵宁' },
  ];
  let directoryReads = 0;
  await page.route('**/api/taskinfo/owners?*', (route) => {
    expect(new URL(route.request().url()).searchParams.get('pid')).toBe('acceptance__slow');
    directoryReads += 1;
    if (directoryReads === 1) {
      return route.fulfill({ status: 503, json: { code: 50000, message: '模拟通讯录暂时不可用' } });
    }
    return route.fulfill({ json: { code: 20000, data: { items: contacts, configured: true } } });
  });
  let schedule = {
    pid: 'acceptance__slow',
    version: 1,
    source: 'database',
    configured: true,
    form: { version: 1, owner: '原负责人' },
  };
  let submitted;
  await page.route('**/api/taskinfo/schedule**', (route) => {
    if (route.request().method() === 'PUT') {
      submitted = route.request().postDataJSON();
      schedule = {
        ...schedule,
        version: 2,
        form: {
          ...submitted,
          version: 2,
          owner: contacts.filter(({ id }) => submitted.owner_ids.includes(id)).map(({ name }) => name).join('、'),
        },
      };
    }
    if (route.request().method() === 'POST') {
      return route.fulfill({ json: { code: 20000, data: { preview: [] } } });
    }
    return route.fulfill({ json: { code: 20000, data: schedule } });
  });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/#tasks');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  const row = page.locator('.task-table tbody tr').filter({ hasText: 'acceptance__slow' });
  const dialog = page.locator('.schedule-modal');
  async function openSchedule() {
    await row.getByRole('button', { name: '更多', exact: true }).click();
    await page.locator('.action-menu').getByRole('button', { name: '配置', exact: true }).click();
  }
  await openSchedule();
  const picker = dialog.getByRole('button', { name: '选择负责人', exact: true });
  const successEmail = dialog.getByRole('checkbox', { name: '执行成功时发送输出', exact: true });
  const failureEmail = dialog.getByRole('checkbox', { name: '执行失败或超时时发送错误信息', exact: true });
  await expect(dialog.getByText('原负责人为 原负责人。可以从通讯录重新选择。')).toBeVisible();
  await expect(failureEmail).toBeDisabled();
  await picker.press('Space');
  await expect(dialog.getByText('暂时无法读取负责人通讯录。')).toBeVisible();
  await dialog.getByRole('button', { name: '重试', exact: true }).click();
  const search = dialog.getByLabel('搜索姓名');
  await search.fill('通讯录中不存在');
  await search.press('Enter');
  await expect(dialog.getByText('没有符合条件的负责人。')).toBeVisible();
  await expect(dialog.getByRole('button', { name: '保存配置', exact: true })).toBeDisabled();
  await search.fill('王');
  await dialog.getByRole('checkbox', { name: '王明', exact: true }).check();
  await search.clear();
  await dialog.getByRole('checkbox', { name: '赵宁', exact: true }).check();
  await successEmail.check();
  await failureEmail.check();
  await expect(dialog.getByLabel('保存前变更摘要')).toContainText('王明、赵宁');
  await dialog.getByRole('button', { name: '保存配置', exact: true }).click();
  await expect(dialog).toBeHidden();
  expect(submitted.owner_ids).toEqual(['contact-a', 'contact-b']);
  expect(submitted.owner_email_on_success).toBe(true);
  expect(submitted.owner_email_on_failure).toBe(true);

  await page.setViewportSize({ width: 390, height: 844 });
  await openSchedule();
  await expect(successEmail).toBeChecked();
  await expect(failureEmail).toBeChecked();
  await picker.click();
  await expect(dialog.getByRole('checkbox', { name: '王明', exact: true })).toBeChecked();
  await expect(dialog.getByRole('checkbox', { name: '赵宁', exact: true })).toBeChecked();
  expect(await dialog.evaluate((el) => el.scrollWidth)).toBeLessThanOrEqual(390);
  await dialog.getByRole('button', { name: '移除王明', exact: true }).click();
  await dialog.getByRole('button', { name: '移除赵宁', exact: true }).click();
  await expect(failureEmail).not.toBeChecked();
  await expect(failureEmail).toBeDisabled();
});
