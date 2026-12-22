# Linux 云主机安全加固与容器化监控实战（ops-monitor）

基于 Ubuntu 24.04 LTS（2 vCPU / 4 GB RAM 云主机）从零搭建的安全加固与容器化监控实验项目，涵盖 **SSH/UFW/fail2ban 纵深防御**、**Docker Compose 一键编排监控栈（Nginx + Prometheus + Node Exporter + Nginx Exporter + Grafana）**、**SSH 隧道安全访问**，以及 **Python 3 正则日志分析脚本**。

---

## 1. 架构与安全边界设计

```mermaid
flowchart LR
    User["公网访客浏览器"] -->|HTTP 80| Nginx["ops-nginx (80 对外 / 8080 仅内网)"]
    Ops["运维本地电脑 (PowerShell)"] -->|SSH 22 ed25519| SSHD["sshd + fail2ban (systemd)"]
    Ops -.->|SSH -L 隧道加密转发| Prom["ops-prometheus (127.0.0.1:9090)"]
    Ops -.->|SSH -L 隧道加密转发| Graf["ops-grafana (127.0.0.1:3000)"]

    subgraph Docker["Docker 内部桥接网络 (monitor-net)"]
        Nginx -->|8080 /stub_status| NgxExp["ops-nginx-exporter (9113 无宿主机映射)"]
        Host["宿主机 /proc /sys /"] -->|只读挂载| NodeExp["ops-node-exporter (9100 无宿主机映射)"]
        Prom -->|15s Pull| NgxExp
        Prom -->|15s Pull| NodeExp
        Graf -->|Docker 内网 DNS http://prometheus:9090| Prom
    end
```

### 端口暴露矩阵

| 组件 | 宿主机监听地址 | 外部是否可达 | 安全说明 |
| :--- | :--- | :--- | :--- |
| SSH (`sshd`) | `0.0.0.0:22` | 允许（UFW 放行） | 仅允许普通用户 `ed25519` 公钥登录，禁用密码与 `root` 直接登录，叠加 `fail2ban` |
| Nginx Web | `0.0.0.0:80` | 允许（UFW 放行） | 对外提供静态页，业务日志挂载落盘供分析脚本读取 |
| Nginx `/stub_status` | 仅容器内 `8080` | 不可达 | 不做 `ports` 映射，且配置 `access_log off` 避免采集请求污染访问日志 |
| Node / Nginx Exporter | 无宿主机映射 | 不可达 | 仅在 `monitor-net` 内部被 Prometheus 拉取 |
| Prometheus | `127.0.0.1:9090` | 不可达 | 显式绑定回环地址，规避 Docker 自动写 `iptables` 绕过 UFW 的风险 |
| Grafana | `127.0.0.1:3000` | 不可达 | 显式绑定回环地址，仅通过本地 SSH `-L` 隧道访问 |

---

## 2. 目录结构

```text
ops-monitor/
├── docker-compose.yml               # 5 容器监控栈编排文件
├── hardening/
│   ├── 01-hardening.conf            # OpenSSH 加固 drop-in 配置参考
│   └── sshd.local                   # fail2ban Ubuntu 24.04 systemd 后端配置参考
├── nginx/
│   ├── conf.d/default.conf          # 80 业务站 + 8080 内部 stub_status + 双路日志
│   ├── html/index.html              # 静态演示页面
│   └── logs/                        # 容器运行期挂载日志目录（已被 .gitignore 忽略）
├── prometheus/
│   └── prometheus.yml               # 15s 采集配置（prometheus / node-exporter / nginx-exporter）
├── scripts/
│   ├── analyze_nginx_log.py         # Python 3 Nginx 日志正则统计脚本
│   └── sample_access.log            # 脱敏示例日志（全部使用 RFC 5737 测试网段 IP）
└── docs/images/                     # 脱敏后的 Prometheus / Grafana 监控截图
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
git clone <YOUR_REPO_URL> ops-monitor
cd ops-monitor
docker compose up -d
docker compose ps
sudo ss -tlnp | grep -E ':(22|80|3000|9090)\b'
```

### 4.2 本地建立 SSH 隧道访问监控后台

在本地 Windows PowerShell（或 Linux/macOS 终端）执行（将 `<SERVER_IP>` 替换为服务器地址）：

```powershell
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=60 `
  -i "$HOME\.ssh\id_ed25519_lab" `
  -L 127.0.0.1:3000:127.0.0.1:3000 `
  -L 127.0.0.1:9090:127.0.0.1:9090 `
  ops@<SERVER_IP>
```

保持隧道窗口开启后，在本机浏览器访问：
- **Prometheus Targets**：`http://127.0.0.1:9090/targets`（确认 3 个目标均为 `UP`）
- **Grafana**：`http://127.0.0.1:3000`
  - 添加 Prometheus 数据源，URL 填 Docker 内网地址 **`http://prometheus:9090`**
  - 导入官方社区大盘 ID **`1860`**（Node Exporter Full）和 **`12708`**（NGINX Prometheus Exporter）

---

## 5. Nginx 访问日志分析脚本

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

## 6. 监控效果展示（已脱敏）

### Prometheus 采集状态（全部 Target UP）
![Prometheus Targets](docs/images/prometheus-targets.png)

### Grafana 宿主机监控（Node Exporter Full - ID 1860）
![Grafana Node Exporter](docs/images/grafana-node-exporter.png)

### Grafana Nginx 监控（NGINX Exporter - ID 12708）
![Grafana NGINX Exporter](docs/images/grafana-nginx-exporter.jpg)

---

## 7. 实战踩坑与排障复盘

1. **OpenSSH `50-cloud-init.conf` 优先级覆盖**：Ubuntu 24.04 云镜像在 `/etc/ssh/sshd_config` 顶部就 `Include /etc/ssh/sshd_config.d/*.conf`，且 OpenSSH 遵循“先匹配优先生效”原则。直接改主文件末尾会被 `50-cloud-init.conf` 覆盖；改为写入 `01-hardening.conf` 并用 `sshd -T` 验证最终生效值。
2. **Ubuntu 24.04 默认无 `/var/log/auth.log`**：精简云镜像未预装 `rsyslog`，`fail2ban` 读传统日志路径会启动失败。需安装 `python3-systemd` 并在 `sshd.local` 中显式配置 `backend = systemd` 直连 `systemd-journald`。
3. **Docker 端口映射绕过 UFW**：Docker 通过写入内核 `iptables` 转发规则暴露 `"3000:3000"`，即使 UFW 禁止 3000 端口公网仍可直连。通过在 `docker-compose.yml` 中显式写 `"127.0.0.1:3000:3000"` 并用 `ss -tlnp` 验证监听地址，彻底杜绝监控后台公网暴露。
4. **公网畸形请求导致日志 `split()` 列错位**：第一版日志脚本按空格 `line.split()` 取第 9 列状态码，在真实公网日志中出现 `"-"` 异常状态码。排查发现是外部扫描器向 80 端口发送了非标准探测包和 TLS 握手字节（`400` 响应，请求行不含空格），导致列下标整体偏移；第二版改用正则捕获组 `r'^(\S+) \S+ \S+ \[[^\]]+\] "([^"]*)" (\d{3}) '` 并增加 `errors="replace"`，解析准确率达到 100%。
