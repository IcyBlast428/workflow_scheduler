# 调度、执行与接口兼容

## 后端边界

- 调度器和 HTTP 视图共用 `app/bootstrap/runtime_query.py` 的运行状态查询。平台连接测试和 Nacos 自动核对共用 `platform_probe.py` 的只读探测。后台模块不能依赖 `app.api` 视图。
- `dispatch_spec.TaskInvocation` 负责在具名参数与 APScheduler 位置参数之间转换。新的完整定时请求在已有载荷中增加 `invocation`，包含 `schema=1`、`release` 和 `arguments`。保留 `scheduled_args`、`version`、`entry` 和原来的触发标识，不需要数据库迁移或重写存量队列。
- 旧载荷只给出位置参数时，先检查当前调度是否启用和配置版本是否一致，再读取旧快照。新版同时提供两种表示时必须一致。未知结构版本、任务编号或发布版本不匹配会阻止启动。已排队的版本继续按原路径校验入口。
- `execution.execute_py` 保留调度器调用签名。每次执行由一个执行对象接管名额，环境和授权由 `execution_environment` 准备，`process_guard` 监督超时，`execution_logs` 持续读取输出。进程句柄在登记进程号前就由执行对象持有。
- 退出时先停进程并收回日志读取线程。进程清理结果不确定时阻止同一任务再次启动。开启连续失败暂停的任务在记账后释放名额，其他任务先释放再记账。运行心跳清理失败不会覆盖已经提交的终态。

## 共享规则与依赖检查

`app/shared` 存放公共异常、统计计算、SQL 占位符转换、文本脱敏、任务参数校验和 Nacos 字段映射。这些模块只依赖标准库和同目录的规则。数据库连接、网络请求、任务调度和 Flask 请求上下文留在调用方。原有导入路径保留对同一对象的引用，避免新旧代码捕获不同类型的异常。

构建任务 SDK 时同时收录 `app/shared`、`app/common` 和 `app/bootstrap` 下的 Python 源文件。已有版本继续使用原来的 SDK 快照和校验值。升级无需重新发布任务。

`tests/test_architecture.py` 使用 Python 语法树检查导入关系。直接写在模块顶层的导入不能成环。函数内及相对导入也参与双向依赖检查，历史遗留的双向依赖按模块对登记在 `KNOWN_PAIRS`，拆除后应同步删除对应记录。禁止后台模块反向依赖 HTTP 视图。检查可单独运行，无需连接数据库。

## 配置锁、执行参数与运行状态

- 配置变更、发布、清理和提交共用 `coordination.configuration_lock`。需要同时持有准入锁时，先获取配置锁，再获取 `admission.lock`。配置锁允许同一线程重入。它只协调当前进程，跨进程的互斥和去重仍由原来的数据库事务、回执与调度器租约负责。
- `invocation_resolver.resolve_invocation` 校验任务是否可执行，解析定时快照、试运行候选版本、重试、补跑和历史回放，返回执行参数、限制、策略及记账字段。分组等待预检也使用同一套计划与版本校验。解析器不申请名额、不创建执行记录、不注册调度作业。
- `core.call_task_once` 在配置锁内完成校验和提交。占用名额后才创建执行记录。队列请求沿用原截止时间。停机补跑在派发和创建进程前都要检查维护状态。
- `running_state` 持有进程内唯一的运行名额表、忽略任务集合和手动提交暂存表。不同线程通过 `manual_submissions.take` 竞争接管同一个作业，只有取到记录的一方负责继续执行或释放名额。清理未确认的任务保持阻塞。

## 调度注册与异常恢复

`app.bootstrap.core:aps_start` 仍是启动和单任务刷新的入口。调用方在配置锁内完成任务发现、注册、应用回执和统计同步。单任务刷新不会启动恢复线程。

| 模块 | 职责与限制 |
| --- | --- |
| `schedule_scope` | 首次注册与停机期间的计划核对共用开发环境过滤规则。 |
| `schedule_sync` | 全量扫描时保留待启动的手动作业和仍在版本管理中的任务统计，包括回收站任务。单任务刷新只更新目标统计。重试未生效的配置时先释放查询连接，跳过已回收任务。 |
| `scheduler_registration` | 应用单个任务的触发器、并发上限和错过执行的宽限期。保留执行函数、九个位置参数和配置修订号。过期的一次性计划不重新注册。显式刷新失败向调用方报告，全量扫描隔离单个任务的注册错误。 |
| `scheduler_events` | 同一个监听器处理启动超时、并发跳过和执行异常。错过和并发跳过按原计划时间逐次记账。手动提交与事件回调共用一次性领取记录。 |
| `execution_recovery` | 启动时合并数据库索引与本地恢复记录，周期维护时按批次和时限补写。恢复模块不能注册作业或派发请求。 |

启动时先取得数据目录独占锁，恢复发布状态和执行记录。进程清理尚未确认的任务继续阻塞。完整读取本地活动索引后，在每条执行记录的锁内重新读取最新状态，终态不会被旧索引覆盖。只有启动恢复会把遗留的排队中和运行中实例记为中断。恢复失败会释放独占锁并中止启动。

初次同步完成后才标记就绪并启动运行快照。就绪后的维护线程在本轮维护成功后核对配置。单独调用 `operations.maintenance()` 只维护记录和存储，不刷新计划。恢复历史记录不会重新运行任务。派发结果不确定且找不到执行证据的请求保留为 `unknown`，由人工核对。

### 版本升级回归

在独立测试库的临时 schema 和空数据目录内演练，两个版本依次使用同一组测试数据。旧版退出后再启动新版，任一时刻只有一个调度器持有目录锁。

1. 用旧版发布无外部依赖的样例，设置非默认入口，保留一个定时待派发请求。记录发布版本、SDK 校验值、计划时间、请求编号和截止时间。另建一个升级后才到期的一次性计划，并在回收站保留带统计的任务。
2. 模拟服务中断前的一条运行中记录和一条已领取但没有执行证据的请求。不要填写真实业务进程号。
3. 以新版正常启动，核对原请求只执行一次，沿用旧版入口、SDK 和截止时间。确认遗留执行记为中断，未确认请求没有新建执行。
4. 刷新同一任务并再次提交相同计划时间，重启新版。核对调度器中该任务与监听器都只有一个，原执行编号不变，历史不重复，运行名额全部释放。确认一次性计划按原时间执行一次，重启后不再注册，回收站中的任务统计保持不变。

## 版本注册表与发布协调

`task_packages` 保留发布、回滚、回收、恢复、查询与依赖准备的原调用入口。读取当前任务、历史版本或队列快照的后台模块直接使用 `version_registry`。读取操作不触发发布恢复或调度变更。

| 模块 | 负责的工作 |
| --- | --- |
| `release_files` | 校验版本路径、符号链接、Windows 长路径和代码清单摘要。 |
| `release_builder` | 在独立目录创建候选版本，检查代码、入口和依赖，登记候选版本。 |
| `version_registry` | 读取任务与版本，按修订号比较后写入，原子保存发布结果。描述单独编辑时保留最新内容。 |
| `release_coordinator` | 校验发布条件，写入发布意图，等待调度器确认，处理回退与重启恢复。 |
| `task_loader` 和 `task_cache` | 在同一数据库连接中批量读取计划与有效版本，释放连接后解析文件。注册表写入结束后清理缓存。 |

### 发布与恢复的顺序

1. 在配置锁外核对 GitLab 来源、发布窗口和试运行证据。回滚沿用原有策略，仅允许已发布版本。
2. 持有配置锁后重新读取任务和候选版本，检查修订号、基准版本、生效入口、SDK、代码摘要和解释器。取得准入锁后再次核对策略与时间窗口。
3. 先持久化 `pending.previous`、`pending.version` 和目标版本指针。提交事务、归还连接，随后刷新目标任务。注册阶段可以读到候选版本，其他配置变更与新提交仍受原锁保护。
4. 调度器确认后，用同一个数据库事务保存版本发布记录、更新任务修订号并清除 `pending`。收到提交异常时，核对任务和版本两条记录，避免撤销已提交的结果。
5. 发布失败时按修订号恢复旧指针和候选状态，然后恢复旧调度。首次发布失败时移除临时作业。回滚失败不覆盖历史版本原有的成功记录。发现修订冲突时不覆盖后续变更。
6. 启动时在独占锁内处理未完成的发布，再进行首次任务发现。此时不直接触发任务。准备中的版本只在确认没有对应的本地准备工作时标记为中断失败。

保持已有表结构、任务修订号、发布目录、SDK 校验值、调度入口与队列快照格式。升级演练应在旧服务完成临时调度注册后、写入最终确认前中断旧进程。新版启动后核对旧版本已恢复，重新发布候选，并验证先前排队的请求使用原版本和原截止时间。最后发布一个新版候选，执行、回滚、再启动并用旧版读取版本历史。

## HTTP 调用约定

管理界面发送 `X-WFS-Error-Contract: 1`。Web 层向调度控制服务转发时透传该请求头。原先用 HTTP 200 表示部分业务错误的任务接口，针对旧客户端保留原状态。客户端可以继续读取 `status`、`code`、`message` 和 `data`。支持新约定的失败响应还包含 `error_code` 和 `http_status`。

| 场景 | HTTP | 业务标识 | 调用方行为 |
| --- | --- | --- | --- |
| 参数无效 | 400 | `INVALID_REQUEST` | 保留表单，修正输入 |
| 资源不存在 | 404 | `NOT_FOUND` | 刷新任务或版本列表 |
| 配置版本冲突 | 409 | `VERSION_CONFLICT` | 重新读取配置，再确认差异 |
| 执行明确被拒绝 | 409 | `EXECUTION_REJECTED` | 处理维护或容量限制，按需重新提交 |
| 写入结果不确定 | 409 | `OUTCOME_UNKNOWN` | 保留原请求号，先核对回执和执行记录 |
| 读取暂时不可用 | 503 | `UNAVAILABLE` | 检查服务和连接状态 |
| 修订已保存，调度器应用失败 | 200 | `outcome_code=SAVED_NOT_APPLIED` | 保留新修订，检查应用失败原因 |
| 修订已保存，应用回执缺失 | 200 | `outcome_code=SAVED_APPLICATION_UNKNOWN` | 按新修订核对生效状态 |

保存成功时返回新修订和 `data.application.status`。写入超时、网关失联和回执丢失都不能触发自动重发。与旧版服务混合运行时，前端保留对原有错误响应的兼容处理。

## 事务与连接

| 操作 | 写锁范围 |
| --- | --- |
| 普通执行请求入队、直接调用的去重回执 | `receipts` 与 `work_requests` |
| 策略保存、DDL 与标签、Webhook 接收及确认 | `settings`、`ddl_history` 与 `hook_events` |
| 定时触发入队、维护切换、回执归档及其他混合事务 | 准入命名空间的全部表 |

只在已核对写入目标的事务中选择较小范围。新操作默认保留完整锁。需要跨范围修改时，整个事务从开始就使用完整锁，按相同的表顺序获取。去重回执和执行请求始终一起提交或回滚。用 `lock:admission` 观察获取锁的耗时，压测要区分普通入队和定时触发。

通知处理先读取到期项目和收件人，再用短事务核对状态及尝试次数并领取。领取提交后释放连接，调用邮件或短信网关，再借连接按状态及尝试次数写回。发送前解析失败可以退避重试。网关结果不确定或发送后丢失回执时标记待核对，恢复不会自动重发，迟到回执不能覆盖已核对状态。

## 前端边界与回归入口

`useWorkspaceSession` 管理会话和权限，`useWorkspaceNavigation` 处理深链接、抽屉返回和筛选，`useWorkspaceDialogs` 管理跨页弹窗。发布窗口将检查、草稿、试运行回执与发布动作分别放在 `useReleaseChecks`、`useReleaseDrafts`、`useReleaseTrial` 和 `useReleaseActions`。任务、执行请求和执行记录的类型定义位于 `frontend/src/contracts.d.ts`。

按[本机协议测试](local-postgres-windows.md)准备隔离环境。以下命令从仓库根目录运行。

```text
python -m unittest discover -s tests -p test_architecture.py
python -m unittest discover -s tests -p test_shared_rules.py
python scripts/test_backend.py test_release_coordination test_task_packages test_task_spec_index test_gitlab_tasks test_operational_workflows
python scripts/test_backend.py test_runtime_boundaries test_scheduler_lock_order test_dispatch_queue test_scheduler_resilience
python scripts/test_backend.py test_scheduler_boundaries test_execution_recovery_efficiency test_maintenance_resilience test_scheduler_stability
python scripts/test_backend.py test_dispatch_spec test_execution_handoff test_runtime_integrity test_error_contract test_admission_scopes test_scale
python scripts/test_backend.py
cd frontend
npm test
npm run build
npm run test:e2e
npm run test:e2e:gitlab
```

浏览器测试使用专用测试服务和临时数据目录。生产实例的 ODBC 驱动、真实数据库和外部网关需要在具备相应环境的验收流程中另行验证。
