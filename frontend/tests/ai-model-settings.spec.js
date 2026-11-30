import { test, expect } from '@playwright/test';

async function openSettings(page) {
  await page.goto('/admin/#admin?section=ai-models');
  await page.getByLabel('用户名', {exact:true}).fill('admin');
  await page.getByLabel('密码', {exact:true}).fill('browser-test-password');
  await page.getByRole('button', {name:'登录', exact:true}).click();
  return page.getByRole('region', {name:'AI 模型接入'});
}

test('管理员可在模型离线时添加、切换和保存连接', async ({page}) => {
  const local = {id:'local-qwen', name:'本机 35B', base_url:'http://127.0.0.1:8080/v1',
    model:'qwen3.6-35b-a3b', timeout:120, disable_thinking:true, api_key_set:true};
  let published = {revision:3, enabled:false, active_id:local.id, profiles:[local]};
  let posted;
  await page.route('**/api/admin/ai-config', route => {
    if (route.request().method() === 'POST') {
      posted = route.request().postDataJSON();
      published = {...posted, revision:4, profiles:posted.profiles.map(({api_key, clear_key, ...p}) =>
        ({...p, api_key_set:Boolean(api_key || p.api_key_set)}))};
    }
    return route.fulfill({json:{code:20000, data:published}});
  });
  await page.route('**/api/admin/ai-config/test', route =>
    route.fulfill({status:503, json:{code:100, message:'无法连接模型服务'}}));
  await page.route('**/api/admin/ai-config/context?*', route =>
    route.fulfill({status:503, json:{code:100, message:'无法连接模型服务'}}));
  const settings = await openSettings(page);
  const context = settings.getByRole('group', {name:'模型上下文窗口'});
  await expect(context).toContainText('暂时无法读取');
  await expect(settings.getByLabel('API 密钥（可选）')).toHaveValue('');
  await settings.getByRole('button', {name:'添加模型'}).click();
  await expect(context).toContainText('测试模型连接后显示');
  await settings.getByLabel('显示名称').fill('分析机 27B');
  await settings.getByLabel('模型 ID').fill('qwen-27b');
  await settings.getByLabel('API 根地址').fill('http://inference.test:8080/v1');
  await settings.getByLabel('审阅上下文上限（tokens）').fill('8192');
  await settings.getByLabel('当前模型').selectOption({label:'分析机 27B'});
  await settings.getByLabel('启用 AI 分析').check();
  await settings.getByLabel('后台预分析已发布的任务').check();
  await settings.getByRole('button', {name:'测试模型连接'}).click();
  await expect(settings.getByRole('alert')).toContainText('无法连接模型服务');
  await settings.getByRole('button', {name:'保存配置'}).click();
  await expect(settings.getByRole('status')).toContainText('已保存');
  expect(posted.enabled).toBe(true);
  expect(posted.precompute).toBe(true);
  expect(posted.profiles.find(p => p.id === posted.active_id).model).toBe('qwen-27b');
  expect(posted.profiles.find(p => p.id === posted.active_id).context_limit).toBe(8192);
  expect(posted.profiles[0].api_key).toBe('');
  await expect(settings.getByRole('button', {name:'保存配置'})).toBeDisabled();
});

test('上下文随编辑的模型更新，并忽略先前连接的延迟响应', async ({page}) => {
  const local = {id:'local', name:'本机 35B', model:'qwen-35b', base_url:'http://local.test/v1',
    timeout:120, disable_thinking:true, api_key_set:false};
  const remote = {...local, id:'remote', name:'分析机 27B', model:'qwen-27b', base_url:'http://remote.test/v1'};
  await page.route('**/api/admin/ai-config', route => route.fulfill({json:{code:20000,
    data:{revision:3, enabled:true, active_id:local.id, profiles:[local, remote]}}}));
  let finishRemote;
  let configChanged = false;
  const remotePending = new Promise(resolve => { finishRemote = resolve; });
  await page.route('**/api/admin/ai-config/context?*', async route => {
    const params = new URL(route.request().url()).searchParams;
    expect(params.get('revision')).toBe('3');
    if (configChanged) return route.fulfill({status:409, json:{code:100, message:'配置已更新'}});
    const isLocal = params.get('profile_id') === local.id;
    if (!isLocal) await remotePending;
    await route.fulfill({json:{code:20000, data:{model:isLocal ? local.model : remote.model,
      context_window:isLocal ? 8192 : 32768}}});
  });
  await page.route('**/api/admin/ai-config/test', route => {
    const {profile} = route.request().postDataJSON();
    return route.fulfill({json:{code:20000, data:{model:profile.model,
      context_window:profile.model === 'draft' ? 16384 : null}}});
  });
  const settings = await openSettings(page);
  await page.route('**/api/admin/ai-config/metrics', route => route.fulfill({json:{code:20000,
    data:{limit:256,groups:[{profile:'local',model:'qwen-35b',kind:'optimization',completed:2,failed:1,
      queue_ms:500,total_ms:12500,coverage_pct:75}]}}}));
  await settings.getByText('分析耗时与源码覆盖率', {exact:true}).click();
  const statsRow = settings.getByRole('row').filter({hasText:'qwen-35b'});
  await expect(statsRow).toContainText('代码优化');
  await expect(statsRow).toContainText('12.5 秒');
  await expect(statsRow).toContainText('75%');
  const context = settings.getByRole('group', {name:'模型上下文窗口'});
  await expect(context).toContainText('8,192 tokens');
  await expect(context).toContainText('输入和输出');

  const remoteQuery = page.waitForRequest(/ai-config\/context\?profile_id=remote/);
  await settings.getByLabel('编辑配置').selectOption(remote.id);
  await remoteQuery;
  await expect(context).toContainText('正在读取');
  await settings.getByLabel('模型 ID').fill('draft');
  await expect(context).toContainText('测试模型连接后显示');
  await settings.getByRole('button', {name:'测试模型连接'}).click();
  await expect(context).toContainText('16,384 tokens');
  const delivered = page.waitForResponse(/ai-config\/context\?profile_id=remote/);
  finishRemote();
  await (await delivered).finished();
  await expect(context).toContainText('16,384 tokens');

  await settings.getByLabel('模型 ID').fill('without-metadata');
  await expect(context).toContainText('测试模型连接后显示');
  await settings.getByRole('button', {name:'测试模型连接'}).click();
  await expect(context).toContainText('服务未报告窗口大小');
  await expect(settings.getByRole('status')).toContainText('连接成功');
  await settings.getByLabel('编辑配置').selectOption(local.id);
  await expect(context).toContainText('8,192 tokens');
  await settings.getByLabel('API 根地址').fill('http://changed.test/v1');
  await expect(context).toContainText('测试模型连接后显示');
  configChanged = true;
  await settings.getByLabel('API 根地址').fill(local.base_url);
  await expect(context).toContainText('配置已更新，请重新加载');
});
