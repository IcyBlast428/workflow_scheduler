import { expect, test } from '@playwright/test';

const pid = 'trial_report', version = 'a'.repeat(32), other = 'b'.repeat(32), runId = 'c'.repeat(32);
const task = { pid, task_name: '核对任务', revision: 1, active_version: '' };
const versions = [version, other].map((id, index) => ({
  version: id, actor: index ? 'previous-owner' : 'owner', status: 'ready',
  main_file: 'main.py', manifest: [{ path: 'main.py' }], created_at: '2026-12-10 09:00:00',
}));

async function open(page, entry = 'main.py', evidence = { passed: false }) {
  const state = { writes: [], requests: [], run: null, reads: [], evidence };
  await page.route('**/api/**', async route => {
    const req = route.request(), { pathname, searchParams } = new URL(req.url());
    const reply = data => route.fulfill({ json: { code: 20000, data } });
    const fail = () => route.fulfill({ status: 503, json: { code: 50300, message: '服务暂不可用' } });
    if (pathname === '/api/user/info') return reply({ name: 'owner', roles: ['admin'], csrf_token: 'ui-test-token' });
    if (pathname === '/api/user/ready') return reply({ ready: true });
    if (pathname === '/api/user/health') return reply({ status: 'ok' });
    if (pathname === '/api/taskinfo/detail') return reply({ ...task, permissions: ['publish'], runs: [], versions: [] });
    if (pathname === '/api/taskinfo/packages') return reply({ task, versions });
    if (pathname === '/api/taskinfo/packages/preview') return reply({
      release: versions.find(row => row.version === searchParams.get('version')),
      against_version: '', current_revision: 1, changes: [],
      preflight: { entry, entry_present: true, environment_ready: true, active_instances: 0 },
      gates: { environment: 'test', window_open: true, require_trial: true, trial: state.evidence, trial_entry:entry },
    });
    if (pathname === '/api/admin/operational/policy/task') return reply({ parameters: {}, declared_connections: [], test_connections: {} });
    if (pathname === '/api/admin/operational/requests') {
      if (req.method() === 'POST') {
        const body = req.postDataJSON();
        state.writes.push(body);
        state.request = {
          id: body.request_id, kind: body.kind, pid: searchParams.get('pid'), status: 'pending',
          context: JSON.stringify({ ...body.context, parameters: { key: 'PRIVATE_PARAMETER' } }),
          created_at: '2026-12-10 09:01:00', expires_at: '2026-12-10 09:06:00',
        };
        state.requests = [state.request];
        if (state.lostReceipt) return fail();
        return reply({ id: body.request_id });
      }
      if (state.failRead) return fail();
      return reply(state.requests);
    }
    if (pathname === '/api/taskinfo/runs') return reply(state.run ? [state.run] : []);
    if (pathname === '/api/taskinfo/run') {
      state.reads.push(searchParams.get('run_id'));
      await state.gate;
      return reply({ record: state.run, content: 'TRIAL_OUTPUT', log_size: 12, next_offset: 12, has_more: false });
    }
    return reply({});
  });
  await page.goto('/#matrix?pid=' + pid + '&detail=history');
  const dialog = page.locator('.task-workbench');
  await dialog.locator('.version-list li').filter({hasText:version.slice(0,12)}).getByRole('button',{name:'查看版本'}).click();
  const panel = dialog.getByRole('region', { name: '候选版本试运行' });
  const submit = panel.getByRole('button', { name: '使用测试连接试运行此版本' });
  const refresh = panel.getByRole('button', { name: '刷新试运行状态' });
  await expect(submit).toBeEnabled();
  const start = async () => {
    await submit.click();
    await page.locator('.confirm-modal').getByRole('button', { name: '提交试运行' }).click();
  };
  const dispatch = status => {
    Object.assign(state.request, { status: 'accepted', run_id: runId });
    state.run = { pid, run_id: runId, request_id: state.request.id, status, source: 'trial', requested_version: version,
      created_at: '2026-12-10 09:02:00', task_name: task.task_name };
  };
  return { state, dialog, panel, submit, refresh, start, dispatch };
}

test('首次发布前核验版本、请求与实际执行，等待不冒充成功，刷新检查后查看日志', async ({ page }) => {
  const { state, dialog, panel, submit, refresh, start, dispatch } = await open(page);
  await expect(panel).toContainText('首次发布前可试运行');
  await start();
  await expect(panel).toContainText('待派发');
  await expect(submit).toBeDisabled();
  expect(state.writes[0]).toMatchObject({ kind: 'trial', context: { version } });
  await expect(panel).toContainText(state.request.id);
  state.requests.unshift({ ...state.request, id: 'unrelated', status: 'accepted', run_id: 'd'.repeat(32) });
  dispatch('running');
  await refresh.click();
  await expect(panel).toContainText('执行中');
  expect(state.reads).toEqual([runId]);
  await expect(panel).not.toContainText('PRIVATE_PARAMETER');
  state.run.status = 'success';
  state.evidence = { passed: true, run_id: runId };
  await dialog.getByRole('button', { name: '刷新发布检查' }).click();
  await expect(panel).toContainText('试运行成功');
  await expect(panel).toContainText('发布检查已识别该记录');
  await panel.getByRole('button', { name: '查看试运行日志' }).click();
  await expect(page).toHaveURL(new RegExp('detailRun=' + runId));
  await expect(dialog).toContainText('TRIAL_OUTPUT');
  expect(state.writes).toHaveLength(1);
});

test('显示调度覆盖入口和留存凭据，确认框只提交当前看到的试运行入口', async ({ page }) => {
  const { state, dialog, panel, submit } = await open(page, 'jobs/daily.py', {passed:true, run_id:runId});
  await expect(panel).toContainText('已有成功试运行');
  await expect(panel).toContainText(runId);
  await expect(dialog).toContainText('调度配置覆盖了版本默认入口 main.py');
  await submit.click();
  const confirm = page.locator('.confirm-modal');
  await expect(confirm).toContainText('生效入口和试运行入口 jobs/daily.py');
  await confirm.getByRole('button', { name:'提交试运行' }).click();
  await expect(panel).toContainText('待派发');
  expect(state.writes[0].expected_entry).toBe('jobs/daily.py');
});

test('已收到回执但列表还未更新时，不允许重复试运行', async ({ page }) => {
  const { state, start, panel, submit, refresh } = await open(page);
  await start();
  await expect(panel).toContainText('待派发');
  state.requests = [];
  await refresh.click();
  await expect(panel).toContainText('请求已保存');
  await expect(submit).toBeDisabled();
  expect(state.writes).toHaveLength(1);
});

test('通过列表核实丢失的回执后，下一次手动试运行使用新的请求编号', async ({ page }) => {
  const { state, start, panel, refresh, dispatch } = await open(page);
  state.lostReceipt = true;
  await start();
  await expect(panel).toContainText('提交结果未确认');
  dispatch('failed');
  await refresh.click();
  await expect(panel).toContainText('脚本失败');
  state.lostReceipt = false;
  await start();
  await expect(panel).toContainText('待派发');
  expect(state.writes).toHaveLength(2);
  expect(state.writes[0].request_id).not.toBe(state.writes[1].request_id);
});

test('回执丢失及刷新失败时不重发，错版记录不提供日志，手机可核实失败结果', async ({ page }) => {
  const { state, panel, refresh, start, dispatch } = await open(page);
  state.lostReceipt = true;
  await start();
  await expect(panel).toContainText('提交结果未确认');
  state.failRead = true;
  await refresh.click();
  await expect(panel).toContainText('读取失败');
  state.failRead = false;
  dispatch('failed');
  state.run.requested_version = other;
  await refresh.click();
  await expect(panel).toContainText('执行记录与当前试运行不匹配');
  await expect(panel.getByText('查看试运行日志')).toHaveCount(0);
  state.run.requested_version = version;
  state.run.reason = 'Process exited with code 1.';
  await refresh.click();
  await expect(panel).toContainText('脚本失败');
  await expect(panel).toContainText(state.run.reason);
  await page.setViewportSize({ width: 390, height: 900 });
  await panel.evaluate(node => node.scrollIntoView({ block: 'center' }));
  expect(await panel.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
  await page.screenshot({ path: 'test-results/trial-feedback.png' });
  await panel.getByRole('button', { name: '查看设置与请求' }).click();
  await expect(page.locator('summary').filter({ hasText: '试运行设置与执行请求' })).toBeFocused();
  expect(state.writes).toHaveLength(1);
});

test('切到另一版本后忽略旧试运行的迟到结果', async ({ page }) => {
  const { state, dialog, panel, refresh, start, dispatch } = await open(page);
  await start();
  await expect(panel).toContainText('待派发');
  dispatch('success');
  let release;
  state.gate = new Promise(resolve => { release = resolve; });
  const response = page.waitForResponse(r => r.url().includes('/api/taskinfo/run?'));
  await refresh.click();
  await expect.poll(() => state.reads.length).toBe(1);
  await dialog.getByRole('button', {name:'返回版本列表'}).click();
  await dialog.locator('.version-list li').filter({ hasText: 'previous-owner' })
    .getByRole('button', { name: '查看版本', exact: true }).click();
  await expect(panel).toContainText(other);
  release();
  await (await response).finished();
  await expect(panel).toContainText('暂无匹配请求');
  await expect(panel).not.toContainText(runId);
  expect(state.writes).toHaveLength(1);
});
