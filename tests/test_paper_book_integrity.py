"""Malformed public books must not create simulated liquidity or fills."""

import io
import tempfile
import threading
import unittest
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.hyperliquid_paper import HyperliquidPublicClient, PaperSession
from inverse_fragility.sidecar import SidecarEngine
from tests.test_fault_injection import _FakeClock, _paper_config


class DuplicateKeyHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        body = b'{"coin":"BTC","levels":[],"coin":"ETH"}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


class PaperBookIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.clock = _FakeClock(1000.0)
        self.client = HyperliquidPublicClient(clock=self.clock, sleep=self.clock.sleep)
        self.addCleanup(self.client.close)
        self.book = {
            "coin": "BTC", "time": 1_000_000,
            "levels": [[{"px": "99", "sz": "1"}], [{"px": "101", "sz": "1"}]],
        }
        self.context = [
            {"universe": [{"name": "BTC", "szDecimals": 5}]},
            [{"markPx": "100", "midPx": "100", "funding": "0",
              "openInterest": "1", "dayNtlVlm": "1000"}],
        ]

    def test_duplicate_prices_on_either_side_are_rejected(self):
        for side in (0, 1):
            with self.subTest(side=side):
                book = deepcopy(self.book)
                book["levels"][side].append(deepcopy(book["levels"][side][0]))
                with patch.object(self.client, "_post", return_value=(book, 1.0)):
                    with self.assertRaisesRegex(ValueError, "strictly"):
                        self.client.fetch_book("BTC")

    def test_boolean_and_unrepresentable_level_values_are_rejected(self):
        for key, value in (("px", True), ("sz", True), ("px", "1e308"),
                           ("px", "1e-308")):
            with self.subTest(key=key, value=value):
                book = deepcopy(self.book)
                book["levels"][0][0][key] = value
                if isinstance(value, str):
                    book["levels"][0][0]["sz"] = value
                with patch.object(self.client, "_post", return_value=(book, 1.0)):
                    with self.assertRaises(ValueError):
                        self.client.fetch_book("BTC")

    def test_representable_mid_does_not_overflow_when_sum_does(self):
        book = deepcopy(self.book)
        book["levels"] = [[{"px": "8e307", "sz": "1"}],
                          [{"px": "9e307", "sz": "1"}]]
        with patch.object(self.client, "_post", return_value=(book, 1.0)):
            result = self.client.fetch_book("BTC")
        self.assertEqual(result.mid, 8.5e307)
        self.assertGreater(result.spread_bps, 0.0)

    def test_ambiguous_context_and_boolean_values_are_rejected(self):
        context = deepcopy(self.context)
        context[0]["universe"].append({"name": "BTC", "szDecimals": 5})
        context[1].append(deepcopy(context[1][0]))
        with patch.object(self.client, "_post", return_value=(context, 1.0)):
            with self.assertRaises(ValueError):
                self.client.fetch_context("BTC")
        for key in ("markPx", "midPx", "funding", "openInterest", "dayNtlVlm"):
            with self.subTest(key=key):
                context = deepcopy(self.context)
                context[1][0][key] = True
                with patch.object(self.client, "_post", return_value=(context, 1.0)):
                    with self.assertRaisesRegex(ValueError, "boolean"):
                        self.client.fetch_context("BTC")

    def test_duplicate_json_keys_are_rejected_over_http(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), DuplicateKeyHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = HyperliquidPublicClient(
            host="127.0.0.1", port=server.server_address[1], use_tls=False,
            max_retries=0, timeout_sec=2.0,
        )
        try:
            with self.assertRaisesRegex(RuntimeError, "duplicate JSON object key"):
                client.fetch_book("BTC")
            self.assertEqual(client.request_attempt_count, 1)
            self.assertEqual(client.request_count, 0)
            self.assertEqual(client.http_failure_counts["invalid_json"], 1)
            self.assertEqual(client.last_http_failure["request_type"], "l2Book")
            self.assertEqual(client.last_http_failure["error_type"], "ValueError")
        finally:
            client.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)

    def test_duplicate_depth_cannot_renew_lease_or_fill_pending_entry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with SidecarEngine(root / "state.json", root / "audit.jsonl", clock=self.clock) as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
                session = PaperSession(
                    engine, self.client, _paper_config(temporary), root / "ticks.jsonl",
                    clock=self.clock, sleep=self.clock.sleep,
                )
                session.pending_action = {"kind": "entry", "side": "long", "decision_mid": 100.0,
                                          "decision_ts": 1000.0}
                book = deepcopy(self.book)
                book["levels"][1].append(deepcopy(book["levels"][1][0]))

                def respond(payload):
                    return (self.context if payload["type"] == "metaAndAssetCtxs" else book, 1.0)

                with patch.object(self.client, "_post", side_effect=respond):
                    session._tick(io.StringIO())
                self.assertTrue(session.feed_degraded)
                self.assertIn("strictly", session.ticks[-1]["error"])
                self.assertIsNone(engine.core.last_snapshot_ts)
                self.assertEqual(engine.core.in_flight, {})
                self.assertIsNone(session.broker.position)
                self.assertEqual(self.client.spread_history, [])

    def test_oversized_response_has_a_distinct_failure_category(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), DuplicateKeyHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = HyperliquidPublicClient(
            host="127.0.0.1", port=server.server_address[1], use_tls=False,
            max_retries=0, timeout_sec=2.0, max_response_bytes=4,
        )
        try:
            with self.assertRaisesRegex(RuntimeError, "exceeds"):
                client.fetch_book("BTC")
            self.assertEqual(client.http_failure_counts["response_size"], 1)
            self.assertEqual(client.last_http_failure["status"], 200)
        finally:
            client.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)


if __name__ == "__main__":
    unittest.main()
