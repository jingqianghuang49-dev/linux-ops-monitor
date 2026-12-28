import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from http.client import HTTPConnection
from http.server import HTTPServer
from pathlib import Path
from threading import Thread

from scripts.analyze_nginx_log import analyze_log
from scripts.webhook_receiver import AlertWebhookHandler


class LogTests(unittest.TestCase):
    def test_repository_sample(self):
        output = io.StringIO()
        with redirect_stdout(output):
            analyze_log(Path(__file__).resolve().parents[1] / "scripts/sample_access.log")
        self.assertIn("有效请求数: 11（未匹配行数: 0）", output.getvalue())
        for item in ("404: 5", "200: 4", "400: 2", "/admin/login: 2"):
            self.assertIn(item, output.getvalue())

    def test_short_request_and_unmatched_line(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "access.log"
            path.write_text('192.0.2.1 - - [test] "-" 400 0\ninvalid line\n', encoding="utf-8")
            with redirect_stdout(output):
                analyze_log(path)
        self.assertIn("有效请求数: 1（未匹配行数: 1）", output.getvalue())
        self.assertIn("400: 1", output.getvalue())


class WebhookTests(unittest.TestCase):
    def test_alert_lifecycle(self):
        with HTTPServer(("127.0.0.1", 0), AlertWebhookHandler) as server:
            server.timeout = 3
            for status in ("firing", "resolved"):
                alert = {"status": status, "labels": {"alertname": "NginxDown"}}
                body = json.dumps({"status": status, "alerts": [alert]})
                output = io.StringIO()
                with self.subTest(status=status), redirect_stdout(output):
                    worker = Thread(target=server.handle_request)
                    worker.start()
                    client = HTTPConnection(*server.server_address, timeout=3)
                    try:
                        client.request("POST", "/webhook", body, {"Content-Type": "application/json"})
                        response = client.getresponse()
                        self.assertEqual(response.status, 200)
                        self.assertEqual(response.read(), b"ok\n")
                    finally:
                        client.close()
                        worker.join()
                    self.assertIn(f"状态: {status.upper()}", output.getvalue())
                    self.assertIn("alertname=NginxDown", output.getvalue())
