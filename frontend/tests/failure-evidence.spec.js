import { expect, test } from '@playwright/test';

const runId = 'a'.repeat(32);
const previousId = 'b'.repeat(32);

test('failure evidence and original logs stay usable while AI is offline', async ({ page }) => {
  const content = '任务开始\nModuleNotFoundError: No module named example\n';
  const marker = Buffer.byteLength('任务开始\n');
  const size = Buffer.byteLength(content);
  await page.route('**/api/taskinfo/run?**', route => {
    const start = Number(new URL(route.request().url()).searchParams.get('offset')) === marker ? marker : 0;
    return route.fulfill({ json: {
    code:20000,
    data:{
      record:{ run_id:runId, pid:'evidence-test', task_name:'受控异常', status:'failed',
        reason:'Process exited with code 1.', code_version:{task_release:'version-one'} },
      failure_evidence:{ category:'依赖错误线索', reason:'Process exited with code 1.',
        log_clue:'ModuleNotFoundError: No module named example', next_check:'核对当前任务版本的依赖清单和运行环境。',
        log_available:true, log_offset:marker, previous_success:{run_id:previousId,end_time:'2026-12-08 09:00:00'} },
      content:Buffer.from(content).subarray(start).toString(), start_offset:start, next_offset:size, log_size:size,
      log_unavailable:false, has_more:false,
    },
  } });
  });
  let submissions = 0;
  await page.route(/\/api\/ai\/status(?:\?|$)/, route => route.fulfill({json:{code:20000,data:{status:'unavailable',retry_after:30}}}));
  await page.route('**/api/ai/result', route => route.fulfill({json:{code:20000,data:{
    status:'done', answer:'已有的 AI 诊断。', highlights:[{start:marker,end:size - 1}],
  }}}));
  await page.route('**/api/ai/jobs', route => {
    submissions++;
    return route.fulfill({status:503,json:{code:50000,message:'模型暂不可用。'}});
  });
  await page.goto(`/#matrix?tab=logs&run=${runId}`);
  await page.getByLabel('用户名').fill('admin');
  await page.getByLabel('密码').fill('browser-test-password');
  await page.getByRole('button', {name:'登录',exact:true}).click();

  const dialog = page.getByRole('dialog',{name:'本次执行：受控异常'});
  const card = dialog.getByRole('region',{name:'故障证据'});
  await expect(card).toContainText('依赖错误线索');
  await expect(card).toContainText('ModuleNotFoundError');
  await expect(card.getByRole('link',{name:'2026-12-08 09:00:00'})).toHaveAttribute('href', new RegExp(`run=${previousId}`));
  const diagnosis = dialog.locator('.execution-diagnosis');
  await expect(diagnosis.locator('.ai-answer')).toHaveText('已有的 AI 诊断。');
  await expect(diagnosis).toBeHidden();
  await expect(dialog.locator('.execution-comparison')).not.toHaveClass(/has-diagnosis/);
  await expect(dialog.locator('.log-highlight')).toHaveCount(0);
  const jump = page.waitForRequest(request => request.url().includes('/api/taskinfo/run?') && new URL(request.url()).searchParams.get('offset') === String(marker));
  await card.getByRole('button',{name:'定位日志',exact:true}).click();
  await jump;
  const log = dialog.locator('.execution-output');
  await expect(log).toBeFocused();
  await expect(log).toHaveText('ModuleNotFoundError: No module named example');
  expect(submissions).toBe(0);
  await expect(dialog.getByRole('link',{name:'下载保留日志'})).toHaveCount(0);
});
