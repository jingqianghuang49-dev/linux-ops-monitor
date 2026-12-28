"""Run a local, isolated QuickPizza canary drill. Requires Python 3 and Docker Compose."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
from datetime import datetime, timezone

HERE = Path(__file__).resolve().parent
PROJECT = "ops-canary-" + secrets.token_hex(6)
RATIO = "homepage:errors:ratio16s"
GOOD = [200] * 4
BAD = [200, 200, 200, 502]


def command(*args):
    result = subprocess.run(args, cwd=HERE, capture_output=True, text=True, timeout=90)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout)[-1500:])
    return result.stdout.strip()


def stack(*args):
    return command("docker", "compose", "-p", PROJECT, "-f", "compose.yml", *args)


def route(port):
    # Only the disposable edge container's writable layer changes.
    stack("exec", "-T", "edge", "sh", "-ec",
          f"sed 's/CANARY_PORT/{port}/' /lab/edge.conf > /etc/nginx/conf.d/default.conf"
          " && nginx -t && nginx -s reload")
    print(f"{utc(time.time())}  canary → pizza:{port}  (nginx -t + reload)", flush=True)


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%H:%M:%S")


def read_logs():
    text = stack("logs", "--no-color", "--no-log-prefix", "probe", "alert-webhook", "edge")
    samples = [json.loads(line) for line in text.splitlines() if line.startswith('{"t":')]
    samples.sort(key=lambda row: row["t"])
    if "Traceback (most recent call last)" in text:
        raise RuntimeError("Probe or webhook failed:\n" + stack("logs", "--tail", "10", "probe"))
    notices = {}
    for stamp, state in re.findall(r"=== \[([0-9: -]+) UTC\].*?状态: (FIRING|RESOLVED)", text):
        if f"alertname=HomepageHigh5xx severity=critical status={state.lower()}" in text:
            notices.setdefault(state, datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc).timestamp())
    return samples, notices, text


def wait_for(phase, condition, timeout=75):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rows, notices, logs = read_logs()
        if rows and condition(rows, notices):
            print(f"{utc(rows[-1]['t'])}  Probe checkpoint: {phase}", flush=True)
            return rows, notices, logs
        time.sleep(2)
    raise TimeoutError(f"{phase}: last round={rows[-1:]}, notifications={notices}")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify(rows, notices, logs):
    failures = [i for i, row in enumerate(rows) if row["codes"] == BAD]
    require(failures, "Did not reproduce the canary failure")
    first, end = failures[0], failures[-1] + 1
    require(first >= 12 and len(rows) - end >= 12, "Missing healthy baseline or recovery")
    for i, row in enumerate(rows):
        require(row["codes"] == (BAD if first <= i < end else GOOD), f"Unexpected HTTP codes: {row}")
        if i >= first - 3:
            require(row.get("nginx_up") == row.get("up") == 1, "Exporter or client scrape failed")
            require(RATIO in row, "Missing Prometheus recording rule")
    require(rows[first-1][RATIO] == rows[-1][RATIO] == 0, "5xx window not clear")
    states = [row.get("alert") for row in rows]
    require("pending" in states and "firing" in states and
            first <= states.index("pending") < states.index("firing") < end and not states[-1],
            "Missing Prometheus alert transition")
    require(rows[first]["t"] < notices["FIRING"] < rows[end]["t"] < notices["RESOLVED"],
            "Expected both local webhook deliveries, in order")
    routes = re.findall(r"^EDGE [0-9.]+ (\w+) (\d+) [^ ]+:(\d+)$", logs, re.M)
    bad_route = ("canary", "502", "3999")
    require(("stable", "200", "3333") in routes and routes.count(bad_route) == end - first
            and ("canary", "200", "3333") in routes[:routes.index(bad_route)]
            and ("canary", "200", "3333") in routes[routes.index(bad_route)+1:]
            and "Connection refused" in logs, "Missing upstream evidence")
    print(f"Stable: 0/{3*(end-first)} failed | Canary: {end-first}/{end-first} failed | Total: 25%")
    print("Nginx UP | stable :3333 → 200 | canary :3999 → 502 (connection refused)")
    print(f"HTTP: first 502 {utc(rows[first]['t'])} | first healthy round {utc(rows[end]['t'])} UTC")
    print(f"Webhook received: FIRING {utc(notices['FIRING'])} | RESOLVED {utc(notices['RESOLVED'])} UTC")
    return {"rounds": rows, "notifications": notices, "first_bad": first, "first_good": end}


def run():
    stack("up", "-d", "--pull", "never", "--wait", "--wait-timeout", "45")
    stack("exec", "-T", "prometheus", "promtool", "check", "config", "/etc/prometheus/prometheus.yml")
    stack("exec", "-T", "prometheus", "promtool", "test", "rules", "/etc/prometheus/rules.test.yml")
    stack("exec", "-T", "alertmanager", "amtool", "check-config", "/etc/alertmanager/alertmanager.yml")
    wait_for("Baseline ready", lambda rows, n: len(rows) >= 17 and not n and
             rows[-1].get(RATIO) == 0 and rows[-1].get("nginx_up") == rows[-1].get("up") == 1)
    try:
        route(3999)
        wait_for("502 confirmed, alert delivered", lambda rows, n: "FIRING" in n and rows[-1]["codes"] == BAD)
    finally:
        route(3333)
    evidence = wait_for("5xx window clear, recovery delivered", lambda rows, n:
                        "RESOLVED" in n and rows[-1].get(RATIO) == 0 and
                        all(row["codes"] == GOOD for row in rows[-12:]))
    return verify(*evidence)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="Write sanitized samples to a new JSON file")
    args = parser.parse_args()
    if args.report and (args.report.exists() or not args.report.parent.is_dir()):
        parser.error("Choose a new report filename in an existing directory")
    endpoint = command("docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    require(not os.environ.get("DOCKER_HOST") and endpoint.startswith("unix://"),
            "Use a local Docker Unix socket without a DOCKER_HOST override")
    stack("config", "-q")
    print(f"Local drill: {PROJECT} (UTC)", flush=True)
    try:
        report = run()
    finally:
        stack("down", "--volumes", "--timeout", "4")
        print(f"Cleaned up {PROJECT}", flush=True)
    if args.report:
        with args.report.open("x", encoding="utf-8") as out:
            json.dump(report, out, indent=2)
    print("PASS")
