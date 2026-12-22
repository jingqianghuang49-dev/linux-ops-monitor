#!/usr/bin/env python3
"""统计 Nginx Combined 格式访问日志的状态码、高频 IP 与 404 路径。"""

import re
import sys
from collections import Counter

# 3 对括号依次捕获: (1)来源IP  (2)双引号内整段请求行  (3)紧跟其后的3位数字状态码
LOG_PATTERN = re.compile(r'^(\S+) \S+ \S+ \[[^\]]+\] "([^"]*)" (\d{3}) ')


def analyze_log(log_path: str, top_n: int = 5) -> None:
    total = 0
    unmatched = 0
    status_counter = Counter()
    ip_counter = Counter()
    not_found_counter = Counter()

    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            match = LOG_PATTERN.match(line)
            if not match:
                unmatched += 1
                continue

            ip, request_line, status = match.groups()
            req_parts = request_line.split()
            path = req_parts[1] if len(req_parts) >= 2 else "<MALFORMED>"

            total += 1
            status_counter[status] += 1
            ip_counter[ip] += 1
            if status == "404":
                not_found_counter[path] += 1

    print(f"日志文件: {log_path}")
    print(f"有效请求数: {total}（未匹配行数: {unmatched}）")

    print("\n状态码统计:")
    for code, count in status_counter.most_common():
        print(f"  {code}: {count}")

    print(f"\nTop {top_n} 来源 IP:")
    for ip, count in ip_counter.most_common(top_n):
        print(f"  {ip}: {count}")

    print(f"\nTop {top_n} 的 404 路径:")
    if not_found_counter:
        for path, count in not_found_counter.most_common(top_n):
            print(f"  {path}: {count}")
    else:
        print("  (无)")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(f"用法: python3 {sys.argv[0]} <nginx_access_log_path>")
        sys.exit(1)
    analyze_log(sys.argv[1])