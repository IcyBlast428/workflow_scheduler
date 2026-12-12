import {test, expect} from '@playwright/test';

const ok = data => ({json:{code:20000, data}});
const fail = (status, message) => ({status, json:{code:50000, message}});
const policy = (revision=1) => ok({
  policy:{revision, success_excerpt_kib:revision+1, failure_excerpt_kib:8, archive_enabled:false,
    online_days:90, archive_batch_size:100, archive_batches_per_cycle:2, archive_budget_seconds:5, receipt_days:0},
  status:{}, capacity:null, receipt_retirement:{},
});

async function openStorage(page, handlers) {
  // Never forward a storage read or mutation to the backing fixture.
  await page.route(/\/api\/admin\/(?:operational\/(?:log-storage|history-storage|cleanup)|storage)(?:\?|$)/, route => {
    const request = route.request();
    const key = new URL(request.url()).pathname.split('/').pop();
    const handle = handlers[key];
    if (handle) return route.fulfill(handle(request));
    if (key === 'history-storage' && request.method() === 'GET') return route.fulfill(policy());
    return route.abort();
  });
  await page.goto('/#admin?section=storage');
  await page.getByLabel('用户名', {exact:true}).fill('admin');
  await page.getByLabel('密码', {exact:true}).fill('browser-test-password');
  await page.getByRole('button', {name:'登录', exact:true}).click();
  await expect(page.locator('.log-storage')).toBeVisible();
}

test('expired or submitted log previews cannot be replayed', async ({page}) => {
  const writes = [], confirm = '清理 1 条执行日志';
  let previews = 0;
  await page.clock.install();
  await openStorage(page, {
    'log-storage': request => {
      if (request.method() === 'POST') {
        writes.push(request.postDataJSON());
        return fail(503, '暂时无法确认清理结果。');
      }
      return ok({count:1, days:90, cutoff:'2026-01-01 00:00:00', bytes:1048576, missing:0,
        inspected:1, skipped:0, confirm, token:'preview-' + ++previews, automatic_retention_days:90});
    },
  });
  const pane = page.locator('.log-storage');
  const preview = pane.getByRole('button', {name:'预览日志清理'});
  const input = pane.getByLabel('日志清理确认文字');
  await preview.click();
  await input.fill(confirm);
  await page.clock.fastForward(601000);
  await expect(pane.getByRole('alert')).toContainText('已过期');
  await expect(input).toHaveCount(0);
  await preview.click();
  await expect(input).toHaveValue('');
  await input.fill(confirm);
  await pane.getByRole('button', {name:'清理本批执行日志'}).click();
  await expect(pane.getByRole('alert')).toContainText('核对清理结果后重新预览');
  await expect(input).toHaveCount(0);
  expect(writes).toEqual([{token:'preview-2', confirm}]);
});

test('100 scanned versions paginate and filter locally without narrowing scan totals or overflowing at 390px', async ({page}) => {
  const versions = Array.from({length:100}, (_, i) => ({
    pid:'task_' + String(i).padStart(3, '0'),
    name:i === 99 ? '月末对账' + 'LongTaskName'.repeat(7) : '每日核对 ' + i,
    version:'a'.repeat(60) + String(i).padStart(4, '0'),
    bytes:1048576, complete:i !== 99, trash:i === 99,
    protected:[i === 99 ? '容量未完整扫描' : '最近保留版本'],
  }));
  let requests = 0;
  await openStorage(page, {
    storage:() => {
      requests++;
      return ok({versions, bytes:104857600, trash_bytes:1048576, candidate_bytes:0, truncated:true});
    },
  });
  const pane = page.locator('.version-storage');
  await pane.getByRole('button', {name:'检查版本占用'}).click();
  const rows = pane.locator('.storage-table tbody tr');
  const pager = pane.getByRole('navigation', {name:'版本占用分页'});
  const search = pane.getByLabel('搜索版本占用');
  await expect(rows).toHaveCount(10);
  await expect(pager).toContainText('1–10 / 100');
  await pager.getByLabel('版本占用分页页码').selectOption('10');
  await expect(rows.last()).toContainText('task_099');
  await search.fill('TASK_001');
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('task_001');
  await search.fill('A0042');
  await expect(rows.first()).toContainText('task_042');
  await search.fill('无匹配');
  await expect(pane).toContainText('本次扫描结果中没有匹配的版本');
  await pane.getByRole('button', {name:'清空筛选'}).click();
  await expect(pager).toContainText('1–10 / 100');
  await page.setViewportSize({width:390, height:844});
  await search.fill('月末对账');
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText(versions[99].name);
  await expect(rows.first()).toContainText(versions[99].version);
  await expect(rows.first()).toContainText('回收站 · task_099');
  await expect(rows.first()).toContainText('（部分）');
  await expect(pane).toContainText('本次达到扫描上限');
  await expect(pane).toContainText('本次返回 100 个版本 · 匹配 1 个');
  await expect(pane.locator('.admin-metrics')).toContainText('100.0 MiB');
  expect(await pane.locator('.storage-table').evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await search.evaluate(el => el.blur());
  await pane.locator('.version-results').evaluate(el => el.scrollIntoView({block:'center'}));
  await page.screenshot({path:'test-results/storage-390.png'});
  expect(requests).toBe(1);
});

test('version cleanup confirms the reviewed scope once and distinguishes a failed refresh', async ({page}) => {
  const writes = [], confirm = '清理 1 个未引用版本';
  const item = {pid:'task_demo', version:'12345678'.repeat(8), bytes:1048576};
  let count = 101, previews = 0;
  await openStorage(page, {
    cleanup:request => {
      if (request.method() === 'POST') {
        writes.push(request.postDataJSON());
        return writes.length === 1 ? fail(409, '清理预览已变化。') : ok({cleaned:[item], bytes:item.bytes});
      }
      const keep = Number(new URL(request.url()).searchParams.get('keep'));
      return ok({keep, candidates:Array(count).fill(item), truncated:false, bytes:item.bytes*count,
        confirm:'清理 '+count+' 个未引用版本', fingerprint:'review-' + ++previews});
    },
    storage:() => fail(503, '检查超时。'),
  });
  await page.setViewportSize({width:390, height:844});
  const pane = page.locator('.version-storage');
  await pane.locator('summary').click();
  const preview = pane.getByRole('button', {name:'生成清理计划'});
  const input = pane.getByLabel('清理确认文字', {exact:true});
  const submit = pane.getByRole('button', {name:'执行清理计划'});
  const modal = page.locator('.confirm-modal');
  await preview.click();
  await expect(pane).toContainText('单次最多清理 100 个版本');
  await expect(submit).toHaveCount(0);
  count = 1;
  await preview.click();
  await input.fill(confirm);
  await pane.getByLabel('保留版本数').fill('21');
  await expect(input).toHaveCount(0);
  await preview.click();
  await expect(submit).toBeDisabled();
  await expect(pane.locator('.cleanup-items')).toContainText(item.version);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await input.fill(confirm);
  await submit.click();
  await expect(modal).toContainText('1 个任务的 1 个旧版本');
  await expect(modal).toContainText('最近 21 个版本');
  await modal.getByRole('button', {name:'取消'}).click();
  expect(writes).toEqual([]);
  await submit.click();
  await modal.getByRole('button', {name:'确认清理'}).click();
  await expect(pane.getByRole('alert')).toContainText('清理预览已变化');
  await expect(submit).toHaveCount(0);
  await preview.click();
  await input.fill(confirm);
  await submit.click();
  await modal.getByRole('button', {name:'确认清理'}).click();
  await expect(pane.getByRole('status')).toContainText('已清理 1 个版本');
  await expect(pane.getByRole('alert')).toContainText('版本占用刷新失败');
  await expect(submit).toHaveCount(0);
  expect(writes).toEqual([3,4].map(n => ({keep:21, fingerprint:'review-'+n, confirm})));
});

test('history policy retries first load and preserves conflicting drafts until explicitly discarded', async ({page}) => {
  let reads = 0, writes = 0;
  await openStorage(page, {
    'history-storage': request => {
      if (request.method() === 'POST') {
        writes++;
        return fail(409, '存储策略已被修改，请刷新后重试。');
      }
      return ++reads === 1 ? fail(503, '读取策略失败。') : policy(reads - 1);
    },
  });
  const pane = page.locator('.history-storage-policy');
  const reload = pane.getByRole('button', {name:'重新加载存储策略'});
  const save = pane.getByRole('button', {name:'保存历史存储策略'});
  const input = pane.getByLabel('成功执行摘要上限（KiB）');
  await expect(pane.getByRole('alert')).toContainText('读取策略失败');
  await reload.click();
  await expect(input).toHaveValue('2');
  await input.fill('7');
  await save.click();
  await expect(pane).toContainText('存储策略已变化');
  await expect(save).toBeDisabled();
  await reload.click();
  await page.locator('.confirm-modal').getByRole('button', {name:'继续编辑'}).click();
  await expect(input).toHaveValue('7');
  expect(reads).toBe(2);
  await reload.click();
  await page.locator('.confirm-modal').getByRole('button', {name:'放弃修改并重新加载'}).click();
  await expect(input).toHaveValue('3');
  await expect(save).toBeEnabled();
  expect(writes).toBe(1);
});
