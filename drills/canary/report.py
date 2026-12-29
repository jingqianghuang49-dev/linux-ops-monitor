"""Create an offline incident report from run.py's verified, sanitized samples."""
import argparse
from datetime import datetime, timezone
from html import escape
import json
import os
from pathlib import Path
import re


RATIO = "homepage:errors:ratio16s"
INK, MUTED = "#122b3e", "#49647a"
RED, BLUE, GREEN = "#c34226", "#235dc6", "#007b65"
FONT = "Segoe UI,Microsoft YaHei,PingFang SC,Noto Sans CJK SC,sans-serif"


def stamp(t, fmt="%H:%M:%S"):
    return datetime.fromtimestamp(t, timezone.utc).strftime(fmt)


def source():
    run = os.getenv("GITHUB_RUN_NUMBER", "")
    attempt = os.getenv("GITHUB_RUN_ATTEMPT", "")
    sha = os.getenv("GITHUB_SHA", "")
    if (re.fullmatch("[0-9]+", run) and re.fullmatch("[0-9]+", attempt)
            and re.fullmatch("[0-9a-f]{40}", sha)):
        return f"Actions #{run}.{attempt}  /  {sha[:7]}"
    return "本地演练"


def analyze(report):
    # Check the data we publish. Upstream log and delivery checks belong to run.py.
    rows, notices = report["rounds"], report["notifications"]
    a, b = report["first_bad"], report["first_good"]
    if not 12 <= a < b <= len(rows) - 12:
        raise ValueError("Invalid incident boundaries")
    for i, row in enumerate(rows):
        if i and row["t"] < rows[i - 1]["t"]:
            raise ValueError("Samples out of order")
        if row["codes"] != [200, 200, 200, 502 if a <= i < b else 200]:
            raise ValueError("Unexpected cohort results")
        if RATIO in row and not 0 <= row[RATIO] <= 1:
            raise ValueError("Invalid 5xx ratio")
        if i >= a - 3 and (row.get("nginx_up") != 1 or row.get("up") != 1 or RATIO not in row):
            raise ValueError("Missing or unhealthy scrape")
    start, restored = rows[a]["t"], rows[b]["t"]
    fired, cleared = notices.get("FIRING", 0), notices.get("RESOLVED", 0)
    if not start < fired < restored < cleared or rows[-1][RATIO] != 0 or rows[-1].get("alert"):
        raise ValueError("Unverified alert or recovery")
    events = [("首次出现 502", start), ("告警送达", fired),
              ("请求恢复", restored), ("恢复通知送达", cleared)]
    return rows, events, rows[a:b]


def chart(rows, events, incident):
    """Draw step series on a time axis. Missing warm-up samples stay blank."""
    left, right, bottom = 101, 1060, 452
    t0, t1 = rows[0]["t"], rows[-1]["t"]
    ceiling = max(0.30, max(r.get(RATIO, 0) for r in rows))

    def x(t):
        return left + (right - left) * (t - t0) / (t1 - t0)

    def y(value):
        return bottom - 168 * value / ceiling

    def label(px, py, text, size=16, color=INK, weight=400, align="start"):
        parts.append(f'<text x="{px:.1f}" y="{py}" font-size="{size}" fill="{color}" '
                     f'font-weight="{weight}" text-anchor="{align}">{escape(str(text))}</text>')

    def rect(px, py, w, h, color):
        parts.append(f'<rect x="{px:.1f}" y="{py}" width="{w:.1f}" height="{h}" fill="{color}"/>')

    n = len(incident)
    stable = [code for r in incident for code in r["codes"][:3]]
    canary = [r["codes"][3] for r in incident]

    def stats(title, codes, color):
        failed = codes.count(502)
        return title, f"{failed / len(codes):.0%}", f"{failed} / {len(codes)} 次", color

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1120 650" width="1120" height="650" '
        f'font-family="{FONT}" role="img" aria-labelledby="title desc">',
        '<title id="title">QuickPizza 灰度发布故障复盘</title>',
        f'<desc id="desc">正常组无失败，灰度组 {n} 次均为 502。回滚后错误率恢复至零。</desc>',
    ]
    rect(0, 0, 1120, 650, "#ffffff")
    for i, color in enumerate([GREEN, GREEN, GREEN, RED]):
        rect(44 + i * 10, 31, 7, 15, color)
    label(96, 45, "QUICKPIZZA    /    CANARY DRILL", 15, GREEN, 700)
    label(1074, 45, f"{source()}     ·     {stamp(t0, '%Y-%m-%d')} UTC", 16, MUTED, 500, "end")
    label(44, 95, "灰度路由端口错误，四分之一的请求返回 502", 32, INK, 700)
    rect(44, 118, 1032, 97, "#f2f6f8")
    for i, (title, value, note, color) in enumerate([
        stats("故障期总失败率", stable + canary, RED),
        stats("正常组失败率", stable, GREEN),
        stats("灰度组失败率", canary, RED),
        ("Nginx 状态页", "UP", "故障期持续可用", GREEN),
    ]):
        px = 66 + 258 * i
        if i:
            rect(px - 22, 139, 1, 54, "#d4dfe6")
        label(px, 149, title, 16, MUTED)
        label(px, 194, value, 34, color, 700)
        label(px + (108 if i == 2 else 87), 191, note, 16, MUTED)
    label(44, 254, "首页 5xx 比例", 20, INK, 700)
    for px, name, color in [(446, "每轮实测", RED), (610, "Prometheus 近 16 秒", BLUE),
                            (896, "告警阈值 10%", MUTED)]:
        rect(px, 246, 25, 3, color)
        label(px + 35, 254, name, 16, MUTED)
    start, finish = x(events[0][1]), x(events[2][1])
    rect(start, 284, finish - start, 168, "#fff0ea")
    for v in (0, .1, .2, .3):
        label(left - 14, y(v) + 5, f"{v:.0%}", 15, MUTED, 500, "end")
        if v == .1:
            parts.append(f'<path d="M{left},{y(v)} H{right}" stroke="{MUTED}" stroke-dasharray="5 6"/>')
        else:
            rect(left, y(v), right - left, 1, "#dbe5ea")
    for i in range(6):
        tick = t0 + (t1 - t0) * i / 5
        label(x(tick), 480, stamp(tick), 15, MUTED, 400, "middle")
    for key, color in [("codes", RED), (RATIO, BLUE)]:
        path, previous = [], None
        for row in rows:
            if key not in row:
                previous = None
                continue
            value = row["codes"].count(502) / 4 if key == "codes" else row[key]
            px = x(row["t"])
            if previous is None:
                path.append(f"M{px:.1f},{y(value):.1f}")
            else:
                path.append(f"H{px:.1f} V{y(value):.1f}")
            previous = value
        parts.append(f'<path d="{" ".join(path)}" fill="none" stroke="{color}" stroke-width="3.5"/>')
    rect(44, 506, 1032, 1, "#dbe5ea")
    for i, (title, when) in enumerate(events):
        px = 46 + 260 * i
        color = RED if i < 2 else GREEN
        rect(px, 533, 4, 46, color)
        label(px + 15, 546, title, 16, MUTED)
        label(px + 15, 578, stamp(when), 24, color, 700)
    label(44, 623, f"共 {len(rows)} 轮合成探测，浅红背景标出故障期。每轮 3 次正常请求、1 次灰度请求。通知时间取自演练内的 Webhook。", 16, MUTED)
    return "\n".join(parts + ["</svg>"])


def sample(row):
    state = {None: "—", "pending": "Pending", "firing": "Firing"}[row.get("alert")]
    ratio = f"{row[RATIO]:.1%}" if RATIO in row else "—"
    up = {None: "—", 1: "UP", 0: "DOWN"}[row.get("nginx_up")]
    status = row["codes"][3]
    return (f'<tr><td>{stamp(row["t"], "%H:%M:%S.%f")[:-3]}</td><td>200 × 3</td>'
            f'<td class="s{status}">{status}</td><td>{ratio}</td><td>{up}</td><td>{state}</td></tr>')


def page(rows, events, n, svg):
    start, fired, good, resolved = [t for _, t in events]
    lag = int(fired) - int(start)
    recovery = int(resolved) - int(good)
    samples = "\n".join(sample(row) for row in rows)
    return f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>QuickPizza 灰度演练复盘 · {stamp(start, '%Y-%m-%d')}</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;background:#edf2f5;color:{INK};font:16px/1.7 {FONT}}}
main{{margin:24px auto;background:white;max-width:1120px;border-top:5px solid {GREEN}}}
figure{{margin:0;overflow:auto}}
svg{{display:block;width:100%;height:auto;min-width:760px}}
article{{margin:0 4%;padding:24px 0 36px;border-top:1px solid #dbe5ea}}
h1{{font-size:25px;margin:0 0 12px}}
h2{{font-size:18px;color:{GREEN};margin:0 0 6px}}
p{{margin:0 0 14px}}
section{{display:grid;grid-template-columns:1fr 1fr;gap:5%;margin-top:20px}}
details{{border-top:1px solid #dbe5ea;margin-top:12px;padding-top:12px}}
summary{{cursor:pointer;font-weight:600;color:{BLUE}}}
.scroll{{overflow:auto;max-height:460px;margin-top:10px}}
table{{font-size:14px;border-collapse:collapse;white-space:nowrap;width:100%;font-variant-numeric:tabular-nums}}
td,th{{text-align:left;padding:6px 12px;border-bottom:1px solid #e3ebef}}
th{{position:sticky;top:0;background:#edf3f6}}
.s502{{background:#fff0ea;color:{RED};font-weight:bold}}
small{{color:{MUTED}}}
@media(max-width:780px){{main{{margin:0}}section{{display:block}}}}
@media print{{body{{background:white;font-size:12px}}main{{margin:0}}svg{{min-width:0}}.scroll{{max-height:none;overflow:visible}}}}
</style>
<main>
<figure>{svg}</figure>
<article>
<h1>灰度组连接被拒绝，正常组不受影响</h1>
<p>故障期间，正常组 {3*n} 次请求全部成功，灰度组 {n} 次全部返回 502。
从首次观测到 502 到收到告警约 <strong>{lag} 秒</strong>。
回滚后，首次全量探测成功与收到恢复通知相隔约 <strong>{recovery} 秒</strong>。</p>
<section><div>
<h2>定位与回滚</h2>
<p>演练将灰度路由从 <code>pizza:3333</code> 切到未监听的 <code>3999</code> 端口。
Nginx 配置校验通过，但上游日志出现 <code>Connection refused</code>。
脚本恢复原端口并平滑加载配置，随后两组均返回 200。</p>
<h2>下次发布前</h2>
<p>分别携带两种分组请求头探测首页，校验响应状态和页面内容。若灰度组异常而正常组健康，暂停扩大灰度范围并检查上游端口。</p>
</div><div>
<h2>为什么状态页仍然正常？</h2>
<p><code>nginx_up</code> 反映状态页能否被采集。首页请求还依赖上游服务，因此这次异常需要通过业务探针发现。</p>
<h2>为什么恢复通知稍晚？</h2>
<p>近 16 秒估算请求数至少为 24 且 5xx 比例连续 8 秒超过 10% 时触发告警。
回滚后，旧的错误样本会逐步移出窗口。评估周期和通知分组也会影响送达时间。</p>
</div></section>
<details><summary>查看 {len(rows)} 轮探测数据</summary>
<small>时间为 UTC。空缺表示暂未取得该指标或没有活动告警。</small>
<div class="scroll"><table><thead><tr><th>轮次结束时间</th><th>正常组</th><th>灰度组</th>
<th>16 秒 5xx 比例</th><th>Nginx 状态页</th><th>告警状态</th></tr></thead>
<tbody>{samples}</tbody></table></div></details>
<p><small>请求时间按每轮结束记录，通知时间精确到秒。合成请求的固定分组比例不能用于估算真实受影响用户数。</small></p>
</article></main></html>
"""


def generate(report, output):
    rows, events, incident = analyze(report)
    svg = chart(rows, events, incident)
    html = page(rows, events, len(incident), svg)
    output.mkdir(parents=True, exist_ok=False)
    (output / "chart.svg").write_text(svg, encoding="utf-8")
    (output / "report.html").write_text(html, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Verified JSON from run.py --report")
    parser.add_argument("output", type=Path, help="New directory for chart.svg and report.html")
    args = parser.parse_args()
    generate(json.loads(args.input.read_text(encoding="utf-8")), args.output)
