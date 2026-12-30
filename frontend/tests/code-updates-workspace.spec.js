import { test, expect } from '@playwright/test';

const sha = 'b'.repeat(40);
const tasks = Array.from({length: 100}, (_, index) => {
  const n = String(index + 1).padStart(3, '0');
  const pid = 'ledger-' + n, kind = ['new', 'delete', 'recover', 'update'][index % 4];
  const folder = index === 99 ? 'reconciliation'.repeat(14) + n : 'store_' + n;
  return {
    id: 'change-' + n, pid, kind, sha, file_count: index + 1, group_name: 'fin', folder_name: folder,
    path: 'app/jobs/fin/' + folder, task_name: (index === 99 ? '季度对账流水核验与补充校准'.repeat(5) : '门店对账') + n,
    blocked: index === 4, error: index === 4 ? '任务目录冲突' : '',
    recovery: kind === 'recover' ? { pid: 'recycle-' + n, task_name: '原始任务 ' + n } : undefined,
  };
});
const files = [
  { kind:'modified', path:'app/ledger.py' },
  { kind:'added', path:'app/pending.py' },
  { kind:'renamed', path:'app/' + 'subdir'.repeat(40) + '/latest.py', old_path:'app/legacy.py' },
];
const updates = Array.from({length:100}, (_, i) => ({
  id: 'comparison-' + i, kind: i === 0 ? 'branch' : 'task', branch: i === 0 ? 'feature/daily-report' : 'main',
  target:'main', pid:tasks[i].pid, base:'a'.repeat(40), head:sha, tasks:[tasks[i].pid],
  categories:['task'], commits:[], files:i === 99 ? [] : files, incomplete:i === 99,
}));
async function load(page, { delay = false, connected = true } = {}) {
  const reads = [], saves = [];
  let release;
  const pending = new Promise(resolve => { release = resolve; });
  const changes = { enabled:true, complete:true, checked_at:1796500000, items:tasks };
  const state = { enabled:true, checked_at:1796500000, count:100, pending_merge:1, pending_release:99, items:updates };
  const configuration = { enabled:true, url:'https://gitlab.example.com', project:'data/finance', target:'main',
    task_roots:['app/jobs'], shared_paths:['app/common'], interval:300, token_set:true,
    tasks:tasks.map(({pid, path}) => ({pid, path, commit:sha})) };
  if (!connected) {
    Object.assign(configuration, {enabled:false, url:'', project:'', tasks:[], token_set:false});
    Object.assign(changes, {enabled:false, items:[]});
    Object.assign(state, {enabled:false, count:0, items:[], checked_at:null});
  }
  const routes = {
    '/api/user/info': { name:'admin', roles:['admin'], csrf_token:'mock-token' },
    '/api/user/health': { status:'ok' }, '/api/user/ready': { ready:true },
    '/api/taskinfo/packages': { tasks }, '/api/taskinfo/packages/gitlab':changes,
    '/api/admin/gitlab-updates/state':state, '/api/admin/gitlab-updates/configuration':configuration,
  };
  await page.route('**/api/**', async route => {
    const {pathname, searchParams} = new URL(route.request().url());
    const reply = data => route.fulfill({json:{code:20000, data}});
    if (pathname.endsWith('/configuration') && route.request().method() === 'POST') {
      saves.push(route.request().postDataJSON());
      return reply({...configuration, tasks:saves.at(-1).tasks});
    }
    if (pathname.endsWith('/diff')) {
      const index = Number(searchParams.get('index'));
      reads.push([searchParams.get('id'), index]);
      if (index === 1 && delay) await pending;
      const diff = index === 2 ? '@@ -1 +1 @@\n-legacy\n+latest\n context\n-' + 'a'.repeat(420) + '\n+updated'
        : index === 1 ? '+stale-response' : '@@ -1 +1 @@\n-old_total\n+new_total';
      return reply({...files[index],diff,truncated:index===2});
    }
    return reply(routes[pathname] || {});
  });
  await page.goto('/#gitlab');
  await expect(page.locator('.gitlab-task-row')).toHaveCount(connected ? 10 : 0);
  return {reads, saves, changes, release};
}
const noOverflow = async page => expect(await page.evaluate(() =>
  document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);

async function expectSettingsAtBottom(page) {
  const bar = page.locator('.gitlab-settings summary');
  await expect(bar).toBeInViewport({ratio:1});
  const geometry = await bar.evaluate(el => {
    const rect = el.getBoundingClientRect();
    const intro = document.querySelector('.gitlab-intro').getBoundingClientRect();
    const gap = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--page-padding'));
    return [innerHeight - rect.bottom - gap, rect.left - intro.left, rect.right - intro.right];
  });
  for (const offset of geometry) expect(Math.abs(offset)).toBeLessThan(1);
}

test('GitLab setup opens from the bottom of a short page and keeps unsaved edits when dismissed', async ({page}) => {
  await load(page, {connected:false});
  const settings = page.locator('.gitlab-settings');
  const bar = settings.locator('summary');
  const url = settings.getByLabel('GitLab 地址');
  await expectSettingsAtBottom(page);
  await page.getByRole('button',{name:'配置 GitLab',exact:true}).click();
  await expect(url).toBeFocused();
  await expectSettingsAtBottom(page);
  await url.fill('https://project.example.com');
  await url.press('Escape');
  await expect(bar).toBeFocused();
  await expect(bar).toContainText('有未保存的修改');
  await expect(url).toBeHidden();
  await bar.press('Enter');
  await expect(url).toHaveValue('https://project.example.com');
  await page.locator('.page-title').click();
  await expect(url).toBeHidden();
  await expectSettingsAtBottom(page);
});

test('GitLab settings rise above the review without moving it and scroll independently', async ({page}) => {
  await load(page);
  const settings = page.locator('.gitlab-settings');
  const bar = settings.locator('summary');
  const form = settings.locator('form');
  const reviewPosition = () => page.locator('.gitlab-review-layout').evaluate(el =>
    [scrollY, el.getBoundingClientRect().top, document.documentElement.scrollHeight]);
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({width, height:width === 320 ? 568 : 844});
    await page.evaluate(() => window.scrollTo(0, 0));
    await expectSettingsAtBottom(page);
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await expectSettingsAtBottom(page);
    const before = await reviewPosition();
    expect(before[0]).toBeGreaterThan(0);
    await bar.click();
    await expect(form).toBeVisible();
    await form.evaluate(el => Promise.all(el.getAnimations().map(animation => animation.finished)));
    await expectSettingsAtBottom(page);
    const bounds = await form.boundingBox();
    expect(bounds.y).toBeGreaterThan(0);
    expect(bounds.y + bounds.height).toBeCloseTo((await bar.boundingBox()).y, 0);
    expect(await form.evaluate(el => {
      const rect = el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2));
    })).toBe(true);
    await settings.locator('.gitlab-binding').last().getByLabel('当前已发布提交').focus();
    await expect(settings.getByRole('button',{name:'保存 GitLab 设置'})).toBeInViewport({ratio:1});
    expect(await settings.locator('.settings-fields').evaluate(el => el.scrollTop)).toBeGreaterThan(0);
    await noOverflow(page);
    await bar.click();
    await expect(form).toBeHidden();
    expect(await reviewPosition()).toEqual(before);
  }
});

test('a hundred task changes can be paged, searched and filtered by risk on desktop and mobile', async ({page}) => {
  await page.setViewportSize({width:1440,height:980});
  const {changes} = await load(page);
  const panel = page.getByRole('region',{name:'待审查任务'});
  const rows = panel.locator('.gitlab-task-row');
  const search = panel.getByRole('searchbox');
  const picker = panel.getByLabel('待审查任务分页页码');
  await page.screenshot({path:'test-results/updates-100.png'});
  await picker.selectOption('10');
  await expect(rows.last()).toContainText('ledger-100');
  for (const width of [1366, 820, 390, 320]) {
    await page.setViewportSize({width,height:844});
    await rows.last().getByRole('button',{name:'审查并发布'}).click({trial:true});
    await noOverflow(page);
    await expect(rows.last().locator('.tag')).toBeInViewport();
    if (width === 390) await page.screenshot({path:'test-results/updates-100-mobile.png'});
  }
  await search.fill('RECYCLE-099');
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText('原始任务 099');
  await search.fill('reconciliation');
  await expect(rows).toContainText('ledger-100');
  await panel.getByRole('button',{name:/受阻/}).click();
  await expect(panel.locator('.empty-state')).toBeVisible();
  await panel.getByRole('button',{name:'清空筛选'}).click();
  await panel.getByRole('button',{name:'受阻 1'}).click();
  await expect(rows).toContainText('任务目录冲突');
  await expect(rows.getByRole('button')).toBeDisabled();
  await panel.getByRole('button',{name:'全部 100'}).click();
  await picker.selectOption('10');
  changes.items = tasks.slice(0, 85);
  await page.getByRole('button',{name:'刷新列表'}).click();
  await expect(picker).toHaveValue('9');
  await expect(rows).toHaveCount(5);
});

test('diff filtering keeps original file indexes and drops late responses, including after refresh', async ({page}) => {
  await page.setViewportSize({width:1560,height:960});
  const {reads, release} = await load(page,{delay:true});
  const review = page.getByRole('region',{name:'代码差异审查'});
  const diff = review.locator('pre');
  await page.getByRole('button',{name:/查看代码差异/}).click();
  await expect(diff).toContainText('+new_total');
  await review.getByRole('button',{name:/pending.py/}).click();
  await expect(review.getByRole('status')).toContainText('正在读取差异');
  await expect(diff).toHaveCount(0);
  await review.getByRole('searchbox').fill('legacy.py');
  await expect(diff).toContainText('+latest');
  expect(reads.at(-1)).toEqual(['comparison-0', 2]);
  const late = page.waitForResponse('**/diff?*index=1*');
  release(); await late;
  await expect(diff).not.toContainText('+stale-response');
  await expect(diff).toContainText('+updated');
  await expect(review).toContainText('差异已截断');
  await review.getByRole('button',{name:'下一处变更'}).click();
  await expect(diff.locator('.current')).toHaveText('-legacy');
  await review.getByRole('button',{name:'下一处变更'}).click();
  await expect(diff.locator('.current')).toContainText('-aaa');
  await review.getByRole('button',{name:'自动换行'}).click();
  expect(await diff.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await page.getByRole('button',{name:'刷新列表'}).click();
  await expect(diff).toContainText('+updated');
  expect(reads).toHaveLength(3);
  await review.scrollIntoViewIfNeeded();
  await page.screenshot({path:'test-results/updates-review.png'});
  await page.setViewportSize({width:390,height:844});
  await noOverflow(page);
  await page.getByRole('button',{name:'版本差异 99'}).click();
  await expect(review.locator('h3')).toContainText('ledger-002');
  await expect(diff).toContainText('+new_total');
  await page.getByLabel('搜索代码差异').fill('ledger-100');
  await expect(review).toContainText('本次比对没有可预览的文件');
  await expect(diff).toHaveCount(0);
  await page.getByLabel('搜索代码差异').fill('无此更新');
  await expect(review).toHaveCount(0);
});

test('review limits mounted lines and navigates across segments without interpreting source markup', async ({page}) => {
  await load(page);
  const review = page.getByRole('region', {name:'代码差异审查'});
  const diff = review.locator('pre');
  await expect(diff).toContainText('+new_total');
  const content = '@@ -1,405 +1,406 @@\n' + ' context\n'.repeat(405) + '+<img src="sample">';
  await page.route('**/diff?*', route => route.fulfill({json:{code:20000, data:{...files[1],diff:content}}}));
  await review.getByRole('button', {name:/pending.py/}).click();
  await expect(diff.locator('.diff-line')).toHaveCount(400);
  await review.getByRole('button', {name:'下一处变更'}).click();
  await expect(diff.locator('.current')).toHaveText('+<img src="sample">');
  await expect(diff.locator('.current')).toHaveAttribute('data-right','406');
  await expect(diff.locator('img')).toHaveCount(0);
  await expect(diff.locator('.diff-line')).toHaveCount(7);
  await review.getByRole('button', {name:'上一段'}).click();
  await expect(diff.locator('.diff-line')).toHaveCount(400);
  await review.getByRole('button', {name:'下一段'}).click();
  await expect(diff.locator('.diff-line')).toHaveCount(7);
});

test('a hundred bindings keep drafts on other pages, validate hidden rows and save the complete set', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const {saves} = await load(page);
  const settings = page.locator('.gitlab-settings');
  await settings.locator('summary').click();
  const rows = settings.locator('.gitlab-binding');
  await expect(rows).toHaveCount(10);
  await expect(settings.getByRole('button',{name:'添加任务绑定'})).toBeDisabled();
  const path = rows.first().getByLabel('仓库中的任务目录');
  await path.fill('app/jobs/fin/store_099');
  await settings.getByLabel('定位任务绑定').selectOption('99');
  await expect(rows.last().getByLabel('任务编号')).toHaveValue('ledger-100');
  await rows.last().getByLabel('当前已发布提交').fill('c'.repeat(40));
  await noOverflow(page);
  const save = settings.getByRole('button',{name:'保存 GitLab 设置'});
  await save.click();
  await expect(settings.getByRole('alert')).toContainText('第 99 项');
  await expect(rows.nth(8).getByLabel('仓库中的任务目录')).toBeFocused();
  expect(saves).toHaveLength(0);
  await settings.getByLabel('定位任务绑定').selectOption('0');
  await path.fill('app/jobs/fin/corrected');
  await save.click();
  await expect(page.getByRole('status').filter({hasText:'设置已保存'})).toBeVisible();
  expect(saves[0].tasks).toHaveLength(100);
  expect(saves[0].tasks[0].path).toBe('app/jobs/fin/corrected');
  expect(saves[0].tasks[99].commit).toBe('c'.repeat(40));
  expect(saves[0].token).toBe('');
});
