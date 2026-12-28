# Linux 云主机安全加固与容器化监控告警平台（ops-monitor）

基于 Ubuntu 24.04 LTS（云主机 + 本地 WSL2 Ubuntu 24.04）从零搭建的安全加固与容器化监控告警实战项目，涵盖 **SSH / UFW / fail2ban 纵深防御**、**Docker Compose 一键编排 7 容器监控告警闭环（Nginx + Prometheus + Node Exporter + Nginx Exporter + Alertmanager + Python Webhook + Grafana）**、**SSH `-L` 隧道安全访问**、**故障注入与恢复演练**，以及 **Python 3 正则日志分析脚本**。

---

## 1. 架构与安全边界设计

```mermaid
flowchart LR
    User["公网访客浏览器"] -->|HTTP 80| Nginx["ops-nginx (80 对外 / 8080 仅内网)"]
    Ops["运维本地电脑 (PowerShell)"] -->|SSH 22 ed25519| SSHD["sshd + fail2ban (systemd)"]
    Ops -.->|SSH -L 隧道| Prom["ops-prometheus (127.0.0.1:9090)"]
    Ops -.->|SSH -L 隧道| AM["ops-alertmanager (127.0.0.1:9093)"]
    Ops -.->|SSH -L 隧道| Graf["ops-grafana (127.0.0.1:3000)"]

    subgraph Docker["Docker 自定义桥接网络 (monitor-net / 内置 DNS 127.0.0.11)"]
        Nginx -->|8080 /stub_status| NgxExp["ops-nginx-exporter (9113 无宿主机映射)"]
        Host["宿主机 /proc /sys /"] -->|只读挂载| NodeExp["ops-node-exporter (9100 无宿主机映射)"]
        Prom -->|15s Pull| NgxExp
        Prom -->|15s Pull| NodeExp
        Prom -->|评估告警规则 Firing| AM
        AM -->|分组/去重 POST JSON + send_resolved| Webhook["ops-alert-webhook (5001 无宿主机映射)"]
        Graf -->|http://prometheus:9090| Prom
    end
```

### 端口暴露矩阵

| 组件 | 宿主机监听地址 | 外部是否可达 | 安全说明 |
| :--- | :--- | :--- | :--- |
| SSH (`sshd`) | `0.0.0.0:22` | 允许（UFW 放行） | 仅允许普通用户 `ed25519` 公钥登录，禁用密码与 `root` 直接登录，叠加 `fail2ban` |
| Nginx Web | `0.0.0.0:80` | 允许（UFW 放行） | 对外提供静态页，业务日志挂载落盘供分析脚本读取 |
| Nginx `/stub_status` | 仅容器内 `8080` | 不可达 | 不做 `ports` 映射，且配置 `access_log off` 避免采集请求污染访问日志 |
| Node / Nginx Exporter | 无宿主机映射 | 不可达 | 仅在 `monitor-net` 内部被 Prometheus 拉取 |
| Alert Webhook 接收器 | 无宿主机映射 | 不可达 | 仅在 `monitor-net` 内部监听 `5001`，接收 Alertmanager HTTP POST 通知 |
| Prometheus | `127.0.0.1:9090` | 不可达 | 显式绑定回环地址，规避 Docker 写入 `PREROUTING → DOCKER → FORWARD` 绕过 UFW |
| Alertmanager | `127.0.0.1:9093` | 不可达 | 显式绑定回环地址，仅通过本地 SSH `-L` 隧道访问 |
| Grafana | `127.0.0.1:3000` | 不可达 | 显式绑定回环地址，仅通过本地 SSH `-L` 隧道访问 |

---

## 2. 目录结构

```text
ops-monitor/
├── docker-compose.yml               # 7 容器监控告警闭环编排文件
├── alertmanager/
│   └── alertmanager.yml             # Alertmanager 分组、去重、路由与恢复通知配置
├── hardening/
│   ├── 01-hardening.conf            # OpenSSH 加固 drop-in 配置参考
│   └── sshd.local                   # fail2ban Ubuntu 24.04 systemd 后端配置参考
├── nginx/
│   ├── conf.d/default.conf          # 80 业务站 + 8080 内部 stub_status + 双路日志
│   ├── html/index.html              # 静态演示页面
│   └── logs/                        # 容器运行期挂载日志目录（已被 .gitignore 忽略）
├── prometheus/
│   ├── prometheus.yml               # 15s 采集配置 + Alertmanager 接入 + 规则加载
│   └── rules/
│       └── alerts.yml               # NginxDown 与 HostHighCpuUsage 告警规则
├── scripts/
│   ├── analyze_nginx_log.py         # Python 3 Nginx 日志正则统计脚本
│   ├── sample_access.log            # 脱敏示例日志（全部使用 RFC 5737 测试网段 IP）
│   └── webhook_receiver.py          # 零依赖 Python 3 Alertmanager Webhook 接收器
└── docs/images/                     # 脱敏后的监控大盘与告警演练截图
```

---

## 3. 安全加固步骤摘要

1. **最小权限账户**：创建带 `sudo` 权限的普通运维用户（如 `ops`），为实验生成独立的 `ed25519` 密钥对，配置 `~/.ssh` (`700`) 与 `authorized_keys` (`600`)。
2. **OpenSSH 加固**：将 [`hardening/01-hardening.conf`](hardening/01-hardening.conf) 放置于 `/etc/ssh/sshd_config.d/01-hardening.conf`（权限 `600`），通过 `sshd -t` 校验语法、`sshd -T` 确认生效值后再 `systemctl reload ssh`，全程保留原会话并在新窗口验证。
3. **UFW 防火墙**：默认 `deny incoming`、`allow outgoing`，先显式放行 `22/tcp` 和 `80/tcp`，再 `ufw enable` 并另开窗口验证 SSH。
4. **fail2ban 入侵防御**：安装 `fail2ban` 与 `python3-systemd`，写入 [`hardening/sshd.local`](hardening/sshd.local)（`backend = systemd`、`findtime = 10m`、`maxretry = 5`、`bantime = 1h`），由 `nftables` 在内核层封禁高频爆破 IP。

---

## 4. 快速部署与 SSH 隧道访问

### 4.1 启动容器栈（Ubuntu 24.04 + Docker Engine & Compose V2）

```bash
git clone https://github.com/jingqianghuang49-dev/linux-ops-monitor.git ops-monitor
cd ops-monitor
# 若在 WSL2 环境下运行且遇到 node-exporter rslave 挂载报错，先执行：
# sudo mount --make-rshared /
docker compose up -d
docker compose ps
sudo ss -tlnp | grep -E ':(22|80|3000|9090|9093)\b'
```

离线校验 Prometheus 与 Alertmanager 配置语法：

```bash
docker exec ops-prometheus promtool check rules /etc/prometheus/rules/alerts.yml
docker exec ops-prometheus promtool check config /etc/prometheus/prometheus.yml
docker exec ops-alertmanager amtool check-config /etc/alertmanager/alertmanager.yml
```

### 4.2 本地建立 SSH 隧道访问监控与告警后台

在云主机场景下，于本地 Windows PowerShell 执行（将 `<SERVER_IP>` 替换为服务器地址）：

```powershell
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=60 `
  -i "$HOME\.ssh\id_ed25519_lab" `
  -L 127.0.0.1:3000:127.0.0.1:3000 `
  -L 127.0.0.1:9090:127.0.0.1:9090 `
  -L 127.0.0.1:9093:127.0.0.1:9093 `
  ops@<SERVER_IP>
```

保持隧道窗口开启后（若在本地 WSL2 运行可直接跳过隧道），在本机浏览器访问：
- **Prometheus Targets / Alerts**：`http://127.0.0.1:9090/targets` 与 `http://127.0.0.1:9090/alerts`
- **Alertmanager**：`http://127.0.0.1:9093`
- **Grafana**：`http://127.0.0.1:3000`
  - 添加 Prometheus 数据源，URL 填 Docker 内网地址 **`http://prometheus:9090`**
  - 导入官方社区大盘 ID **`1860`**（Node Exporter Full）和 **`12708`**（NGINX Prometheus Exporter）

---

## 5. 告警规则与故障演练闭环

### 5.1 规则设计（`prometheus/rules/alerts.yml`）

| 告警名称 | PromQL 表达式 | `for` 防抖 | 级别 | 设计说明 |
| :--- | :--- | :--- | :--- | :--- |
| `NginxDown` | `nginx_up == 0` | `30s` | `critical` | 区分业务存活指标 `nginx_up` 与采集器存活指标 `up` |
| `HostHighCpuUsage` | `100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[2m])) * 100) > 80` | `1m` | `warning` | 通过 Counter 的 `rate()` 计算最近 2 分钟宿主机平均 CPU 使用率 |

### 5.2 故障注入与恢复演练步骤

```bash
# 1. 手动停掉 Nginx 制造业务故障
docker stop ops-nginx

# 2. 等待 ~60-70s（15s 采集评估 + 30s for 防抖 + 10s group_wait），查看 FIRING 推送
docker compose logs --tail=30 alert-webhook

# 3. 恢复业务
docker start ops-nginx

# 4. 等待 ~45-60s（15s 恢复评估 + 30s group_interval），查看 RESOLVED 恢复通知
docker compose logs --tail=60 alert-webhook
```

实测 Webhook 接收器关键输出（完整呈现 `FIRING` → `RESOLVED` 闭环与精确时间节拍）：

```text
=== [2026-12-28 06:47:15 UTC] 收到 Alertmanager Webhook | 状态: FIRING | 条数: 1 ===
  - alertname=NginxDown severity=critical status=firing | summary=Nginx 服务不可用 (nginx-exporter:9113)
  (startsAt=06:47:05Z -> 命中 group_wait: 10s 后推送 | notification_reason: "first notification")

=== [2026-12-28 06:49:45 UTC] 收到 Alertmanager Webhook | 状态: RESOLVED | 条数: 1 ===
  - alertname=NginxDown severity=critical status=resolved | summary=Nginx 服务不可用 (nginx-exporter:9113)
  (endsAt=06:49:20Z -> 命中 send_resolved: true + group_interval: 30s | notification_reason: "all alerts resolved")
```

---

## 6. Nginx 访问日志分析脚本

使用标准库编写（零第三方依赖），通过正则精确提取来源 IP、请求路径与 3 位状态码，支持统计总请求数、状态码分布、Top N 来源 IP 及 Top N 的 404 异常路径：

```bash
python3 scripts/analyze_nginx_log.py scripts/sample_access.log
```

示例输出（基于脱敏测试日志）：

```text
日志文件: scripts/sample_access.log
有效请求数: 11（未匹配行数: 0）

状态码统计:
  404: 5
  200: 4
  400: 2

Top 5 来源 IP:
  172.18.0.1: 5
  198.51.100.10: 2
  203.0.113.25: 2
  192.0.2.42: 2

Top 5 的 404 路径:
  /admin/login: 2
  /favicon.ico: 1
  /not-found-1: 1
  /not-found-2: 1
```

---

## 7. 监控与告警演练效果展示（已脱敏）

### Prometheus 采集状态（全部 Target UP）
![Prometheus Targets](docs/images/prometheus-targets.png)

### Grafana 宿主机监控（Node Exporter Full - ID 1860）
![Grafana Node Exporter](docs/images/grafana-node-exporter.png)

### Grafana Nginx 监控（NGINX Exporter - ID 12708）
![Grafana NGINX Exporter](docs/images/grafana-nginx-exporter.jpg)

### 故障演练：Prometheus `NginxDown`（`PENDING` → `FIRING`）
![Prometheus Alert Pending](docs/images/prometheus-alert-pending.png)
![Prometheus Alert Firing](docs/images/prometheus-alert-firing.png)

### 故障演练：Alertmanager 活跃告警分组卡片
![Alertmanager Firing](docs/images/alertmanager-firing.png)

---

## 8. 实战踩坑与排障复盘

1. **OpenSSH `50-cloud-init.conf` 优先级覆盖**：Ubuntu 24.04 云镜像在 `/etc/ssh/sshd_config` 顶部就 `Include /etc/ssh/sshd_config.d/*.conf`，且 OpenSSH 遵循“先匹配优先生效”原则。直接改主文件末尾会被 `50-cloud-init.conf` 覆盖；改为写入 `01-hardening.conf` 并用 `sshd -T` 验证最终生效值。
2. **Ubuntu 24.04 默认无 `/var/log/auth.log`**：精简云镜像未预装 `rsyslog`，`fail2ban` 读传统日志路径会启动失败。需安装 `python3-systemd` 并在 `sshd.local` 中显式配置 `backend = systemd` 直连 `systemd-journald`。
3. **Docker 端口映射绕过 UFW**：通过 `iptables -t nat -L DOCKER -n -v` 与 `iptables -L FORWARD -n -v` 实测确认，若配置 `"3000:3000"`，公网包会在 `PREROUTING → DOCKER` 被 DNAT 改写后直接拐入 `FORWARD` 链，完全跳过 UFW 守着的 `INPUT` 链。通过在 `docker-compose.yml` 中显式写 `"127.0.0.1:3000:3000"` / `9090` / `9093` 并用 `ss -tlnp` 验证，彻底杜绝监控告警后台公网暴露。
4. **公网畸形请求导致日志 `split()` 列错位**：第一版日志脚本按空格 `line.split()` 取第 9 列状态码，在真实公网日志中出现 `"-"` 异常状态码。排查发现是外部扫描器向 80 端口发送了非标准探测包和 TLS 握手字节（`400` 响应，请求行不含空格），导致列下标整体偏移；第二版改用正则捕获组 `r'^(\S+) \S+ \S+ \[[^\]]+\] "([^"]*)" (\d{3}) '` 并增加 `errors="replace"`，解析准确率达到 100%。
5. **WSL2 根目录默认 `private` 挂载传播导致 `node-exporter` 启动失败**：在本地 WSL2 Ubuntu 24.04 复现容器栈时，`/:/rootfs:ro,rslave` 触发 `path / is mounted on / but it is not a shared or slave mount`。定位原因为 WSL2 默认以 `private` 挂载 `/`，执行 `sudo mount --make-rshared /` 后无需修改生产 Compose 配置即可正常启动。
