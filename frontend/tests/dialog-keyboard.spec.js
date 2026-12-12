import { expect, test } from '@playwright/test';

async function openDetail(page, canEdit = false) {
  const schedule = {
    pid:'report', configured:true, version:3, main_file:'main.py',
    form:{ task_name:'日报', schedule_type:'daily_fixed', fixed_time:'09:30', version:3 },
  };
  const fixtures = {
    '/api/user/info': { name:'reader', roles:['viewer'], csrf_token:'ui-test-token' },
    '/api/user/ready': { ready:true },
    '/api/user/health': { status:'ok' },
    '/api/taskinfo/detail': {
      pid:'report', task_name:'日报', current_version:'v1', runs:[], permissions:['schedule'],
      schedule, task_description:{ text:'汇总订单。', revision:1, can_edit:canEdit },
      notifications:[{ id:1, created_at:'2026-12-10 10:00:00', status:'sent' }],
    },
    '/api/taskinfo/schedule': schedule,
  };
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    return route.fulfill({ json:{ code:20000, data:fixtures[path] || {} } });
  });
  await page.goto('/#matrix?pid=report&detail=description');
  const detail = page.locator('.task-workbench');
  const edit = detail.getByRole('button', { name:'编辑调度配置' });
  await expect(edit).toBeVisible();
  return { detail, edit, drawer:page.locator('.schedule-modal'), confirm:page.locator('.confirm-modal') };
}

test('only the top dialog traps Tab and Escape, and a confirmation starts on the safe action', async ({page}) => {
  const { detail, edit, drawer, confirm } = await openDetail(page);
  await expect(detail).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(detail.locator('.task-alerts summary')).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(detail.getByRole('button',{name:'关闭',exact:true})).toBeFocused();
  await edit.click();
  const name = drawer.getByLabel('任务名称',{exact:true});
  await expect(name).toHaveValue('日报');
  await expect(drawer).toBeFocused();
  await expect(detail.locator('..')).toHaveAttribute('inert','');
  await page.keyboard.press('Shift+Tab');
  await expect(drawer.getByRole('button',{name:'取消',exact:true})).toBeFocused();
  await name.fill('未保存的日报');
  await page.keyboard.press('Escape');
  const keep = confirm.getByRole('button',{name:'继续编辑'});
  const discard = confirm.getByRole('button',{name:'放弃修改'});
  await expect(keep).toBeFocused();
  await expect(confirm).toHaveAccessibleDescription(/当前修改尚未保存/);
  await expect(drawer.locator('..')).toHaveAttribute('inert','');
  await page.keyboard.press('Tab');
  await expect(discard).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(confirm.getByRole('button',{name:'关闭',exact:true})).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(discard).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(name).toBeFocused();
  await expect(name).toHaveValue('未保存的日报');
  await expect(drawer.locator('..')).not.toHaveAttribute('inert','');
  await page.keyboard.press('Escape');
  await expect(keep).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(name).toBeFocused();
  await page.keyboard.press('Escape');
  await discard.click();
  await expect(edit).toBeFocused();
  await expect(page.locator('.app-shell')).toHaveAttribute('inert','');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.locator('.app-shell')).not.toHaveAttribute('inert','');
  expect(await page.evaluate(() => document.body.style.overflow)).toBe('');
});

test('IME, local controls and a held Escape cannot dismiss another layer', async ({page}) => {
  const { edit, drawer } = await openDetail(page);
  await edit.click();
  const name = drawer.getByLabel('任务名称',{exact:true});
  await name.focus();
  await name.dispatchEvent('keydown',{key:'Escape',isComposing:true});
  await expect(name).toBeFocused();
  await name.dispatchEvent('keydown',{key:'Escape',repeat:true});
  await expect(name).toBeFocused();
  await name.evaluate(el => el.addEventListener('keydown', event => event.preventDefault(), {once:true}));
  await page.keyboard.press('Escape');
  await expect(name).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(edit).toBeFocused();
});

test('discarding an edit removes its trigger and restores focus to the underlying dialog', async ({page}) => {
  const { detail, confirm } = await openDetail(page,true);
  await detail.getByRole('button',{name:'编辑说明'}).click();
  await detail.locator('.description-input').fill('修改后的说明');
  await detail.getByRole('button',{name:'取消编辑'}).click();
  await confirm.getByRole('button',{name:'放弃修改'}).click();
  await expect(detail.locator('.description-input')).toHaveCount(0);
  await expect(detail).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(detail.getByRole('button',{name:'关闭',exact:true})).toBeFocused();
});

test('removing a lower drawer through navigation keeps the top one active until it closes', async ({page}) => {
  const { detail, edit, drawer } = await openDetail(page);
  await edit.click();
  const name = drawer.getByLabel('任务名称',{exact:true});
  await name.focus();
  // Login normalizes the URL to /viewer/. Change only the hash to keep the same document.
  await page.evaluate(() => { location.hash = '#matrix'; });
  await expect(detail).toHaveCount(0);
  await expect(name).toBeFocused();
  await expect(page.locator('.app-shell')).toHaveAttribute('inert','');
  await page.keyboard.press('Escape');
  await expect(drawer).toHaveCount(0);
  await expect(page.locator('.app-shell')).not.toHaveAttribute('inert','');
  expect(await page.evaluate(() => document.body.style.overflow)).toBe('');
});
