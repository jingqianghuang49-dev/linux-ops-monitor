# 灰度发布后，为什么只有部分请求返回 502？

值班时，你收到 `HomepageHigh5xx` 告警。Nginx 状态页可用，自己打开首页也可能一切正常。先想一想，下一步查哪个维度，能最快缩小影响范围？

![灰度发布时两组请求的失败比例和恢复时间线](../../docs/images/canary-502.png)

## 本地复现

准备 Linux 或 WSL2、Python 3.9+、Docker Engine 和 Compose V2。先确认 Docker 连接的是本机 Unix socket。从仓库根目录执行以下命令，基础栈可以保持原状。

```bash
# 首次使用时下载缺少的镜像。已有镜像直接复用。
docker compose -f drills/canary/compose.yml config --images | sort -u |
while IFS= read -r image; do
  docker image inspect "$image" >/dev/null 2>&1 || docker pull "$image" || exit 1
done
python3 drills/canary/run.py
```

想保留逐轮结果，可改用 `python3 drills/canary/run.py --report /tmp/canary-502.json`。输出路径必须尚不存在。运行约一分钟，终端最后显示 `PASS` 才算验收通过。

- 脚本新建随机命名的 Compose 项目，只用内部网络，宿主机没有映射端口。通知仅发往本次启动的[本地 Webhook](../../scripts/webhook_receiver.py)。
- 独立 [QuickPizza](https://github.com/grafana/quickpizza) 实例处理真实首页请求。探针每轮带着 `X-Cohort` 请求头发出 3 个正常请求和 1 个灰度请求。HTTP 200 的内容还必须包含 QuickPizza 标记。
- 两个 Nginx 上游起初都指向 `pizza:3333`。故障仅修改临时 Nginx 容器内的灰度端口为 `3999`，经 `nginx -t` 后平滑加载。收到触发通知后，脚本切回 `3333`，再等待恢复通知和完整的零错误窗口。
- 这里使用固定的合成流量模拟分组，用同一个后端隔离路由变量。25% 代表本次探测请求中的比例，不能据此推算真实用户数。实验没有模拟支付、数据写入或多副本扩缩容。

## GitHub Actions 验收

[Monitoring CI](../../.github/workflows/ci.yml) 中的 `QuickPizza canary drill` 在独立的 Ubuntu 运行器上执行同一份 `run.py`。演练使用内部网络和临时数据卷，无需外部节点、邮件账号或仓库密钥。

- **通过** · Summary 展示本轮实测的分组请求数、502 比例、首次失败、告警送达、请求恢复和恢复通知时间。比较不同运行时，请以每次的实际采样轮数为准。
- **失败** · 打开任务中首个失败的步骤。镜像准备失败先查镜像可用性。演练失败先看规则测试输出或最后一个探针记录，再核对是否出现 `Cleaned up`。任一步骤失败都会使任务失败。

## 下载复盘图与报告

登录 GitHub，进入 **Actions → Monitoring CI → 具体运行 → Summary**，点击“下载复盘图与离线报告”，或在 **Artifacts** 下载 `quickpizza-review-运行编号-尝试次数`。每次重跑单独命名，保留 7 天。解压后可以直接打开以下文件。

- `chart.svg` 是可缩放的独立复盘图，比较每轮实际错误率与 Prometheus 的 16 秒滚动比例。
- `report.html` 内嵌同一张图，包含影响范围、定位与回滚、改进建议。展开底部的探测数据查看逐轮结果，离线也能使用。

只有演练通过且两份文件都生成后才上传。原始 JSON 留在运行器临时目录，上传清单仅包含上述两份文件。若生成或上传失败，任务也会失败。仓库中的示例图和 CSV 不随运行更新。

本地使用上方 `--report` 生成的 JSON 复现同一份报告。输出目录须尚不存在，生成过程只使用 Python 标准库，无需重启演练。

```bash
python3 drills/canary/report.py /tmp/canary-502.json /tmp/canary-review
python3 drills/canary/summary.py /tmp/canary-502.json
```

## 现场排查

在第二个终端进入仓库根目录，把 `PROJECT` 设为本轮终端第一行打印的完整 `ops-canary-…` 名称。脚本会自动回滚，建议提前准备好命令。

```bash
docker compose -p "${PROJECT:?请先填入本轮项目名}" -f drills/canary/compose.yml logs -f --tail 20 edge probe alert-webhook
```

| 要回答的问题 | 本次观察 | 下一步 |
| --- | --- | --- |
| Nginx 是否还能响应状态页？ | 故障期采样的 `nginx_up` 始终为 1 | 核对用户实际访问的路径 |
| 失败是否集中在某个组？ | 探针依次得到 `200 200 200 502`，最后一个为灰度组 | 按组比较上游地址和 HTTP 状态 |
| 拒绝连接发生在哪里？ | 正常组上游端口 3333 返回 200，灰度组端口 3999 返回 502，错误日志为 `Connection refused` | 对照发布前的路由和服务监听端口 |
| 为什么配置校验成功？ | `nginx -t` 接受该上游地址 | 发布前补充各分组的首页请求验证 |
| 什么时候结束处置？ | 切回 3333 后两组返回 200，告警解除，Webhook 收到恢复，滚动窗口清零 | 核对完整时间线，确认没有持续影响 |

可在演练进行时用下面的命令检查当前生成的上游配置。Ctrl+C 退出上面的日志跟踪不会中断另一个终端的演练。

```bash
docker compose -p "${PROJECT:?}" -f drills/canary/compose.yml exec -T edge grep '^upstream' /etc/nginx/conf.d/default.conf
```

## 告警依据

[探针](probe.py)只用分组和结果类型作为指标标签。[告警规则](rules.yml)在最近 16 秒内用 `increase` 估算请求数和 5xx 数量。估算请求数至少 24，且 5xx 比例连续 8 秒超过 10% 才触发。采集与评估间隔均为 2 秒，参数专为短时演练设置。该规则只检测 HTTP 5xx，探针掉线、网络中断、错误页面返回 200 等情况由演练脚本判失败，实际部署还需单独监控。

按组看失败比例时，可在这套演练的 Prometheus 中使用以下查询。分母包含该组全部探测请求。

```promql
sum by (cohort) (increase(homepage_requests_total{result="5xx"}[16s]))
/
sum by (cohort) (increase(homepage_requests_total[16s]))
```

运行时自动执行 [promtool 测试](rules.test.yml)，覆盖低流量、偶发错误、持续故障与恢复。随后用真实 HTTP 响应、Prometheus 告警状态、Nginx 上游日志和 Webhook 收件记录交叉验证。

## 一次实测 · 2026-12-28 UTC

| 时间 | 观测事件 |
| --- | --- |
| 11:20:06 | 首轮出现 502，正常组三次均为 200 |
| 11:20:13 | 探针首次读到 Pending |
| 11:20:21 | 探针首次读到 Firing |
| 11:20:22 | 本地 Webhook 收到 FIRING |
| 11:20:25 | 回滚后首次四次请求均为 200，此时滚动错误比例仍为 25% |
| 11:20:35 | 探针读到比例降至约 8.9%，告警已解除 |
| 11:20:37 | 本地 Webhook 收到 RESOLVED |

[逐轮采样记录](evidence.csv)共 58 轮。请求时间按一轮结束记录，通知时间取自接收器，精度到秒。冷启动时尚无数据的字段留空。图中红线是每轮的实际比例，蓝线是 Prometheus 估算的滚动比例。回滚后旧的 502 仍在窗口内，所以业务恢复与告警解除有时间差。采集、评估和通知分组也会影响每次的时间与请求数量。

## 回滚与清理

[运行脚本](run.py)使用 `finally` 回滚路由并清理本轮容器、网络和临时卷，失败或正常 Ctrl+C 中断也会尝试清理。意外断电或强制终止后，先用 `docker compose ls -a` 找到本轮项目，核对名称和下方 `ps` 列表，只清理确认属于本轮的资源。

```bash
docker compose -p "${PROJECT:?}" -f drills/canary/compose.yml ps -a
# 确认项目名与本轮输出一致，且只有演练容器后执行
docker compose -p "${PROJECT:?}" -f drills/canary/compose.yml down --volumes
```
