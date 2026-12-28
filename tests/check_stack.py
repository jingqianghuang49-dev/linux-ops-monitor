"""Check live wiring in the disposable Compose project. Uses only the standard library."""

import base64
import json
import math
import os
import sys
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener


NGINX, PROMETHEUS, GRAFANA = sys.argv[1:]
http = build_opener(ProxyHandler({}))


def fetch(host, path):
    request = Request(f"http://{host}{path}")
    if host == GRAFANA:
        credentials = "admin:" + os.environ["OPS_TEST_PASSWORD"]
        request.add_header("Authorization", "Basic " + base64.b64encode(credentials.encode()).decode())
    with http.open(request, timeout=5) as response:
        return response.read()


def check_stack():
    if b"Nginx Running" not in fetch(NGINX, "/"):
        raise AssertionError("Nginx demo page unavailable")

    targets = json.loads(fetch(PROMETHEUS, "/api/v1/targets"))["data"]["activeTargets"]
    healthy = {t["labels"]["job"] for t in targets if t["health"] == "up"}
    missing = {"prometheus", "node-exporter", "nginx-exporter"} - healthy
    if missing:
        raise AssertionError(f"Waiting for scrape targets: {sorted(missing)}")
    managers = json.loads(fetch(PROMETHEUS, "/api/v1/alertmanagers"))["data"]
    if not managers["activeAlertmanagers"]:
        raise AssertionError("Prometheus has no active Alertmanager")

    source = json.loads(fetch(GRAFANA, "/api/datasources/uid/ops-prometheus"))
    if source["type"] != "prometheus" or source["url"] != "http://prometheus:9090":
        raise AssertionError("Unexpected Grafana datasource")
    results = {}
    for uid in ("ops-linux", "ops-nginx"):
        result = json.loads(fetch(GRAFANA, "/api/dashboards/uid/" + uid))
        if not result["meta"]["provisioned"] or result["meta"]["folderUid"] != "ops-monitor":
            raise AssertionError(f"{uid}: not provisioned in Ops Monitor")
        panels = result["dashboard"]["panels"]
        if not panels:
            raise AssertionError(f"{uid}: empty dashboard")
        for panel in panels:
            title = panel["title"]
            if panel["datasource"]["uid"] != source["uid"] or not panel["targets"]:
                raise AssertionError(f"{title}: missing datasource or query")
            for target in panel["targets"]:
                params = urlencode({"query": target["expr"]})
                path = "/api/datasources/proxy/uid/ops-prometheus/api/v1/query?" + params
                samples = json.loads(fetch(GRAFANA, path))["data"]["result"]
                if not samples:
                    raise AssertionError(f"{title}: waiting for samples")
                for sample in samples:
                    value = float(sample["value"][1])
                    if not math.isfinite(value):
                        raise AssertionError(f"{title}: non-finite value")
                    if panel["fieldConfig"]["defaults"]["unit"] == "percent" and not 0 <= value <= 100:
                        raise AssertionError(f"{title}: invalid percentage {value}")
                    if target["expr"].startswith(("up{", "nginx_up{")) and value != 1:
                        raise AssertionError(f"{title}: unhealthy target")
        results[uid] = (len(panels), sum(len(p["targets"]) for p in panels))
    return results


if __name__ == "__main__":
    # rate() needs at least two scrapes. Poll the actual dashboards instead of sleeping blindly.
    deadline = time.monotonic() + 120
    while True:
        try:
            reports = check_stack()
            break
        except (AssertionError, URLError, TimeoutError) as error:
            if time.monotonic() >= deadline:
                raise
            print(f"Waiting for stack: {error}", flush=True)
            time.sleep(5)
    for name, (count, queries) in reports.items():
        print(f"{name}: {count} panels, {queries} queries returned data through Grafana")
