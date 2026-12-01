import http.client
import json
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from inverse_fragility.forensics import _is_sha256, analyze_audit_log
from examples.adapter_example import GuardedExchange
from inverse_fragility.cli import cmd_eval
from inverse_fragility.risk_core import RiskCore
from inverse_fragility.sidecar import BoundedThreadingHTTPServer, SidecarEngine, make_handler


class ReleaseInterfaceTests(unittest.TestCase):
    def test_empty_body_config_and_missing_accounting_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with SidecarEngine(root / "state", root / "audit") as engine:
                self.assertEqual(engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 1000})[0], 200)
                self.assertEqual(engine.handle("/snapshot", {"total_equity": 1000, "positions": []})[0], 200)
                server = BoundedThreadingHTTPServer(("127.0.0.1", 0), make_handler(engine))
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    connection = http.client.HTTPConnection(*server.server_address, timeout=2)
                    connection.request("POST", "/config", body=b"")
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200, response.read())
                    response.read()
                    connection.request("POST", "/snapshot", body=b"")
                    response = connection.getresponse()
                    self.assertEqual(response.status, 400)
                    self.assertIn("positions", response.read().decode())
                    self.assertTrue(engine.core.fault_halted)
                    connection.close()
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join()

    def test_unknown_fields_and_disabled_audit_are_visible(self):
        with tempfile.TemporaryDirectory() as temp:
            with SidecarEngine(Path(temp) / "state") as engine:
                code, health = engine.handle("/health", {}, now=1)
                self.assertEqual(code, 200)
                self.assertFalse(health["audit_enabled"])
                self.assertIn("AUDIT_DISABLED", health["readiness_reasons"])
                code, body = engine.handle("/config", {"updatess": {}}, now=1)
                self.assertEqual(code, 400)
                self.assertIn("updatess", body["error"])

    def test_strict_hash_and_fault_timestamp(self):
        for value in ("A" * 64, "+" + "0" * 63, " " + "0" * 63):
            self.assertFalse(_is_sha256(value))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with SidecarEngine(root / "state", root / "audit", clock=lambda: 100.0) as engine:
                self.assertEqual(engine.mark_fault("test", now=123.0)[0], 200)
            record = json.loads((root / "audit").read_text().splitlines()[-1])
            self.assertEqual(record["ts"], 123.0)
            self.assertEqual(analyze_audit_log(root / "audit").head_state_hash, record["state_hash"])

    def test_config_noop_not_counted(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with SidecarEngine(root / "state", root / "audit", clock=lambda: 100.0) as engine:
                self.assertEqual(engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 1000}, now=100.0)[0], 200)
                self.assertEqual(engine.handle("/snapshot", {"total_equity": 1000, "positions": []}, now=100.0)[0], 200)
                self.assertEqual(engine.handle("/config", {"updates": {}}, now=100.0)[0], 200)
                self.assertEqual(engine.handle("/config", {"updates": {"max_s_struct": 0.3}}, now=100.0)[0], 200)
                self.assertEqual(analyze_audit_log(root / "audit").config_tighten_count, 0)
                self.assertEqual(engine.handle("/config", {"updates": {"max_s_struct": 0.2}}, now=100.0)[0], 200)
                self.assertEqual(engine.handle("/config", {"updates": {"max_s_struct": 0.2}}, now=100.0)[0], 200)
            self.assertEqual(analyze_audit_log(root / "audit").config_tighten_count, 1)

    def test_snapshot_fetch_timeout_does_not_fault_and_string_roots_rejected(self):
        class Feed:
            def fetch_total_equity(self):
                raise TimeoutError("temporary")

        core = RiskCore()
        core.register_sleeve("A", 1000)
        adapter = GuardedExchange(Feed(), core, "A", "venue")
        with self.assertRaises(TimeoutError):
            adapter.sync_snapshot(now=1)
        self.assertFalse(core.fault_halted)
        with self.assertRaisesRegex(ValueError, "risk_roots"):
            adapter.create_order("BTC", "long", 1, 1, risk_roots="ETH", now=1)

    def test_cli_invalid_snapshot_faults_persisted_state(self):
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "state"
            core = RiskCore()
            core.register_sleeve("A", 1000)
            state.write_text(core.dump_state())
            args = types.SimpleNamespace(state=str(state), now=1.0, snapshot='{"positions": []}',
                                         intent='{"strategy_id":"A","asset":"BTC","venue":"v","collateral":"USDC","side":"long","desired_notional":1}')
            with self.assertRaises((KeyError, ValueError)):
                cmd_eval(args)
            self.assertTrue(RiskCore.load_state(state.read_text()).fault_halted)

    def test_saturated_503_write_error_does_not_escape_acceptor(self):
        server = BoundedThreadingHTTPServer(("127.0.0.1", 0), make_handler(None), max_workers=1)
        request = Mock()
        request.sendall.side_effect = BrokenPipeError("peer disconnected")
        self.assertTrue(server._slots.acquire(blocking=False))
        try:
            with patch.object(server, "shutdown_request") as shutdown:
                server.process_request(request, ("127.0.0.1", 1234))
                request.settimeout.assert_called_once_with(0.1)
                shutdown.assert_called_once_with(request)
        finally:
            server._slots.release()
            server.server_close()

    def test_adapter_invalid_computed_quantity_cancels_reservation(self):
        core = RiskCore()
        core.register_sleeve("A", 10000)
        core.on_snapshot(1000, 10000, [])
        exchange = Mock()
        adapter = GuardedExchange(exchange, core, "A", "venue")
        with self.assertRaisesRegex(ValueError, "quantity must be finite"):
            adapter.create_order("BTC", "long", 100.0, 1e-320, now=1001)
        exchange.create_order.assert_not_called()
        self.assertFalse(core.in_flight)
        self.assertFalse(core.fault_halted)

    def test_adapter_accepts_case_alias_in_confirmed_fill(self):
        core = RiskCore()
        core.register_sleeve("A", 10000)
        core.on_snapshot(1000, 10000, [])
        exchange = Mock()
        exchange.create_order.side_effect = lambda **kwargs: {
            "status": "filled", "asset": "btc", "side": kwargs["side"],
            "filled_qty": kwargs["qty"], "fill_price": kwargs["expected_price"],
            "realized_pnl": 0.0, "raw_return": 0.0,
        }
        adapter = GuardedExchange(exchange, core, "A", "venue")
        adapter.create_order("BTC", "long", 100.0, 100.0, now=1001)
        self.assertFalse(core.fault_halted)
        self.assertFalse(core.in_flight)
        self.assertEqual(core.positions[0].asset, "BTC")


if __name__ == "__main__":
    unittest.main()
