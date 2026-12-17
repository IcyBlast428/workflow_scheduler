import { createServer } from 'node:http';
import { once } from 'node:events';
import { test, expect } from '@playwright/test';

const pid = 'acceptance__outputs';
const model = 'fixture-lan-model';

function modelServer(onGenerate) {
  return createServer((request, response) => {
    response.setHeader('Content-Type', 'application/json');
    if (request.url === '/v1/models') {
      response.end(JSON.stringify({ data: [{ id: model, context_length: 8192 }] }));
    } else if (request.url === '/v1/chat/completions') {
      onGenerate();
      let body = '';
      request.setEncoding('utf8');
      request.on('data', chunk => { body += chunk; });
      request.on('end', () => {
        const prompt = JSON.parse(body).messages.at(-1).content;
        const sources = prompt.startsWith('{') ? JSON.parse(prompt).sources ?? [] : [];
        const sourceLine = sources.flatMap(source => source.text.split('\n'))
          .find(line => /^\s*\[L\d+\].*RuntimeError: Choose src\/report_job\/main\.py/.test(line));
        const marker = sourceLine?.match(/\[(L\d+)\]/)?.[1];
        const content = marker ? `模型已正常生成。\n〔重点日志: ${marker}〕` : '模型已正常生成。';
        response.end(JSON.stringify({ choices: [{ finish_reason: 'stop', message: { content } }],
          usage: { prompt_tokens: 30, completion_tokens: 8 } }));
      });
    } else {
      response.statusCode = 404;
      response.end('{}');
    }
  });
}

async function listen(server, port = 0) {
  server.listen(port, '127.0.0.1');
  await once(server, 'listening');
  return server.address().port;
}

async function stop(server) {
  if (server.listening) await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
}

async function data(response) {
  const body = await response.json();
  expect(response.ok(), JSON.stringify(body)).toBe(true);
  expect(body.code, body.message).toBe(20000);
  return body.data;
}

test('AI recovers without blocking execution and automatically diagnoses a failed run', { tag: '@isolated' }, async ({ request, page }) => {
  test.setTimeout(85000);
  let generations = 0;
  const server = modelServer(() => { generations++; });
  try {
    const port = await listen(server);
    const identity = await data(await request.post('/api/user/login', { data: {
      username: 'admin', password: 'browser-test-password',
    } }));
    const headers = { 'X-CSRF-Token': identity.csrf_token };
    const post = (url, body) => request.post(url, { headers, data: body });
    const current = await data(await request.get('/api/admin/ai-config'));
    let selected = await data(await post('/api/admin/ai-config', {
      ...current, enabled: true, precompute: false, active_id: 'outage-fixture',
      profiles: [{ id: 'outage-fixture', name: '隔离测试模型', model, base_url: `http://127.0.0.1:${port}/v1`,
        timeout: 5, disable_thinking: false }],
    }));
    const status = () => request.get('/api/ai/status').then(data);
    async function waitJob(id, expected) {
      let job;
      await expect.poll(async () => {
        job = await data(await request.get('/api/ai/job', { params: { id } }));
        return job.status;
      }, { timeout: 10000 }).toBe(expected);
      return job;
    }
    const start = body => post('/api/ai/jobs', body).then(data);
    const firstQuestion = { kind: 'docs', question: '中断验收：任务输出文件在哪里查看？' };
    const first = await start(firstQuestion);
    expect(await waitJob(first.id, 'done')).toMatchObject({ answer: '模型已正常生成。' });

    await stop(server);
    const outage = await start({ kind: 'docs', question: '中断期间：补跑记录在哪里查看？' });
    expect((await waitJob(outage.id, 'failed')).message).toMatch(/模型服务|模型暂不可用/);
    expect(await status()).toMatchObject({ status: 'unavailable' });
    const duringOutage = await data(await request.get('/api/user/ready'));
    expect(duringOutage).toMatchObject({ ready: true, scheduler: true, database: true });
    const cached = await data(await post('/api/ai/result', firstQuestion));
    expect(cached).toMatchObject({ id: first.id, status: 'done', answer: '模型已正常生成。' });

    const config = await data(await request.get('/api/taskinfo/schedule', { params: { pid } }));
    const localDate = new Date(Date.now() + 8 * 3600000 + 6500).toISOString().slice(0, 19).replace('T', ' ');
    const schedule = await data(await request.put('/api/taskinfo/schedule', { headers, data: {
      pid, version: config.version ?? config.form.version, schedule_type: 'once_at', run_datetime: localDate,
      main_file: 'src/report_job/main.py', enabled: true,
    } }));
    expect(schedule.application.status).toBe('applied');
    const successfulRun = async (source, excluded = '') => {
      let completed;
      await expect.poll(async () => {
        const runs = await data(await request.get('/api/taskinfo/runs', { params: { pid } }));
        completed = runs.find(run => run.source === source && run.status === 'success' && run.run_id !== excluded);
        return Boolean(completed);
      }, { timeout: 25000 }).toBe(true);
      return completed;
    };
    const scheduled = await successfulRun('scheduled');
    await data(await post(`/api/taskinfo/call_task?pid=${pid}`, {}));
    const manual = await successfulRun('manual', scheduled.run_id);
    expect(manual.run_id).not.toBe(scheduled.run_id);
    for (const run of [scheduled, manual]) {
      const params = { run_id: run.run_id };
      const details = await data(await request.get('/api/taskinfo/run', { params: { ...params, offset: 'tail' } }));
      expect(details.content).toContain('ARTIFACT_RUN_OK');
      const artifact = await request.get('/api/taskinfo/artifact-download', { params: { ...params, file: 'reports/result.csv' } });
      expect(artifact.ok()).toBe(true);
      expect(await artifact.text()).toContain('"a,b",42');
    }
    expect(server.listening).toBe(false);

    const currentSchedule = await data(await request.get('/api/taskinfo/schedule', { params: { pid } }));
    await data(await request.put('/api/taskinfo/schedule', { headers, data: {
      pid, version: currentSchedule.version ?? currentSchedule.form.version,
      schedule_type: 'every_hour', main_file: 'main.py', enabled: false,
    } }));
    const failedRun = await data(await post(`/api/taskinfo/call_task?pid=${pid}`, {}));
    const params = { run_id: failedRun.run_id, offset: 'tail' };
    await expect.poll(async () => {
      const result = await data(await request.get('/api/taskinfo/run', { params }));
      return result.record.status;
    }).toBe('failed');

    const trace = await data(await request.get('/api/taskinfo/run-frames', { params }));
    expect(trace.at(-1)).toMatchObject({ file: 'main.py', line: 1 });
    await page.goto(`/#matrix?run=${failedRun.run_id}&tab=logs`);
    await page.getByLabel('用户名').fill('browser-viewer');
    await page.getByLabel('密码').fill('browser-test-password');
    await page.getByRole('button', { name: '登录', exact: true }).click();
    const execution = page.getByRole('dialog', { name: /本次执行/ });
    await expect(execution.getByRole('region', { name: '故障证据' })).toContainText('Choose src/report_job/main.py');
    const visibleFrames = await page.evaluate(async run =>
      (await (await fetch('/api/taskinfo/run-frames?run_id=' + run)).json()).data, failedRun.run_id);
    expect(visibleFrames).toEqual([]);
    const log = execution.locator('.execution-output');
    const diagnosis = execution.locator('.execution-diagnosis');
    await expect(log).toContainText('RuntimeError: Choose src/report_job/main.py');
    await expect(diagnosis).toBeHidden();
    await expect(log.locator('.log-highlight')).toHaveCount(0);

    await listen(server, port);
    const probe = await data(await post('/api/admin/ai-config/generation-test', {
      profile_id: selected.active_id, revision: selected.revision,
    }));
    expect((await waitJob(probe.id, 'done')).generation).toMatchObject({ ok: true, finish_reason: 'stop' });
    expect(await status()).toMatchObject({ status: 'ready' });
    const recovered = await start({ kind: 'docs', question: '恢复验收：如何读取已完成执行的日志？' });
    expect(await waitJob(recovered.id, 'done')).toMatchObject({ answer: '模型已正常生成。' });

    // An administrator can diagnose against the original release. A viewer
    // must receive a separate log-only diagnosis even for the same execution.
    const joint = await start({ kind: 'failure', run_id: failedRun.run_id });
    const report = await waitJob(joint.id, 'done');
    expect(report.diagnosis).toMatchObject({ with_code: true, reused: false });
    expect(report.diagnosis.rerun_check).toContain('核对');
    const retry = {kind:'failure', run_id:failedRun.run_id, reanalyze:true};
    const fresh = await waitJob((await start(retry)).id, 'done');
    expect(fresh.id).not.toBe(report.id);
    expect(fresh.previous.id).toBe(report.id);
    expect((await post('/api/ai/result', retry)).status()).toBe(400);
    expect((await post('/api/ai/jobs', {...retry, reanalyze:'true'})).status()).toBe(400);
    selected = await data(await post('/api/admin/ai-config', {
      ...selected, profiles:selected.profiles.map(p => ({...p, failure_prompt:'只给出根因与第一步。'})),
    }));
    const changed = await waitJob((await start(retry)).id, 'done');
    expect(changed.previous.id).toBe(fresh.id);
    expect(changed.previous.timing).toEqual(fresh.timing);
    expect(changed.diagnosis.prompt_id).not.toBe(fresh.diagnosis.prompt_id);
    expect(changed.previous.previous).toBeUndefined();
    const savedComparison = await data(await post('/api/ai/result', {kind:'failure',run_id:failedRun.run_id}));
    expect(savedComparison.id).toBe(changed.id);
    expect(savedComparison.previous.id).toBe(fresh.id);
    const beforeDiagnosis = generations;
    await page.reload();
    await expect(execution.locator('.ai-answer')).toHaveText('模型已正常生成。');
    await expect(diagnosis).toContainText('仅依据执行记录和可用日志');
    await expect(log.locator('.log-highlight')).toHaveText('RuntimeError: Choose src/report_job/main.py');
    await expect(execution.getByRole('button', { name: /再执行一次|按历史参数重跑/ })).toHaveCount(0);
    expect(generations).toBe(beforeDiagnosis + 1);
    await page.reload();
    await expect(log.locator('.log-highlight')).toHaveText('RuntimeError: Choose src/report_job/main.py');
    expect(generations).toBe(beforeDiagnosis + 1);

    await stop(server);
    // A cached diagnosis must not keep the comparison open after the model silently disconnects.
    await expect.poll(async () => {
      const connection = await data(await request.get('/api/ai/status', { params: { verify: 1 } }));
      return connection.status;
    }, { timeout: 16000 }).toBe('unavailable');
    expect(await status()).toMatchObject({ status: 'ready' });
    await expect(diagnosis).toBeHidden({ timeout: 26000 });
    await expect(log).toContainText('RuntimeError: Choose src/report_job/main.py');
    await expect(log.locator('.log-highlight')).toHaveCount(0);

    await data(await post('/api/admin/ai-config', { ...selected, enabled: false }));
    expect(await status()).toMatchObject({ status: 'disabled' });
    expect(await data(await post('/api/ai/result', firstQuestion))).toMatchObject({ id: first.id, status: 'done' });
    await page.reload();
    await expect(log).toContainText('RuntimeError: Choose src/report_job/main.py');
    await expect(diagnosis).toBeHidden();
    await expect(log.locator('.log-highlight')).toHaveCount(0);
    expect(generations).toBe(beforeDiagnosis + 1);
  } finally {
    await stop(server);
  }
});

test('a failed refresh keeps the previous report visible and pauses new generation', async ({ page }) => {
  let offline = false;
  await page.route('**/api/ai/status', route => route.fulfill({ json: { code: 20000,
    data: offline ? { status: 'unavailable', retry_after: 3 } : { status: 'ready' },
  } }));
  await page.route('**/api/ai/jobs', route => offline
    ? route.fulfill({ status: 503, json: { code: 50300, message: '模型服务暂不可用。' } })
    : route.fulfill({ json: { code: 20000, data: { status: 'done', answer: '上次生成的排查步骤。' } } }));
  await page.goto('/#packages');
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button', { name: '登录', exact: true }).click();
  const question = page.getByLabel('项目文档问答');
  const ask = page.getByRole('button', { name: '询问 AI', exact: true });
  await question.fill('如何查看日志？');
  await ask.click();
  await expect(page.locator('.ai-answer')).toHaveText('上次生成的排查步骤。');
  offline = true;
  await ask.click();
  await expect(page.getByRole('alert').filter({ hasText: '模型服务暂不可用。' })).toBeVisible();
  await expect(ask).toBeDisabled();
  await expect(page.locator('.ai-answer')).toHaveText('上次生成的排查步骤。');
  await expect(page.getByRole('heading', { name: '完整项目示例' })).toBeVisible();
  offline = false;
  await expect(ask).toBeEnabled();
  await expect(page.getByRole('alert').filter({ hasText: '模型服务暂不可用。' })).toHaveCount(0);
  await expect(page.locator('.ai-answer')).toHaveText('上次生成的排查步骤。');
});

test('slow model releases its connection when a real task starts', { tag: '@isolated' }, async ({ request }) => {
  let waiting = false;
  const server = createServer((req, res) => {
    req.resume();
    waiting = true;
    res.on('close', () => { waiting = false; });
  });
  try {
    const port = await listen(server);
    const identity = await data(await request.post('/api/user/login', { data: {
      username: 'admin', password: 'browser-test-password',
    } }));
    const headers = { 'X-CSRF-Token': identity.csrf_token };
    const post = (url, body) => request.post(url, { headers, data: body }).then(data);
    const current = await data(await request.get('/api/admin/ai-config'));
    await post('/api/admin/ai-config', {
      ...current, enabled: true, precompute: false, active_id: 'slow-fixture',
      profiles: [{ id: 'slow-fixture', name: '慢速推理', model, base_url: `http://127.0.0.1:${port}/v1`,
        timeout: 60, disable_thinking: true }],
    });
    const job = await post('/api/ai/jobs', { kind:'docs', question:'如何查看任务日志？' });
    await expect.poll(() => waiting).toBe(true);
    const run = await post('/api/taskinfo/call_task?pid=acceptance__slow', {});
    await expect.poll(() => waiting, {timeout:5000}).toBe(false);
    const result = await data(await request.get('/api/ai/job', {params:{id:job.id}}));
    expect(result.message).toContain('让出资源');
    expect(await data(await request.get('/api/user/ready'))).toMatchObject({ready:true, scheduler:true});
    expect(await data(await request.get('/api/ai/status'))).toMatchObject({status:'ready'});
    await expect.poll(async () => {
      const details = await data(await request.get('/api/taskinfo/run', {params:{run_id:run.run_id,offset:'tail'}}));
      return details.record.status;
    }, {timeout:20000}).toBe('success');
  } finally {
    server.closeAllConnections();
    await stop(server);
  }
});
