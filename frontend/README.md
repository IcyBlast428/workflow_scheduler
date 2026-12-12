# Workflow Scheduler Frontend

这是“定时任务调度”的前端源码，使用 Vue 3 + Vite。

## 推荐使用方式

Workflow Scheduler 正常只使用 Flask/Gunicorn 的 `8008` 端口。修改前端源码后，先构建到 `../app/dist`，再访问 `http://127.0.0.1:8008/`。

```powershell
npm.cmd install
npm.cmd run build
```

## 可选开发模式

只有需要 Vue 热更新时才启动 Vite 开发服务。

```powershell
npm.cmd install
npm.cmd run dev
```

开发服务默认监听 `5173`，`/api` 会代理到 `http://127.0.0.1:8008`。

## 工作区界面规范

主题变量集中在 [tokens.css](src/tokens.css)，由 [main.js](src/main.js) 先加载。公共按钮、表单、表格和面板使用 [styles.css](src/styles.css)，导航布局和任务列表使用 [workspace.css](src/workspace.css)。单个组件的布局保留在它自己的 `<style scoped>` 内。

| 用途 | 约定 |
| --- | --- |
| 页面与面板 | `--page-padding` 控制页边距，`--page-gap` 控制分区间距，`--panel-padding` 控制面板内边距。桌面分别为 24、18、20 px，760 px 及以下为 14、12、16 px |
| 按钮 | 表单主操作使用 `.btn.primary`，普通操作使用 `.btn`，高风险操作使用 `.btn.danger`。表格中重复出现的手动执行使用浅金色，保留操作名称 |
| 状态 | `.tag.success` 表示成功，`.tag.active` 表示活动，`.tag.warning` 表示需注意，`.tag.danger` 表示异常，`.tag.info` 表示中性状态。标签保留文字，执行结果的映射在 [executionLabels.js](src/executionLabels.js) |
| 导航 | 981 px 起可收起侧栏，窄屏使用菜单按钮。图标操作保留可访问名称，键盘焦点可见，关闭菜单后焦点回到入口 |

### 总览的数据口径

四个统计入口均按任务计数。同一任务可能同时有活动实例和上次执行异常。调度分布只使用互斥的启用、暂停、停止或未启用、配置异常四类。接口中的 `running` 表示调度已启用，活动实例看 `pending`。缺少分类或合计与任务总数不符时隐藏分布图。

总览通过一次 `compact=true&resource_history=true&insights=true` 请求更新。上次更新显示本次快照的业务时间，旧版服务未提供快照时间时使用成功收到响应的时间。旧接口不返回 `insights` 时只展示原有模块。统计暂不可用时显示提示或短横线，避免误报为零。

- 执行趋势按上海时间的结束时刻计算，包含前 23 个完整小时与本小时。失败包含超时，取消、跳过等归入其他。点击柱子或用左右键选择后回车，可以查看对应整点至该小时最后一微秒的在线和归档记录。趋势和最近执行分别缓存 10 秒，前者在跨整点时更新。
- 异常任务沿用任务列表的最近结果口径，可能早于图表范围。最多预览 4 个任务，超过 32 个异常任务时只核对 32 个候选，优先覆盖最近完成的任务。只有唯一的最新正式执行与记录的状态码一致时才提供日志链接，否则打开任务详情。全部异常可从统计卡或列表入口查看。
- 最近执行合并在线和归档历史，最多显示 4 条，点击后再按执行编号或历史主键读取日志。即将执行从同一份调度快照取时间最早的 4 个已启用任务，每个任务只展示下一次，忽略过期时间和无效配置。

资源图遇到采样缺口时同时断开曲线与填充，选中时段展示当时运行的任务，时间重合不能说明任务引起了突增。

### 任务列表

列表适合对照各列和批量调度，卡片显示任务状态、最近结果、活动实例和下次执行，网格保留原有的高密度排列。浏览器按账号记住视图、列表密度和显示列。点击任务名可查看详情。列表和卡片的时钟按钮会按任务查询近 7 天的在线和归档记录，网格的同一入口在“更多”里。

- 在任务页按 `/` 聚焦名称搜索。输入名称、标签、ID 或负责人后按回车提交。切换状态、分组、仅看收藏，或点击标准列表中的标签，会立即应用单个条件，保留未提交的文字。可从“已应用”区域单独移除条件。
- 从总览进入的状态筛选不会覆盖普通列表的偏好。切换状态时同步更新链接中的 `overview`。点击“恢复我的筛选”返回普通列表。
- 表头全选仅作用于本页已配置、配置有效且具备调度权限的任务。跨页选择合计最多 100 个，切换视图保留选择，更换筛选条件清空选择。只有列表显示批量操作栏。
- 批量启停先按服务端预览逐项核对任务和版本，确认后才提交。版本冲突时需重新预览。部分失败时保留失败项及原因，方便逐项查看。选中范围或账号改变后，旧预览和迟到响应不再更新当前界面。

### 任务详情与调度配置

点击任务名查看调度状态、最近结果、下次执行和代码版本。“说明与配置”展示具体规则、配置版本与运行参数。有调度权限时，可从这里点击“编辑调度配置”，也可从任务行的“更多”中打开“配置”。在详情里保存调度后，当前页签和正在编辑的任务说明会保留。

- 抽屉顶部可以跳转到任务设置、调度规则和执行预览。展开“执行资源与延迟容忍”可查看或修改各项上限。
- 执行时间均使用北京时间。更改规则后，旧预览会立即清除，停止输入 350 毫秒后才请求当前规则的时间点。默认展示最近 5 次，可展开全部。关闭自动调度时，预览仅供核对。
- 切换规则时会暂存各类策略的输入，保存时只应用当前策略的修改。点击底部变更项数可核对修改前后的内容。
- 保存反馈区分调度器已应用、待应用和生效失败。版本冲突会保留草稿，重新加载前需确认放弃修改。只有读取成功后才会替换草稿。

### 任务执行与日志排查

- “执行记录”按结束时间查询，每次最多 93 天。可以逐项移除生效的条件，或撤销未提交的筛选草稿。从图表进入时，移除单个条件保留原有精确时间段，点击“搜索”则按整日查询。
- 打开一条执行的“详情”可查找当前段的原文，使用 Enter 和 Shift + Enter 向后或向前定位。点“异常关键词”可查找常见错误、超时等字样。关键词只提供排查线索，执行结果以摘要为准。查找不区分大小写，最多标出前 500 处。复制本段会保留日志原文。
- 运行中的日志按字节继续读取，向上滚动后会提示新输出。点击“暂停刷新”可固定当前内容，点击“继续刷新”从上次读取的位置接着显示。暂停刷新不会暂停任务。在线日志保留最近 256 KiB 阅读缓冲，可通过分段导航查看更早的输出。
- 已结束的正式执行可在“历史对比”中选择同一任务的近期记录。优先选用故障证据中的同版本成功记录，其次选择较早的成功执行。对比只使用已有执行列表或按需查询最近 50 条记录。试运行和仅保留日志的旧记录不参与对比，缺失值不推断为差异。

### 回归检查

修改公共样式后，分别检查亮色、深色、宽屏和窄屏。项目的 Playwright 默认配置通过临时服务和隔离测试数据验证页面，需要先构建前端。

```powershell
npm.cmd test
npm.cmd run build
npx.cmd playwright test tests/log-filter-layout.spec.js tests/execution-layout.spec.js tests/execution-prefetch.spec.js tests/execution-comparison.spec.js tests/failure-evidence.spec.js
npx.cmd playwright test tests/dialog-layout.spec.js tests/task-description.spec.js tests/schedule-recovery.spec.js
npx.cmd playwright test tests/task-workspace.spec.js tests/task-scheduling.spec.js tests/workflow.spec.js tests/ui-refinement.spec.js
npx.cmd playwright test tests/dashboard-insights.spec.js tests/dashboard-trend.spec.js tests/dashboard-stability.spec.js tests/dashboard-workspace.spec.js tests/dashboard-resource-peak.spec.js tests/dashboard-resource-layout.spec.js tests/ui-refinement.spec.js
```
