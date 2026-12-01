"""Public HTTP retries must respect venue cooldowns across polls."""

import json
import socket
import threading
import unittest
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from inverse_fragility.hyperliquid_paper import HyperliquidPublicClient
from tests.test_fault_injection import _FakeClock


class ScriptedHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        self.server.seen += 1
        status, retry_after = self.server.responses.pop(0)
        if status == 0:
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
            return
        body = json.dumps({"status": "ok"}).encode() if status == 200 else b""
        self.send_response(status)
        if retry_after is not None:
            self.send_header("Retry-After", retry_after)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def log_message(self, format, *args):
        return


class PaperRateLimitTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedHandler)
        self.server.seen = 0
        self.server.responses = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.clock = _FakeClock(1000.0)
        self.client = HyperliquidPublicClient(
            host="127.0.0.1", port=self.server.server_address[1], path="/info",
            use_tls=False, timeout_sec=2.0, max_retries=2,
            base_backoff_sec=1.0, max_backoff_sec=8.0,
            clock=self.clock, sleep=self.clock.sleep,
        )
        self.addCleanup(self.client._close)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2.0)

    def test_long_retry_after_blocks_across_polls_until_expiry(self):
        self.server.responses = [(429, "60"), (200, None)]
        with self.assertRaisesRegex(RuntimeError, "cooldown"):
            self.client.fetch_status()
        self.assertEqual(self.server.seen, 1)
        self.assertEqual(self.client.request_attempt_count, 1)
        self.assertEqual(self.client.request_count, 0)
        self.clock.now = 1059.0
        with self.assertRaisesRegex(RuntimeError, "cooldown"):
            self.client.fetch_status()
        self.assertEqual(self.server.seen, 1)
        self.clock.now = 1060.0
        self.assertEqual(self.client.fetch_status()["status"], "ok")
        self.assertEqual(self.server.seen, 2)
        self.assertEqual(self.client.request_attempt_count, 2)
        self.assertEqual(self.client.request_count, 1)

    def test_final_429_still_blocks_following_polls(self):
        self.client.max_retries = 0
        self.server.responses = [(429, "60"), (200, None)]
        with self.assertRaises(RuntimeError):
            self.client.fetch_status()
        with self.assertRaisesRegex(RuntimeError, "cooldown"):
            self.client.fetch_status()
        self.assertEqual(self.server.seen, 1)
        self.assertEqual(self.client.request_attempt_count, 1)

    def test_http_date_retry_after_is_respected(self):
        self.server.responses = [(503, formatdate(1060.0, usegmt=True)), (200, None)]
        with self.assertRaisesRegex(RuntimeError, "cooldown"):
            self.client.fetch_status()
        self.clock.now = 1059.0
        with self.assertRaisesRegex(RuntimeError, "cooldown"):
            self.client.fetch_status()
        self.assertEqual(self.server.seen, 1)
        self.clock.now = 1060.0
        self.assertEqual(self.client.fetch_status()["status"], "ok")

    def test_invalid_retry_after_recovers_after_conservative_cooldown(self):
        self.server.responses = [(429, "not-a-date"), (200, None)]
        with self.assertRaisesRegex(RuntimeError, "Retry-After"):
            self.client.fetch_status()
        self.clock.now = 1000000.0
        self.assertEqual(self.client.fetch_status()["status"], "ok")
        self.assertEqual(self.server.seen, 2)

    def test_nonfinite_retry_after_recovers_after_conservative_cooldown(self):
        self.server.responses = [(429, "NaN"), (200, None)]
        with self.assertRaisesRegex(RuntimeError, "Retry-After"):
            self.client.fetch_status()
        self.clock.now = 1000000.0
        self.assertEqual(self.client.fetch_status()["status"], "ok")
        self.assertEqual(self.server.seen, 2)

    def test_retry_at_maximum_waits_the_entire_server_delay(self):
        self.server.responses = [(429, "8"), (200, None)]
        self.assertEqual(self.client.fetch_status()["status"], "ok")
        self.assertEqual(self.clock.now, 1008.0)
        self.assertEqual(self.client.retry_count, 1)
        self.assertEqual(self.client.request_attempt_count, 2)

    def test_attempt_counter_includes_failed_responses(self):
        self.server.responses = [(503, "0"), (200, None)]
        self.assertEqual(self.client.fetch_status()["status"], "ok")
        self.assertEqual(self.client.retry_count, 1)
        self.assertEqual(self.client.request_count, 1)
        self.assertEqual(self.client.request_attempt_count, 2)
        self.assertEqual(self.server.seen, 2)
        self.assertEqual(self.client.http_failure_counts["http_status"], 1)
        self.assertEqual(self.client.last_http_failure, {
            "kind": "http_status", "request_type": "exchangeStatus", "attempt": 1,
            "attempt_started_at": 1000.0, "status": 503, "error_type": None,
        })

    def test_successful_latency_includes_failed_attempt_and_retry_delay(self):
        self.server.responses = [(503, "0"), (200, None)]
        with patch("inverse_fragility.hyperliquid_paper.time.perf_counter", side_effect=(10.0, 11.0, 13.5)):
            response = self.client.fetch_status()
        self.assertEqual(response["_latency_ms"], 3500.0)
        self.assertEqual(self.client.last_latency_ms, 3500.0)
        self.assertEqual(self.client.retry_count, 1)
        self.assertEqual(self.server.seen, 2)

    def test_recovered_disconnect_retains_sanitized_cause(self):
        self.server.responses = [(0, None), (200, None)]
        self.assertEqual(self.client.fetch_status()["status"], "ok")
        self.assertEqual(self.client.retry_count, 1)
        self.assertEqual(self.client.http_failure_counts["transport"], 1)
        self.assertEqual(self.client.last_http_failure["error_type"], "RemoteDisconnected")
        self.assertEqual(self.client.last_http_failure["request_type"], "exchangeStatus")
        self.assertIsNone(self.client.last_http_failure["status"])

    def test_nonretryable_status_is_also_counted(self):
        self.server.responses = [(400, None)]
        with self.assertRaisesRegex(RuntimeError, "HTTP 400"):
            self.client.fetch_status()
        self.assertEqual(self.client.retry_count, 0)
        self.assertEqual(self.client.http_failure_counts["http_status"], 1)
        self.assertEqual(self.client.last_http_failure["status"], 400)


if __name__ == "__main__":
    unittest.main()
