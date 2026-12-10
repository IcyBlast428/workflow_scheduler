# 三节点试点部署

本目录将现场参数渲染为可用 `kubectl` 检查和部署的 Kubernetes 资源。三个指定的 Linux 节点各运行一个控制候选和一个节点服务 Pod。控制 Pod 在取得数据库租约后启动 Web 与 Scheduler；Service 只将流量送到通过 `/api/user/ready` 的实例。节点服务负责版本下载、产物对账和 HTTPS 取件。每个节点使用各自的 DaemonSet、凭据和文件服务名，可以单独排空和滚动升级。

## 现场参数

容器镜像只携带 DWS 驱动和平台程序。数据库、GitLab、登录与可选集成从站点的 Secret、Nacos 和平台设置读取。需要额外 INI 配置时向控制 Pod 单独挂载配置目录并设置 `WFS_TASK_CONFIG_DIR`。业务 Job 使用独立的任务连接授权。

将 [站点参数样例](site.example.json) 复制到部署工作目录。在 `nodes` 中为每个执行节点填写别名和实际 Kubernetes 节点名称。多节点模式至少登记两台，样例登记了 A、B、C。配置统一的应用镜像摘要、TLS 入口域名、IngressClass、集群 DNS 后缀和版本包仓库地址。样例镜像摘要必须替换。私有镜像的拉取凭据填入 `image_pull_secret`，公共镜像可留空。先在专用试点环境运行，数据库、Nacos 和测试任务连接使用试点配置。

总览和任务列表都显示已登记的节点。扩容时为新节点准备下述目录、节点令牌和证书，将节点加入 `nodes`，更新控制器令牌映射，重新渲染并部署。新节点上报心跳后显示在线，备好对应任务版本后可接收执行。缩容前先排空任务、迁移需要的本地检查点并核对产物副本，再调整固定任务的绑定、节点名单和凭据。退役节点的控制候选、节点代理和文件服务也要显式下线，仅从清单删去条目不会删除已有 Kubernetes 资源。

在任务列表或网格中，直接勾选任务可以运行的节点。只选一台就固定在该节点，选多台时每次从勾选且已备好本次版本的节点中分配一台。例如，勾选 A、B、C 后，新增的 D 需手动勾选才能参与。全部取消即恢复自动分配，新登记的节点就绪后也能参与。

变更从后续派发的 Job 起生效。所选节点均不可用时，队列中的请求会等到节点就绪或请求过期，直接手动执行会记录失败原因。管理员和具有该任务调度权限的维护员可以修改。部署参数 `pinned_tasks` 指定的节点在页面中只读。

`pilot_tasks` 填写通过验收后才交给 Kubernetes Job 的任务 ID。HA 模式只接收白名单中的业务任务，空数组用于先验收控制器和文件同步。有本地检查点的试点任务在 `pinned_tasks` 填写任务 ID 到实际节点名的映射，并提前迁移检查点。生产环境切换前，排空旧调度器、验证待运行任务均有可恢复的执行包及输出数据；同一套任务只能有一个活动调度源。

每台节点把持久盘挂在 `/data/wfs`，并预先建立下列目录。控制器、节点服务和业务 Job 都以容器内的 root（UID/GID 0）运行。

| 节点本地路径 | 用途 |
| --- | --- |
| `/data/wfs/jobs` | 本机的任务版本和依赖环境，按摘要保存；业务 Job 只读挂载本次版本 |
| `/data/wfs/data` | 控制器本地恢复数据、执行日志、原始产物和固定节点任务的检查点 |
| `/data/wfs/artifacts` | 本机已校验的产物副本，通过 HTTPS 补齐 |
| `/data/wfs/logs` | 平台服务日志 |

由运维人员在每个目标 Linux 节点的专用挂载点执行，例如：

```sh
install -d -m 0750 -o root -g root /data/wfs/{jobs,data,artifacts,logs}
install -d -m 0750 -o root -g root /data/wfs/data/executions/logs
```

三台节点各有一份本地目录，GitLab 和平台负责版本同步。Job 在临时工作区启动，任务写入的 `./output/` 最终归到 `/data/wfs/data/task-data/<任务ID>/runs/<执行ID>/`，或试运行专用目录。已有部署若使用旧路径，切换前先排空任务，保留旧盘备份，将需要的运行数据、产物及日志迁到新目录并核对属主。原执行包可以由版本仓库重建，避免把旧路径的虚拟环境直接搬到新路径。

现场准入策略须允许本工作负载使用 UID 0 和这些专用节点目录的 hostPath。容器保持只读根文件系统、禁止提权并丢弃 Linux capabilities。业务 Job 挂载本次只读版本、输出目录和临时工作区，通过 `pinned_tasks` 固定节点的任务还会挂载该节点上自己的检查点。业务 Job 不挂载 Kubernetes API 令牌。[Kubernetes Pod 安全标准](https://kubernetes.io/docs/concepts/security/pod-security-standards/)

本地三节点 K3s 验收已核对控制器、节点服务和任务实际运行的 UID，以及 Job 的 `/data/wfs/jobs/<摘要>` 宿主挂载。删除活动控制 Pod 后，备用节点用 35.3 秒恢复服务。定时任务、在途 Job 接管取消、产物补齐也通过验收。

## 命名空间配置

以下资源由现场凭据管理流程在目标命名空间预置。每个集群使用独立凭据，节点服务使用自己的身份。

| 名称 | 类型、字段与使用者 |
| --- | --- |
| `wfs-database` | Secret；控制器、产物同步与日志取件服务使用同一套数据库/Nacos 环境变量，如 `WFS_DB_ID`、`WFS_DB_DRIVER`、`WFS_NACOS_URL` 和对应认证配置。试点使用统一的 Nacos 配置；修改连接后统一滚动服务，避免各节点读取不同的本地连接覆盖文件。 |
| `wfs-control` | Secret；`WFS_SECRET_KEY`、`WFS_CONNECTIONS_KEY`、`WFS_ADMIN_PASSWORD_HASH`、需要的管理员名及 Webhook 验证配置。另含 `WFS_CLUSTER_NODE_TOKENS`（实际节点名到独立随机令牌的 JSON 映射）、`WFS_CLUSTER_REGISTRY_TOKEN`（版本包写入和校验使用的读写凭据）。 |
| `wfs-node-a`、`wfs-node-b`、`wfs-node-c` | Secret；每项只有该节点自己的 `WFS_CLUSTER_NODE_TOKEN`，与控制器映射中该节点值相同，每个值至少 32 个字符。 |
| `wfs-registry-reader` | Secret；字段 `WFS_CLUSTER_REGISTRY_TOKEN` 为节点下载版本包所用的只读凭据。GitLab 源码检查和 Generic Package Registry 上传下载使用各自的令牌。 |
| `wfs-peer-a`、`wfs-peer-b`、`wfs-peer-c` | 每节点单独的 Secret，包含 `tls.crt`、`tls.key`、`ca.crt`。节点证书有 serverAuth 和 clientAuth 用途，SAN 对应 `wfs-files-a.<namespace>.svc.<cluster_domain>` 等服务域名。三节点的证书均由专用产物节点 CA 签发；仅向受信节点签发客户证书。Web 也用本节点凭据读取远端产物。 |
| `wfs-http-ca` | ConfigMap；字段 `ca.crt` 是可同时验证平台 HTTPS 入口和版本包仓库的 CA 集合。节点间产物下载使用上行独立的节点 CA。 |
| `wfs-ingress-tls` | TLS Secret；证书须覆盖 `hostname`。节点服务可从集群内解析并访问该域名，Ingress 控制器应支持所需请求体大小以及产物下载时长。 |
| `image_pull_secret` 指定的名称 | 拉取私有镜像的 Kubernetes Secret；控制器、节点服务和业务 Job 共用该镜像摘要。 |

准备外部数据库时按[项目投产手册](../../START-HERE.md)初始化并核对 schema。已有环境先用独立的副本演练。持久盘、数据库、版本包仓库均应纳入备份。集群控制面及数据库需在任一执行节点退出后仍可用。

## 登记已有的试点任务

在独立试点环境，将原节点发布目录挂载到与原来相同的位置，使用与三个目标节点相同的运行镜像、架构、平台数据库和版本包仓库配置。先暂停该任务的发布变更，将任务列表里的完整任务 ID 填入环境变量 `PILOT_TASK_ID`。下列命令只处理显式指定的任务，包含当前活动版本及在途执行引用的版本。

```sh
python scripts/cluster_adopt_releases.py --pid "$PILOT_TASK_ID"
python scripts/cluster_adopt_releases.py --pid "$PILOT_TASK_ID" --apply
```

预览校验本地可恢复的代码、SDK 和依赖清单。正式登记将执行包写入仓库并记录摘要，任务 ID、活动版本、调度配置和历史记录继续沿用。若提示源文件或环境缺失，从原节点备份恢复，或使用任务的依赖准备和发布流程重新构建。等试点节点完成同步，再开放该任务的集群派发。

## 执行日志和输出文件

执行日志由采集 Job 日志的控制节点保管。控制器切换后，执行详情和 AI 故障诊断仍可按原有权限读取，平台凭执行 ID 通过节点间双向 TLS 回源，每次最多读取 64 KiB。原保管节点离线期间，这次执行的日志暂时不可用。该节点上线后会恢复读取，超过保留期或经管理员确认清理的日志会停止提供。

业务输出文件独立复制。只要仍有一份已验证的在线副本，用户就可以在执行详情预览或下载；恢复的节点会继续补齐副本。

## 渲染与验收

命令使用 UTF-8 的 Linux 部署终端。生成内容仅含凭据名称和部署参数。

```sh
python deploy/cluster/render.py /path/to/site.json > /tmp/wfs-three-nodes.json
python -m unittest discover -s deploy/cluster -p test_render.py
kubectl apply --dry-run=server -f /tmp/wfs-three-nodes.json
kubectl apply -f /tmp/wfs-three-nodes.json
kubectl -n workflow-scheduler get pods,svc,ingress,endpointslices
```

若首次 dry-run 时命名空间尚未建立，先由集群管理员创建命名空间并预置上述资源。Ingress 前端提供页面、下载和节点控制接口。产物 HTTPS 服务仅暴露在集群内部。

使用本平台专用的命名空间。控制器通过 `wfs-control` 创建、读取和删除 Job 与每次运行的参数 Secret，列出 Pod、读取 Pod 日志。Secret 按运行 ID 动态命名，这个 Role 的 `get` 和 `delete` 适用于整个命名空间，也涵盖平台凭据。只授权受信任的运维人员修改控制器、部署工作负载或进入控制 Pod；其他应用和团队的凭据放在各自的命名空间。

业务 Job 使用无 RoleBinding 的 `wfs-task`，关闭 API Token 挂载，只注入本次运行的参数 Secret 和获准的业务连接。其卷限于指定版本、本次输出、临时目录及该任务获准的检查点。GitLab、节点 mTLS、平台数据库凭据都保存在平台组件。任务仓库维护员按平台内任务授权发布，无需 Kubernetes 命名空间写权限。

1. 核对三个节点服务正常，控制 Service 只有一个就绪端点，另外两个控制候选处于等待状态。备用 Pod 的 readiness 失败符合设计；请勿按备用未 Ready 自动重启它们。
2. 用可重复执行的报表在页面投产一次。让 C 离线，确认 A、B 就绪后可以激活；C 恢复时查看其同步容器日志，确认本地版本追平。核对三台节点下载的包摘要。
3. 对试点任务分别触发定时和手动执行，并核对 Job 实际落点、版本、取消和日志。中断活动控制器，等待租约接管与 Service 端点切换；确认原执行记录关联到原 Job。
4. 用相同文件名并发生成报表，核对两个执行 ID 各自的文件。C 离线、B 取得完整副本后关闭 A，再恢复 C；从现有执行详情下载，逐份比对摘要。归档前发生硬盘故障的产物应明确显示缺失。
5. 中止灰度时先停止新触发，核对和排空相关 Job，再退回单机执行。保留各节点磁盘、数据库和版本包，继续提供历史文件和审计。

## 本地三节点验收

在项目根目录使用本地 Linux 容器模式的 Docker Engine 或 Docker Desktop，以及已安装项目测试依赖的 Python。K3s 节点使用特权 Docker 容器，自建网络内运行一个 server 和两个 agent。首次运行需能取得 K3s、系统 Pod 和 PostgreSQL 镜像。

```sh
docker build -t wfs:three-node-pilot .
WFS_ACCEPT_SERVER=$(python deploy/cluster/local_k3s.py create)
WFS_ACCEPT_IMAGE=$(python deploy/cluster/local_k3s.py import --server "$WFS_ACCEPT_SERVER" --image wfs:three-node-pilot)
python deploy/cluster/accept_control.py --server "$WFS_ACCEPT_SERVER" --image "$WFS_ACCEPT_IMAGE"
python scripts/accept_cluster_artifacts.py --server "$WFS_ACCEPT_SERVER" --image "$WFS_ACCEPT_IMAGE"
python deploy/cluster/local_k3s.py cleanup --server "$WFS_ACCEPT_SERVER"
```

在 PowerShell 中，前两个赋值对应 `$WFS_ACCEPT_SERVER = python deploy/cluster/local_k3s.py create` 和 `$WFS_ACCEPT_IMAGE = python deploy/cluster/local_k3s.py import --server $WFS_ACCEPT_SERVER --image wfs:three-node-pilot`。镜像重新构建后可再次运行 `import`，它会在三台节点补全并校验 Kubernetes 可直接使用的镜像摘要引用。清理前结束该环境里的验收进程；`cleanup` 只接受本工具创建且归属标签匹配的三个节点和网络。

第一项检查实际 RBAC、唯一就绪端点及活动控制 Pod 删除后的 Web/Scheduler 接管。第二项在不同节点执行 Job，故障切换后校验产物副本。每项各建临时命名空间和 PostgreSQL 测试库。现场 GaussDB、GitLab 部署令牌、Ingress 证书和节点持久盘需用上述现场流程单独验收。任务仓和平台仓的连接、迁仓确认和回滚步骤见[双仓配置](../../docs/gitlab-updates.md)。

## 本机交互演示

交互演示通过本机三节点 K3s、专用 PostgreSQL 和 GitLab 兼容的示例任务源运行。浏览器访问 `http://127.0.0.1:18018/admin/#gitlab`。使用 `data/cluster-demo/login.json` 中的独立演示账号登录。该文件包含密码，保留在本机。

演示节点共用同一台 Docker 虚拟机。总览分别读取各节点容器的 cgroup CPU 用量和内存工作集。容器没有独立限额时，百分比按虚拟机容量换算。

在项目根目录的 PowerShell 中运行：

```powershell
docker build -t wfs:three-node-demo .
$demoServer = python deploy/cluster/local_k3s.py create --web-port 18018
$demoImage = python deploy/cluster/local_k3s.py import --server $demoServer --image wfs:three-node-demo
python deploy/cluster/demo_services.py --server $demoServer --image $demoImage
python deploy/cluster/check_demo.py --prepare
```

在「代码更新 → 待审查任务」选择 `daily_report`，获取版本并查看差异，完成依赖检查后确认发布。版本抽屉会显示就绪节点数。在「任务列表」手动运行此任务，再打开「输出文件」，查看 `report.csv`、`summary.json` 和产物副本数。需核对三台节点磁盘上的文件时，从项目目录运行 `python deploy/cluster/check_demo.py`。带 `--smoke` 则只投产并执行独立的 `smoke_report` 验收任务。
