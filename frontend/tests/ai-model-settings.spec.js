import { test, expect } from '@playwright/test';

async function openSettings(page) {
  await page.goto('/admin/#admin?section=ai-models');
  await page.getByLabel('用户名', {exact:true}).fill('admin');
  await page.getByLabel('密码', {exact:true}).fill('browser-test-password');
  await page.getByRole('button', {name:'登录', exact:true}).click();
  return page.getByRole('region', {name:'AI 模型接入'});
}

test('Inkling-2 识别模型别名并支持独立的快速审阅开关', async ({page}) => {
  const settings = await openSettings(page);
  await settings.getByLabel('模型 ID',{exact:true}).fill('local/Inkling-2-Mini-Q4_K_M.gguf');
  const globalSwitch = settings.getByRole('checkbox',{name:/发送关闭思考参数/});
  await globalSwitch.uncheck();
  await expect(settings.getByText(/单次思考预算/)).toBeVisible();
  const review = settings.getByRole('checkbox',{name:'Inkling-2 快速代码审阅'});
  await expect(review).toBeChecked();
  await review.uncheck();
  await settings.getByLabel('诊断模式').selectOption('inherit');
  await expect(settings.getByText(/单次思考预算/)).toHaveCount(0);
  await settings.getByLabel('模型 ID',{exact:true}).fill('Qwen3.8-27B');
  await expect(review).toHaveCount(0);
});

test('管理员可在离线时预览、修改并恢复诊断提示词', async ({page}) => {
  const settings = await openSettings(page);
  const editor = settings.getByLabel('故障诊断提示词', {exact:true});
  await expect(editor).toHaveValue(/报错位置/);
  const original = await editor.inputValue();
  const custom = '第一行说明异常类型。\n第二行写排查建议。';
  await editor.fill(custom);
  await settings.getByLabel('诊断模式').selectOption('inherit');
  await settings.getByText('预览完整系统提示词与取样范围').click();
  const preview = settings.locator('.diagnosis-settings pre');
  await expect(preview).toContainText('只读');
  await expect(preview).toContainText(custom);
  await expect(preview).toContainText('重点日志');
  const save = settings.getByRole('button', {name:'保存配置'});
  await save.click();
  await expect(settings.getByRole('status')).toContainText('已保存');
  await page.reload();
  await expect(editor).toHaveValue(custom);
  await expect(settings.getByLabel('诊断模式')).toHaveValue('inherit');
  await settings.getByRole('button', {name:'恢复默认提示词'}).click();
  await expect(editor).toHaveValue(original);
  await settings.getByLabel('诊断模式').selectOption('auto');
  await save.click();
  await expect(save).toBeDisabled();
  await page.setViewportSize({width:390,height:844});
  await expect(editor).toBeVisible();
  expect(await settings.locator('.diagnosis-settings').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
});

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
  await settings.getByLabel('推理超时（秒）').fill('600');
  await settings.getByLabel('模型 ID').fill('qwen-27b');
  await settings.getByLabel('API 根地址').fill('http://inference.test:8080/v1');
  await settings.getByLabel('审阅上下文上限（tokens）').fill('8192');
  const output = settings.getByLabel('代码审阅输出上限（tokens）', {exact:true});
  await expect(output).toHaveValue('1600');
  await output.fill('2400');
  const failure = settings.getByLabel('故障诊断输出上限（tokens）', {exact:true});
  await expect(failure).toHaveValue('2048');
  await failure.fill('3072');
  await settings.getByLabel('当前模型').selectOption({label:'分析机 27B'});
  await settings.getByLabel('启用 AI 分析').check();
  await settings.getByLabel('后台预分析已发布的任务').check();
  await settings.getByRole('button', {name:'测试模型连接'}).click();
  await expect(settings.getByRole('alert')).toContainText('无法连接模型服务');
  await settings.getByRole('button', {name:'保存配置'}).click();
  await expect(settings.getByRole('status')).toContainText('已保存');
  expect(posted.enabled).toBe(true);
  expect(posted.profiles.find(p => p.id === posted.active_id).failure_output_tokens).toBe(3072);
  expect(posted.precompute).toBe(true);
  expect(posted.profiles.find(p => p.id === posted.active_id).timeout).toBe(600);
  expect(posted.profiles.find(p => p.id === posted.active_id).model).toBe('qwen-27b');
  expect(posted.profiles.find(p => p.id === posted.active_id).context_limit).toBe(8192);
  expect(posted.profiles.find(p => p.id === posted.active_id).review_output_tokens).toBe(2400);
  expect(posted.profiles[0].api_key).toBe('');
  await expect(settings.getByRole('button', {name:'保存配置'})).toBeDisabled();
});

test('实际生成测试排队，按已保存的模型配置报告结果和用量', async ({page}) => {
  const local = {id:'lan', name:'局域网模型', model:'lan-model', base_url:'http://lan.test/v1',
    timeout:120, disable_thinking:false, api_key_set:true, review_output_tokens:1600};
  await page.route('**/api/admin/ai-config', route => route.fulfill({json:{code:20000,
    data:{revision:7, enabled:true, active_id:local.id, profiles:[local]}}}));
  await page.route('**/api/admin/ai-config/context?*', route => route.fulfill({json:{code:20000,
    data:{model:local.model, context_window:65536}}}));
  const submissions = [];
  await page.route('**/api/admin/ai-config/generation-test', route => {
    submissions.push(route.request().postDataJSON());
    return route.fulfill({status:202, json:{code:20000, data:{id:'test-job', status:'queued', position:2}}});
  });
  let finish;
  const pending = new Promise(resolve => { finish = resolve; });
  await page.route('**/api/ai/job?*', async route => {
    await pending;
    const success = submissions.length === 1;
    return route.fulfill({json:{code:20000, data:{id:'test-job', status:success ? 'done' : 'failed',
      timing:{queue_ms:300, total_ms:1800}, generation:{ok:success, finish_reason:success ? 'stop' : 'length',
        max_tokens:600, prompt_tokens:32, completion_tokens:success ? 45 : 600, reasoning_tokens:success ? null : 600,
        visible_chars:success ? 9 : 0, message:success ? '' : '测试回答达到输出上限。'}}}});
  });
  const settings = await openSettings(page);
  const run = settings.getByRole('button', {name:'测试实际生成', exact:true});
  const output = settings.getByLabel('代码审阅输出上限（tokens）', {exact:true});
  await output.fill('2400');
  await expect(run).toBeDisabled();
  await output.fill('1600');
  await expect(run).toBeEnabled();
  await run.click();
  await expect(settings.getByRole('status')).toContainText('生成测试已排队，队列位置 2');
  await expect(run).toBeDisabled();
  finish();
  const result = settings.getByRole('group', {name:'实际生成结果'});
  await expect(result).toContainText('实际生成成功');
  await expect(result).toContainText(/思考\s*未报告/);
  await expect(result).toContainText('1.8 秒');
  expect(submissions).toEqual([{revision:7, profile_id:local.id}]);

  await run.click();
  await expect(result.getByRole('alert')).toContainText('测试回答达到输出上限');
  await expect(result).toContainText(/思考\s*600 tokens/);
  expect(submissions).toHaveLength(2);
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
