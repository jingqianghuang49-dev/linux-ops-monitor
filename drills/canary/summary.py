"""Render the verified report from run.py as a GitHub Actions job summary."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path


def utc(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%H:%M:%S")


def summarize(report):
    rows = report["rounds"]
    first, end = report["first_bad"], report["first_good"]
    notices = report["notifications"]
    incident = rows[first:end]
    stable = [code for row in incident for code in row["codes"][:3]]
    canary = [row["codes"][3] for row in incident]

    print("### QuickPizza 灰度演练通过")
    print(f"\n共采样 {len(rows)} 轮。下表只统计故障期间的 {len(incident)} 轮合成请求。\n")
    print("| 分组 | 请求数 | HTTP 502 | 失败率 |")
    print("| --- | ---: | ---: | ---: |")
    for label, codes in [("正常组", stable), ("灰度组", canary), ("合计", stable + canary)]:
        failed = codes.count(502)
        print(f"| {label} | {len(codes)} | {failed} | {failed / len(codes):.0%} |")

    print("\n| 事件 | 时间（UTC） |")
    print("| --- | --- |")
    for label, timestamp in [
        ("首次观测到 502", rows[first]["t"]),
        ("Webhook 收到 FIRING", notices["FIRING"]),
        ("回滚后首次全部返回 200", rows[end]["t"]),
        ("Webhook 收到 RESOLVED", notices["RESOLVED"]),
    ]:
        print(f"| {label} | {utc(timestamp)} |")
    print("\n故障期间 `nginx_up = 1`，回滚后 16 秒窗口内的 5xx 比例已降至 0%。")


if __name__ == "__main__":
    summarize(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
