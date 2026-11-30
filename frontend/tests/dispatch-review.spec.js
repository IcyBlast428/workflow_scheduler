import {test, expect} from '@playwright/test';

test('administrator can check an uncertain dispatch and record its disposition', async ({page}) => {
  const id = 'schedule_uncertain';
  let status = 'unknown';
  await page.route('**/api/admin/operational/dispatch?*', route => route.fulfill({json:{
    code:20000, status:'success', data:{counts:{}, total:1, page:1, page_size:25,
      items:[{id, pid:'demo', task_name:'月报', status, kind:'scheduled'}]},
  }}));
  await page.route('**/api/admin/operational/dispatch/reconcile', async route => {
    const form = route.request().postDataJSON();
    expect(form.id).toBe(id);
    if (form.action === 'close') {
      expect(form.note).toBe('业务数据已核实');
      status = 'reviewed';
    }
    await route.fulfill({json:{code:20000,status:'success',data:{status,message:status === 'unknown' ? '未找到匹配' : '已保存核对说明'}}});
  });
  await page.goto('/#queue');
  await page.getByLabel('用户名',{exact:true}).fill('admin');
  await page.getByLabel('密码',{exact:true}).fill('browser-test-password');
  await page.getByRole('button',{name:'登录',exact:true}).click();
  await page.getByRole('button',{name:'核对执行',exact:true}).click();
  await page.getByRole('button',{name:'匹配执行记录'}).click();
  const form = page.getByRole('form',{name:'核对派发请求'});
  await expect(form).toContainText('未找到匹配');
  await form.locator('summary').click();
  await expect(form.getByRole('button',{name:'人工结案'})).toBeDisabled();
  await form.getByLabel('处理说明').fill('业务数据已核实');
  await form.getByRole('button',{name:'人工结案'}).click();
  await page.locator('.confirm-modal').getByRole('button',{name:'保存并结案'}).click();
  await expect(page.locator('.queue-table')).toContainText('已人工结案');
  await expect(form).toHaveCount(0);
});
