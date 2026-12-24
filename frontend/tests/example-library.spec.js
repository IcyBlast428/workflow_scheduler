import { expect, test } from '@playwright/test';

async function openLibrary(page, count = 6) {
  const items = Array.from({length:count}, (_, index) => ({
    id: index ? 'example_' + index : 'hello',
    title: '示例 ' + index + ' · ' + '跨部门订单与库存汇总'.repeat(5),
    filename: 'orders_' + index + '_details'.repeat(9) + (index % 2 ? '.sql' : '.py'),
    language: index % 2 ? 'sql' : 'python',
    description: '用于每日核对业务订单和出库记录。',
    note: '执行前检查目标环境。',
    database: false,
    code: index % 2 ? 'select * from DailyGroup_' + index : 'print("DailyGroup_' + index + '")',
    revision: 1,
  }));
  const state = {items, reads:0, writes:[], failRead:false, failWrite:false};
  await page.route('**/api/**', route => {
    const {pathname} = new URL(route.request().url());
    const ok = data => route.fulfill({json:{code:20000,data}});
    const fail = (status,message) => route.fulfill({status,json:{code:50000,message}});
    if (pathname === '/api/admin/task-publishing/examples') {
      if (route.request().method() === 'GET') {
        state.reads++;
        if (state.failRead) return fail(503,'示例暂时无法读取');
        return ok({items});
      }
      const draft = route.request().postDataJSON();
      state.writes.push(draft);
      if (state.failWrite) return fail(503,'保存暂时不可用');
      const index = items.findIndex(item => item.id === draft.id);
      if (index >= 0 && items[index].revision !== draft.revision) return fail(409,'示例已被修改');
      const saved = {...draft, id:draft.id || 'new_example', revision:draft.revision+1};
      if (index < 0) items.push(saved);
      else items[index] = saved;
      return ok(saved);
    }
    const fixtures = {
      '/api/user/info':{name:'admin',roles:['admin'],csrf_token:'test'},
      '/api/user/ready':{ready:true},
      '/api/user/health':{status:'ok'},
      '/api/ai/status':{status:'ready'},
      '/api/admin/gitlab-updates/configuration':{enabled:true, project:'ops/tasks', target:'main', task_roots:['app/jobs']},
    };
    return ok(fixtures[pathname] || {});
  });
  await page.goto('/#packages');
  const guide = page.locator('.task-guide');
  const button = name => guide.getByRole('button',{name,exact:true});
  const topics = guide.getByRole('group',{name:'任务示例类型'});
  const query = guide.getByLabel('查找任务示例');
  const code = guide.getByLabel('示例代码',{exact:true});
  const source = guide.getByLabel('示例源码',{exact:true});
  await expect(topics.getByRole('button')).toHaveCount(count);
  return {state,guide,button,topics,query,code,source};
}

for (const [width, theme] of [[1600, 'light'], [981, 'dark'], [980, 'light'], [390, 'dark']]) {
  test('任务示例导航吸顶后完整覆盖两侧顶角，回到页首仍保留面板圆角 ' + width, async ({page}) => {
    await page.setViewportSize({width, height:900});
    await page.addInitScript(value => localStorage.setItem('workflow_scheduler_theme', value), theme);
    await openLibrary(page);
    const nav = page.getByRole('navigation', {name:'任务接入导航'});
    // Sample inside the nav rectangle but outside the panel's curved corners.
    const radius = await nav.evaluate(el => parseFloat(getComputedStyle(el.parentElement).borderTopLeftRadius));
    expect(radius).toBeGreaterThan(0);
    const corners = () => nav.evaluate((el, inset) => {
      const rect = el.getBoundingClientRect();
      return [rect.left + inset, rect.right - inset].map(x => el.contains(document.elementFromPoint(x, rect.top + inset)));
    }, radius / 8);
    await expect.poll(corners).toEqual([false, false]);
    await page.evaluate(() => window.scrollTo(0, 440));
    const header = await page.locator('.topbar').boundingBox();
    const edge = Math.max(0, header.y + header.height);
    const bar = await nav.boundingBox();
    await page.screenshot({path:'test-results/sticky-examples-' + width + '.png',
      clip:{x:0, y:0, width, height:Math.ceil(bar.y + bar.height + 86)}});
    expect(bar.y).toBeLessThanOrEqual(edge);
    expect(bar.y).toBeGreaterThanOrEqual(edge - 1);
    expect(await corners()).toEqual([true, true]);
    await page.evaluate(() => window.scrollBy(0, -120));
    await expect.poll(corners).toEqual([true, true]);
    await page.evaluate(() => window.scrollTo(0, 0));
    await expect.poll(corners).toEqual([false, false]);
    await expect(nav.getByRole('button', {name:'接入向导'})).toBeInViewport();
  });
}

test('100 long examples stay bounded on mobile and preserve the chosen example through filters and refresh', async ({page}) => {
  const {guide,button,state,topics,query,code} = await openLibrary(page,100);
  await expect(button('新增示例类型')).toBeDisabled();
  await button(state.items[98].title).click();
  await expect(code).toHaveText(state.items[98].code);
  await guide.getByLabel('示例语言').selectOption('sql');
  await expect(topics.getByRole('button')).toHaveCount(50);
  await query.fill('dailygroup_99');
  await expect(topics.getByRole('button')).toHaveCount(1);
  await expect(code).toHaveText(state.items[99].code);
  await query.fill('不存在的示例');
  await expect(guide).toContainText('没有匹配的示例');
  await expect(code).toHaveCount(0);
  await button('清空筛选').click();
  await expect(button(state.items[98].title)).toHaveAttribute('aria-pressed','true');
  state.failRead=true;
  await button('刷新示例').click();
  await expect(guide.getByRole('alert')).toContainText('示例暂时无法读取');
  await expect(code).toHaveText(state.items[98].code);
  state.failRead=false;
  await button('重新读取').click();
  await expect(guide.getByRole('alert')).toHaveCount(0);
  await expect(code).toHaveText(state.items[98].code);
  await page.setViewportSize({width:390,height:844});
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(await guide.evaluate(el => el.scrollWidth <= el.clientWidth+1)).toBe(true);
  expect(await topics.evaluate(el => el.scrollHeight > el.clientHeight && el.scrollWidth <= el.clientWidth+1)).toBe(true);
  await guide.screenshot({path:'test-results/library-390.png'});
  expect(state.reads).toBe(3);
  expect(state.writes).toEqual([]);
});

test('cancel and failed saves protect the source draft and preview escapes markup on narrow screens', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const {guide,button,source,code,state} = await openLibrary(page);
  await button('新增示例类型').click();
  await guide.getByLabel('示例类型名称').fill('合同核对');
  const text = 'print("draft")\n# <img src=x onerror=alert(1)>';
  await source.fill(text);
  await guide.getByText('预览代码高亮',{exact:true}).click();
  const preview = guide.getByLabel('编辑预览代码');
  await expect(preview).toHaveText(text);
  await expect(preview.locator('img')).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await button('取消编辑').click();
  const dialog = page.locator('.confirm-modal');
  await dialog.getByRole('button',{name:'继续编辑'}).click();
  await expect(source).toHaveValue(text);
  state.failWrite=true;
  await button('保存示例').click();
  await expect(guide.getByRole('alert')).toContainText('保存暂时不可用');
  await expect(source).toHaveValue(text);
  state.failWrite=false;
  await button('保存示例').click();
  await expect(code).toHaveText(text);
  await expect(button('合同核对')).toHaveAttribute('aria-pressed','true');
  await button('编辑此示例').click();
  await source.fill('print("discarded")');
  await button('取消编辑').click();
  await dialog.getByRole('button',{name:'放弃修改',exact:true}).click();
  await expect(code).toHaveText(text);
  expect(state.writes).toHaveLength(2);
});

test('a conflicting revision cannot be overwritten before reading and reviewing the new version', async ({page}) => {
  const {guide,button,state,source,code,query} = await openLibrary(page);
  await query.fill('orders_0');
  await button('编辑此示例').click();
  await source.fill('print("local")');
  await guide.getByLabel('下载文件名').fill('updated.py');
  state.items[0] = {...state.items[0], revision:2, code:'print("remote")'};
  await button('保存示例').click();
  await expect(guide.getByRole('alert')).toContainText('示例已被修改');
  await expect(button('保存示例')).toBeDisabled();
  state.failRead=true;
  await button('读取最新版本').click();
  await expect(guide.getByRole('alert')).toContainText('示例暂时无法读取');
  await expect(source).toHaveValue('print("local")');
  state.failRead=false;
  await button('读取最新版本').click();
  await expect(guide.getByLabel('最新版本源码')).toHaveText('print("remote")');
  await expect(button('保存示例')).toBeDisabled();
  await expect(source).toHaveValue('print("local")');
  expect(state.writes).toHaveLength(1);
  await guide.getByLabel(/已核对最新版本/).check();
  await button('保存示例').click();
  await expect(guide.getByRole('status')).toContainText('示例已保存');
  await expect(code).toHaveText('print("local")');
  await expect(query).toHaveValue('');
  expect(state.writes.map(item => item.revision)).toEqual([1,2]);
});
