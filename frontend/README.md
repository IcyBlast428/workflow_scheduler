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

上次更新显示最近一次成功收到总览响应的业务时间。资源图遇到采样缺口时同时断开曲线与填充，选中时段展示当时运行的任务，时间重合不能说明任务引起了突增。

### 回归检查

修改公共样式后，分别检查亮色、深色、宽屏和窄屏。项目的 Playwright 默认配置通过临时服务和隔离测试数据验证页面，需要先构建前端。

```powershell
npm.cmd test
npm.cmd run build
npx.cmd playwright test tests/dashboard-stability.spec.js tests/dashboard-workspace.spec.js tests/dashboard-resource-peak.spec.js tests/dashboard-resource-layout.spec.js tests/ui-refinement.spec.js
```
