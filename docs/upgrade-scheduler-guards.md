# 调度修复版升级核对单

基于 main 的 825c44f，包含 859ef1c 和 825c44f 两次更新。包内 PACKAGE-MANIFEST.json 记录实际构建版本。相对 2bc3a5d 没有平台表结构、Linux 依赖锁或服务定义变更。若当前生产版本更早或有定制，先比对版本、数据库基线、路径和配置差异。

## 上线前

1. 将 ZIP 和同名 .sha256 放在同一临时目录，执行下列检查。使用全新的解压目录，勿在生产目录直接解压。校验须在恢复现场配置之前完成。

~~~bash
sha256sum -c workflow_scheduler-*.zip.sha256
stage=$(mktemp -d)
unzip -q workflow_scheduler-*.zip -d "$stage"
(cd "$stage/workflow_scheduler" && bash deploy.sh verify)
~~~

以上命令假定临时目录中只有这一份发布包。任何检查失败都应停止升级。包中含前端成品，不含 Python 离线依赖、生产密钥、业务任务和运行数据。

2. 在预发用与生产相同的 GaussDB/DWS 驱动和隔离数据库验证，确认定时触发、等待、取消、历史和告警。切勿让预发调度器连接生产库或调用真实业务接口。
3. 选择低峰维护窗口，记录已启用和已暂停任务、下次触发时间、运行中实例、等待队列和待核对请求。提前处理积压与断库回执。在页面开启维护，等待在跑任务结束。维护会阻止新执行，跨窗口的计划和停机补跑可能跳过，须人工核对。
4. 以下按已有单服务、目录 /data/workflow_scheduler 编写。若运行双服务或使用其他目录，先按 docs/systemd-deployment.md 第 4 节核对。确认只有一台调度主机，停止 wfs.service，确认旧调度进程已退出。
5. 在停机状态下做可恢复的一致备份，包括平台库、旧程序、.venv、实际数据目录、日志、业务任务、密钥、deploy/root-test/runtime.env、生产配置、ODBC、Nacos、systemd unit 和 drop-in。保存到发布目录以外的位置并验证备份可用。

## 切换与验收

1. 保留原安装路径和现场配置。按清单更新平台程序，整目录替换 app/dist，避免遗留旧静态文件。对照清单的 sanitized_templates 逐一保留或合并现场配置，勿用模板覆盖。保留原数据、密钥和已有任务发布目录。同路径且依赖锁一致时可复用原虚拟环境。不要执行首次安装或初始化数据库。
2. 在正式目录逐项执行，任一步失败先停止并排查。默认端口如下，自定义端口以现场配置为准。

~~~bash
cd /data/workflow_scheduler
bash deploy.sh check
systemctl start wfs.service
systemctl status wfs.service --no-pager
curl -fsS http://127.0.0.1:8008/api/user/ready
curl -fsS http://127.0.0.1:8009/api/user/ready
journalctl -u wfs.service -n 100 --no-pager
~~~

3. 核对数据库连接、唯一调度实例、任务启停状态、下次触发时间及队列。检查已取消或未接收的补跑和断库回执，确认无异常后解除维护。至少观察一个实际调度周期，按计划时间核对是否只执行一次，核对历史、重试及通知。未确认业务结果前不要批量补跑。

## 回退

如出现重复派发、漏调、持续积压、就绪检查失败或配置不符，保持或重新进入维护，排空并停服。恢复原代码、前端、环境和服务配置。确认数据库和运行数据与旧版兼容后单实例启动并复查。若已产生新执行，先核对新增记录、外部业务结果和回执，避免盲目回滚数据库导致重复执行。确需恢复数据时由数据库管理员按同一备份时间点一致恢复，核对后再解除维护。
