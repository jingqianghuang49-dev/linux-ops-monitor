#!/usr/bin/env python3
"""轻量 Alertmanager Webhook 接收器（零第三方依赖），打印触发与恢复告警 JSON 摘要。"""

import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer


class AlertWebhookHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(length)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        try:
            payload = json.loads(raw_body.decode("utf-8"))
            status = payload.get("status", "unknown").upper()
            alerts = payload.get("alerts", [])
            print(f"\n=== [{now}] 收到 Alertmanager Webhook | 状态: {status} | 条数: {len(alerts)} ===", flush=True)
            for a in alerts:
                labels = a.get("labels", {})
                ann = a.get("annotations", {})
                print(
                    f"  - alertname={labels.get('alertname')} severity={labels.get('severity')} "
                    f"status={a.get('status')} | summary={ann.get('summary')}",
                    flush=True,
                )
            print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
        except Exception as exc:
            print(f"[{now}] 解析失败: {exc} | 原始内容: {raw_body!r}", flush=True)

        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok\n")

    def log_message(self, format: str, *args) -> None:
        return


if __name__ == "__main__":
    server = HTTPServer(("0.0.0.0", 5001), AlertWebhookHandler)
    print("Alertmanager Webhook 接收器已启动，监听 0.0.0.0:5001/webhook ...", flush=True)
    server.serve_forever()
