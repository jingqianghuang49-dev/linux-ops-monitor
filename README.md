# Linux Ops Monitor

**用 Docker Compose 复现一次 Nginx 故障，跟踪告警从触发到恢复的全过程。**

在 Ubuntu 24.04 或 WSL2 上运行 7 个容器。Prometheus 评估规则，Alertmanager 分组发送通知，Python Webhook 在本地记录结果。演练只需本机和 Docker，无需云主机或外部通知账号。

[快速开始](#快速开始) · [故障演练](#故障演练) · [架构与指标](#架构与指标) · [Grafana 看板](#grafana-看板) · [日志分析](#日志分析) · [排障笔记](#排障笔记)

**进阶演练** · [Nginx 仍为 UP，为什么 1/4 的请求返回 502？](drills/canary/README.md) 用独立的 QuickPizza 环境复现一次灰度发布故障，跟踪业务告警、定位上游端口并验证回滚。无需启动下方的基础环境。

![演练时 Prometheus 显示 NginxDown 正在告警，HostHighCpuUsage 未触发](docs/images/prometheus-alert-firing.png)

**一次本地演练的 Webhook 收件记录** · 2026-12-28，UTC，摘录自接收器日志

```diff
- 06:47:15   FIRING     NginxDown   critical
+ 06:49:45   RESOLVED   NginxDown   critical
```

两次通知相隔 2 分 30 秒。要计算业务中断时长，还需要记录业务请求首次失败和恢复成功的时间。

## 快速开始

准备一台装有 Git、Docker Engine 和 Compose V2 的 Linux 实验机，或已连接本地 Docker 的 WSL2 Ubuntu。先确认 Docker 指向实验环境，并检查 80、3000、9090、9093 端口和 `ops-*` 容器名是否已占用。

> 默认配置将 Nginx 的 80 端口发布到所有宿主机接口。仅在本机体验时，建议在启动前把 [Compose 文件](docker-compose.yml) 中的 `"80:80"` 改成 `"127.0.0.1:8088:80"`，并把下文的首页地址改为 `http://127.0.0.1:8088/`。Node Exporter 需要读取宿主机指标，挂载范围见[端口与网络](#端口与网络)。

```bash
git clone https://github.com/jingqianghuang49-dev/linux-ops-monitor.git ops-monitor
cd ops-monitor
docker compose config -q
docker compose up -d
docker compose ps
```

等服务就绪后，按下面的顺序验收。遇到挂载报错，请先看 [WSL2 排障笔记](#排障笔记)。

| 检查位置 | 正常结果 |
| --- | --- |
| `docker compose ps` | 7 个服务都在运行 |
| [Nginx 首页](http://127.0.0.1/) | 页面显示 `Nginx Running` |
| [Prometheus Targets](http://127.0.0.1:9090/targets) | Prometheus、Node Exporter 和 Nginx Exporter 三个目标均为 UP |
| [Prometheus Alerts](http://127.0.0.1:9090/alerts) | 已加载 `NginxDown` 和 `HostHighCpuUsage` 两条规则 |
| [Alertmanager](http://127.0.0.1:9093/) | 页面可访问，正常基线下没有活动告警 |

[查看采集目标实测截图](docs/images/prometheus-targets.png) · [打开自动配置的看板](#grafana-看板) · [本地运行 CI](#自动化测试)

只想先试 Python？直接用仓库里的[示例日志](#日志分析)，无需启动容器。

## 故障演练

**场景** · Nginx 无法提供页面，但 Prometheus 仍能采集 Nginx Exporter。哪个指标会先变？

仅在刚才启动的独立实验项目中执行。演练会暂时中断该项目的 Nginx 首页。先确认工作目录和 Compose 项目，准备好恢复命令 `docker compose start nginx`。

### 1. 观察正常状态

在 [Prometheus 查询页](http://127.0.0.1:9090/query) 分别查询 `up{job="nginx-exporter"}` 和 `nginx_up`。正常时两个值均为 1。另开一个终端，在同一项目目录跟踪通知：

```bash
docker compose logs -f --tail=10 alert-webhook
```

### 2. 触发告警

```bash
docker compose stop nginx
```

刷新首页，观察请求结果，再查看两个指标和 Alerts 页面。预期 `up{job="nginx-exporter"}` 仍为 1，`nginx_up` 降为 0。匹配条件持续 30 秒后，规则从 Pending 进入 Firing。首组告警还要等待 10 秒才会发送。实际收到时间也受抓取和评估时刻影响。

[查看 Pending 截图](docs/images/prometheus-alert-pending.png) · [查看 Firing 截图](docs/images/prometheus-alert-firing.png) · [查看 Alertmanager 分组](docs/images/alertmanager-firing.png)

### 3. 恢复并验收

看到 `FIRING` 后恢复 Nginx。若实验结果异常，也先恢复服务，再排查链路。

```bash
docker compose start nginx
docker compose ps nginx
```

依次确认首页重新可访问、`nginx_up` 回到 1、Prometheus 规则回到 Inactive、Webhook 收到 `RESOLVED`。按 Ctrl+C 退出日志跟踪。

| 2026-12-28 实测时间（UTC） | 事件 |
| --- | --- |
| 06:47:05 | 告警载荷中的 `startsAt` |
| 06:47:15 | Webhook 收到 `FIRING` |
| 06:49:20 | 恢复载荷中的 `endsAt` |
| 06:49:45 | Webhook 收到 `RESOLVED` |

演练结束后，若要关闭本实验栈，可在项目目录运行 `docker compose down`，保留命名卷中的数据。

### 4. 进阶选做 · 灰度发布后出现部分 502

如果状态页仍能正常采集，`NginxDown` 就不会触发。独立演练中的探针每轮访问 4 次 QuickPizza 首页，按正常组和灰度组分别统计。下图记录了本地一次实测，故障期间正常组 60 次请求全部成功，灰度组 20 次请求全部失败。

![QuickPizza 灰度发布演练，业务请求先恢复，Prometheus 错误比例随后回落](docs/images/canary-502.png)

[复现步骤与排障手册](drills/canary/README.md) · [告警规则](drills/canary/rules.yml) · [逐轮实测数据](drills/canary/evidence.csv)

## 架构与指标

```text
Prometheus ──抓取──► Nginx Exporter ──读取──► Nginx /stub_status
     │
     ├──────抓取──► Node Exporter ───读取──► Linux 主机指标
     │
     └──────告警──► Alertmanager ────POST──► Python Webhook

Grafana ────查询──► Prometheus
```

**为什么两个指标会不一致？** `up` 表示 Prometheus 能否抓取目标，`nginx_up` 表示 Exporter 最近一次能否采集 Nginx 状态页。如果 Exporter 自身掉线，`nginx_up` 可能缺失，单靠 `nginx_up == 0` 会漏报。即便两个指标都为 1，也需要额外的业务请求来验证页面内容。

| 规则 | 条件 | 持续时间 | 等级 |
| --- | --- | --- | --- |
| `NginxDown` | `nginx_up == 0` | 30 秒 | critical |
| `HostHighCpuUsage` | 最近 2 分钟各 CPU 核心的平均非空闲比例超过 80% | 1 分钟 | warning |

[Prometheus](prometheus/prometheus.yml) 每 15 秒采集并评估一次[告警规则](prometheus/rules/alerts.yml)。[Alertmanager](alertmanager/alertmanager.yml) 按告警名和级别分组，首次等待 10 秒，组更新间隔 30 秒，重复提醒间隔 5 分钟。`send_resolved: true` 启用恢复通知。[Python 接收器](scripts/webhook_receiver.py) 把通知写到容器日志。

在已运行的实验容器中验证配置：

```bash
docker compose exec prometheus promtool check rules /etc/prometheus/rules/alerts.yml
docker compose exec prometheus promtool check config /etc/prometheus/prometheus.yml
docker compose exec alertmanager amtool check-config /etc/alertmanager/alertmanager.yml
```

## Grafana 看板

首次运行 `docker compose up -d` 后，登录 [Grafana](http://127.0.0.1:3000/)，在 **Dashboards → Ops Monitor** 中打开以下两张看板。首次启动时，速率图需要至少两次采样才有数据。

| 自动加载的看板 | 实测截图 | 观察重点 |
| --- | --- | --- |
| [Linux · 主机资源](http://127.0.0.1:3000/d/ops-linux/linux) | [查看截图](docs/images/ops-linux.png) | CPU、内存、根分区、负载与网络吞吐 |
| [Nginx · 流量与采集](http://127.0.0.1:3000/d/ops-nginx/nginx) | [查看截图](docs/images/ops-nginx.png) | 对比 Exporter 和状态页的可用性，观察请求速率与连接状态 |

![本地测试流量上升后回落，Exporter 和 Nginx 状态页均为 UP](docs/images/ops-nginx.png)

Grafana 从[配置目录](grafana/provisioning)加载数据源 `Ops Monitor Prometheus`，通过 `http://prometheus:9090` 在容器网络中查询 Prometheus。两张[看板](grafana/dashboards)固定引用 UID `ops-prometheus`，每 15 秒刷新。要自定义看板，请编辑 JSON 或另存为副本。已有部署升级前先备份 Grafana 数据卷，确认同名数据源和 UID 没有冲突，再执行 `docker compose up -d --no-deps grafana` 应用新挂载。

在 WSL2 中，主机指标反映 Docker 所在的 Linux 环境。CPU 图按非空闲 CPU 时间占总采样 CPU 时间的比例计算，以适应虚拟化环境的计时偏差。现有 CPU 告警按空闲时间速率计算，两者可能有差异。

需要更多细节时，可手动导入社区看板 [Node Exporter Full · 1860](docs/images/grafana-node-exporter.png) 和 [NGINX Exporter · 12708](docs/images/grafana-nginx-exporter.jpg)，选择自动创建的数据源。

## 自动化测试

[Monitoring CI](.github/workflows/ci.yml) 在推送、拉取请求或手动触发时并行运行两个任务。两项都通过，整次工作流才会成功。

| 任务 | 验收内容 |
| --- | --- |
| `test` | 日志分析、Webhook、基础栈的告警规则和 Grafana 查询 |
| `QuickPizza canary drill` | [灰度演练](drills/canary/README.md)仅让灰度组出现 502，核对告警送达、路由回滚和恢复通知 |

在 GitHub 的 **Actions → Monitoring CI → 具体运行 → Summary** 查看本轮失败率和事件时间线。登录 GitHub 后，可从摘要里的下载链接或 **Artifacts** 中的 `quickpizza-review-运行编号-尝试次数` 下载 [SVG 复盘图与离线 HTML 报告](drills/canary/README.md#下载复盘图与报告)。压缩包保留 7 天。上方复盘图保留的是一次本地实测。

本地使用 Linux、Python 3.9+、Docker 和 Compose 2.24.4 及以上版本。从仓库根目录运行基础测试，再按[演练手册](drills/canary/README.md#本地复现)单独复现灰度故障。

```bash
python3 -m unittest discover -s tests -v
bash tests/integration.sh
```

- Python 测试覆盖示例日志、异常请求行，以及 Webhook 接收触发和恢复通知。
- 集成测试校验 Compose、Nginx、Prometheus、Alertmanager 配置，用合成时间序列验证告警状态，再通过 Grafana 逐条执行看板查询，检查实际返回值。
- [测试覆盖配置](tests/compose.test.yml) 使用独立项目名、临时卷和随机回环端口。测试时根文件系统以普通只读方式挂载，兼容挂载传播模式为 private 的运行器。退出时清理本轮测试资源。

## 日志分析

脚本用 Python 3 标准库解析 Nginx Combined 访问日志，统计状态码、来源 IP 和最常见的 404 路径。

```bash
python3 scripts/analyze_nginx_log.py scripts/sample_access.log
```

仓库样例包含 11 条有效请求，未匹配 0 条。状态码分布为 404 共 5 条、200 共 4 条、400 共 2 条。访问次数最多的 404 路径是 `/admin/login`，出现 2 次。

最初我用空格切分整行，再按固定下标取状态码。遇到请求行只有短横线的异常记录时，字段位置发生偏移。现在脚本先匹配引号包围的请求行和随后的三位状态码，再分析请求路径，并单独统计未匹配行。

[分析脚本](scripts/analyze_nginx_log.py) · [示例日志](scripts/sample_access.log) · [Nginx 日志配置](nginx/conf.d/default.conf)

## 端口与网络

| 服务 | 默认宿主机绑定 | 用途 |
| --- | --- | --- |
| Nginx | `80:80` | 静态业务首页 |
| Prometheus / Alertmanager / Grafana | 回环地址上的 `9090` / `9093` / `3000` | 本机访问管理页面 |
| Nginx 状态页、两个 Exporter、Webhook | 无宿主机端口映射 | 在 Compose 网络中使用 `8080`、`9113`、`9100`、`5001` |

[Compose 配置](docker-compose.yml) 让 Node Exporter 使用宿主机 PID 命名空间，只读挂载 `/proc`、`/sys` 和根文件系统。Nginx 的状态页关闭访问日志，避免 Prometheus 的定时采集干扰业务访问统计。

在我的云主机实验中，Docker 发布的端口经过 DNAT 后走 FORWARD 转发路径，单查 UFW 的 INPUT 规则会漏掉这类流量。因此我把三个管理页面显式绑定到 `127.0.0.1`，并核对实际端口映射。

### 云主机访问与加固

本地 WSL2 实验可跳过本节。在自己的远端 Ubuntu 实验机上，可从 Windows PowerShell 建立 SSH 隧道。替换示例密钥路径、用户名和主机地址，确保本地端口空闲。

```powershell
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=60 `
  -i "$HOME\.ssh\id_ed25519_lab" `
  -L 127.0.0.1:3000:127.0.0.1:3000 `
  -L 127.0.0.1:9090:127.0.0.1:9090 `
  -L 127.0.0.1:9093:127.0.0.1:9093 `
  ops@<SERVER_IP>
```

保持窗口开启，用完按 Ctrl+C。云主机上的 SSH、UFW 和 fail2ban 需另行配置。先保留现有会话，备份配置、确认回退方法，并用新窗口验证可用的普通 sudo 用户和密钥登录。调整防火墙前要确认实际 SSH 端口已放行。

## 排障笔记

| 现象 | 排查和处理 |
| --- | --- |
| 修改 SSH 配置后，实际认证方式仍和预期不同 | 检查 `Include` 的加载顺序。实验机上用 [01-hardening.conf](hardening/01-hardening.conf) 提前设置密钥登录策略，先用 `sshd -t` 检查语法，再用 `sshd -T` 核对生效值。 |
| Ubuntu 云镜像缺少 `/var/log/auth.log` | 确认 SSH 事件写入 journal 后，为 fail2ban 配置 [systemd 后端](hardening/sshd.local)。示例设为 10 分钟内失败 5 次，封禁 1 小时。 |
| WSL2 启动 Node Exporter 时报告挂载传播错误 | 用 `findmnt -o TARGET,PROPAGATION /` 检查 Docker 所在 Linux 环境的根挂载点。若为 private，核对 `/:/rootfs:ro,rslave` 的兼容性。原实验调整了根挂载传播模式，这会影响整个环境，复现前需评估范围。 |
| 端口仍可从外部访问 | 先确认 Docker 发布地址，再排查转发路径。见[端口与网络](#端口与网络)。 |
| 状态码统计错位 | 用异常行对照请求格式，记录未匹配样本。见[日志分析](#日志分析)。 |
