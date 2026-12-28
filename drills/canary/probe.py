"""Synthetic homepage traffic and a bounded-cardinality Prometheus endpoint."""
import json
import threading
import time
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlencode

COUNTS = {(group, result): 0 for group in ("stable", "canary") for result in ("ok", "5xx", "other")}


class Metrics(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(b"# TYPE homepage_requests_total counter\n")
        for (group, result), count in COUNTS.items():
            line = f'homepage_requests_total{{cohort="{group}",result="{result}"}} {count}\n'
            self.wfile.write(line.encode())

    def log_message(self, *args):
        pass


def get(host, path, headers=None):
    conn = HTTPConnection(host, timeout=3)
    try:
        conn.request("GET", path, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def observe():
    expr = ('nginx_up{job="edge"} or up{job="homepage-probe"} or homepage:errors:ratio16s '
            'or ALERTS{alertname="HomepageHigh5xx"}')
    code, body = get("prometheus:9090", "/api/v1/query?" + urlencode({"query": expr}))
    if code != 200:
        return {}
    metrics = {}
    for series in json.loads(body)["data"]["result"]:
        labels = series["metric"]
        name = labels["__name__"]
        if name == "ALERTS":
            metrics["alert"] = labels["alertstate"]
        elif series["value"][1] != "NaN":
            metrics[name] = float(series["value"][1])
    return metrics


def homepage(group):
    code, body = get("edge", "/", {"X-Cohort": group})
    if code == 200 and b"quickpizza" not in body.lower():
        raise ValueError("HTTP 200 without QuickPizza content")
    return code


def main():
    for _ in range(60):
        try:
            if homepage("stable") == homepage("canary") == 200:
                break
        except (OSError, HTTPException):
            pass
        time.sleep(1)
    else:
        raise RuntimeError("QuickPizza did not become ready")

    threading.Thread(target=HTTPServer(("0.0.0.0", 8000), Metrics).serve_forever, daemon=True).start()
    while True:
        start = time.monotonic()
        codes = []
        for group in ("stable", "stable", "stable", "canary"):
            code = homepage(group)
            codes.append(code)
            result = "ok" if code == 200 else "5xx" if 500 <= code < 600 else "other"
            COUNTS[group, result] += 1
        try:
            metrics = observe()
        except (OSError, HTTPException):
            metrics = {}
        print(json.dumps(dict(t=time.time(), codes=codes, **metrics)), flush=True)
        time.sleep(max(0, 1 - (time.monotonic() - start)))


if __name__ == "__main__":
    main()
