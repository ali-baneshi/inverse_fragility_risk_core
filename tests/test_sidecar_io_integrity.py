"""I/O ambiguity must not be hidden by later sidecar transactions."""

import hashlib
import http.client
import json
import os
import stat
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.risk_core import RiskConfig, RiskCore
from inverse_fragility.sidecar import SidecarEngine, make_handler


class SidecarIOIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.state = root / "state.json"
        self.audit = root / "audit.jsonl"
        self.engine = self.open_engine()
        self.assertEqual(self.engine.handle("/register_sleeve", {
            "strategy_id": "A", "equity": 10000.0,
        }, now=1000.0)[0], 200)

    def open_engine(self):
        engine = SidecarEngine(self.state, self.audit, clock=lambda: 1010.0)
        self.addCleanup(engine.close)
        return engine

    def cashflow(self):
        return {
            "strategy_id": "A", "realized_pnl": -3.0, "raw_return": 0.0,
            "is_close": False, "counts_for_canary": False,
            "cashflow_producer": "funding", "cashflow_sequence": 1,
        }

    def test_invalid_accounting_clocks_fault_and_survive_restart(self):
        intent = {"strategy_id": "A", "asset": "BTC", "venue": "venue",
                  "collateral": "USDC", "side": "long", "desired_notional": 100.0}
        for route in ("/snapshot", "/fill", "/capital_flow"):
            for invalid_clock in (True, float("nan"), float("inf"), 10**400, OSError, OverflowError, RuntimeError):
                with self.subTest(route=route, invalid_clock=str(invalid_clock)):
                    with tempfile.TemporaryDirectory() as temporary:
                        state, audit = Path(temporary) / "state", Path(temporary) / "audit"
                        with SidecarEngine(state, audit, clock=lambda: 1000.0) as engine:
                            self.assertEqual(engine.handle("/register_sleeve", {
                                "strategy_id": "A", "equity": 10000.0,
                            }, now=1000.0)[0], 200)
                            self.assertEqual(engine.handle("/snapshot", {
                                "total_equity": 10000.0, "positions": [],
                            }, now=1000.0)[0], 200)
                            if isinstance(invalid_clock, type):
                                clock_values = iter([invalid_clock("clock failed"), 1000.0])

                                def transient_clock():
                                    value = next(clock_values)
                                    if isinstance(value, Exception):
                                        raise value
                                    return value

                                engine.clock = transient_clock
                                code, response = engine.handle(route, {})
                                engine.clock = lambda: 1001.0
                            else:
                                code, response = engine.handle(route, {}, now=invalid_clock)
                            self.assertEqual(code, 400, response)
                            self.assertIn("invalid server clock", response["error"])
                            if isinstance(invalid_clock, type):
                                self.assertIn(f"{invalid_clock.__name__}: clock failed", response["error"])
                            self.assertTrue(engine.core.fault_halted)
                            self.assertEqual(engine.handle("/evaluate", {"intent": intent}, now=1001.0)[1]["reason"],
                                             "FAULT_HALT_OPERATOR_RESET_REQUIRED")
                        with SidecarEngine(state, audit, clock=lambda: 1002.0) as restarted:
                            self.assertTrue(restarted.core.fault_halted)
                            self.assertEqual(restarted.handle("/snapshot", {
                                "total_equity": 10000.0, "positions": [],
                            }, now=1002.0)[0], 200)
                            self.assertEqual(restarted.handle("/evaluate", {"intent": intent}, now=1003.0)[1]["reason"],
                                             "FAULT_HALT_OPERATOR_RESET_REQUIRED")
                        records = [json.loads(line) for line in audit.read_text().splitlines()]
                        self.assertEqual(sum(record["event"] == route[1:] + "_rejected" for record in records), 1)
                        if isinstance(invalid_clock, type):
                            rejected = next(record for record in records if record["event"] == route[1:] + "_rejected")
                            self.assertIn(f"{invalid_clock.__name__}: clock failed", rejected["error"])
                        self.assertTrue(analyze_audit_log(audit).chain_valid)

    def test_persistent_clock_failure_latches_integrity_when_audit_cannot_timestamp(self):
        def failed_clock():
            raise RuntimeError("clock failed")

        self.engine.clock = failed_clock
        code, payload = self.engine.handle("/snapshot", {})
        self.assertEqual(code, 500, payload)
        self.assertIn("RuntimeError: clock failed", payload["error"])
        self.assertIn("reject commit failed", payload["error"])
        self.assertEqual(self.engine.startup_integrity_halt, "RUNTIME_IO_FAILURE")
        self.assertTrue(self.engine.core.fault_halted)
        self.engine.close()
        self.engine = self.open_engine()
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_COMMIT_INCOMPLETE")
        self.assertTrue(self.engine.core.fault_halted)

    def assert_integrity_halt_blocks_mutations(self):
        code, health = self.engine.handle("/health", {}, now=1004.0)
        self.assertEqual(code, 200)
        self.assertEqual(health["status"], "halted")
        self.assertFalse(health["risk_gate_ready"])
        self.assertIn("RUNTIME_INTEGRITY_HALT", health["readiness_reasons"])
        self.assertEqual(health["startup_integrity_halt"], "RUNTIME_IO_FAILURE")
        for route, body in (
            ("/acknowledge_fault", {"reason": "attempt to continue"}),
            ("/snapshot", {"total_equity": 10000.0, "positions": []}),
            ("/fill", self.cashflow()),
            ("/cancel", {"order_id": "unknown"}),
        ):
            code, payload = self.engine.handle(route, body, now=1004.0)
            self.assertEqual((code, payload["reason"]), (503, "RUNTIME_IO_FAILURE"))
        self.assertEqual(self.engine.reject_malformed("/snapshot", "bad")[0], 503)
        self.assertEqual(self.engine.mark_fault("other", now=1004.0)[0], 503)

    def test_checkpoint_failure_cannot_be_acknowledged_into_a_clean_restart(self):
        state_before = self.state.read_bytes()
        with patch.object(self.engine, "_persist_atomic", side_effect=OSError("disk full")):
            code, payload = self.engine.handle("/fill", self.cashflow(), now=1001.0)
        self.assertEqual(code, 500, payload)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 10000.0)
        audit_after_failure = self.audit.read_bytes()
        self.assert_integrity_halt_blocks_mutations()
        self.assertEqual(self.audit.read_bytes(), audit_after_failure)
        self.assertEqual(self.state.read_bytes(), state_before)
        report = analyze_audit_log(self.audit)
        self.assertTrue(report.chain_valid)
        self.assertEqual(report.realized_pnl_total, -3.0)
        self.engine.close()
        self.engine = self.open_engine()
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_COMMIT_INCOMPLETE")
        self.assertEqual(self.engine.handle("/acknowledge_fault", {"reason": "retry"}, now=1005.0)[0], 503)

    def test_state_replace_failure_preserves_marker_and_halts_restart(self):
        real_replace = os.replace

        def fail_state_replace(source, destination):
            if Path(destination) == self.state:
                raise OSError("state replace failed")
            real_replace(source, destination)

        with patch("inverse_fragility.sidecar.os.replace", side_effect=fail_state_replace):
            code, payload = self.engine.handle("/fill", self.cashflow(), now=1001.0)
        self.assertEqual(code, 500, payload)
        self.assertIn("state replace failed", payload["error"])
        self.assertTrue(self.engine.commit_path.exists())
        self.assertTrue(analyze_audit_log(self.audit).chain_valid)
        self.engine.close()
        self.engine = self.open_engine()
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_COMMIT_INCOMPLETE")
        self.assertEqual(self.engine.handle("/acknowledge_fault", {"reason": "retry"}, now=1005.0)[0], 503)

    def test_rejection_checkpoint_failure_also_latches_integrity(self):
        with patch.object(self.engine, "_persist_atomic", side_effect=OSError("disk full")):
            code, payload = self.engine.handle("/snapshot", {
                "total_equity": -1.0, "positions": [],
            }, now=1001.0)
        self.assertEqual(code, 500, payload)
        self.assertTrue(self.engine.core.fault_halted)
        self.assert_integrity_halt_blocks_mutations()
        self.engine.close()
        self.engine = self.open_engine()
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_COMMIT_INCOMPLETE")

    def test_directory_sync_failure_after_audit_append_latches_integrity(self):
        real_fsync = os.fsync
        synced_directories = []

        def fail_directory_sync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                synced_directories.append(True)
                raise OSError("injected directory sync failure")
            real_fsync(fd)

        with patch("inverse_fragility.sidecar.os.fsync", side_effect=fail_directory_sync):
            code, payload = self.engine.handle("/fill", self.cashflow(), now=1001.0)
        self.assertEqual(code, 500, payload)
        self.assertEqual(synced_directories, [True])
        self.assert_integrity_halt_blocks_mutations()
        self.assertTrue(analyze_audit_log(self.audit).chain_valid)
        self.engine.close()
        self.engine = self.open_engine()
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_COMMIT_INCOMPLETE")

    def test_successful_commit_syncs_audit_and_checkpoint_directories(self):
        real_fsync = os.fsync
        directories = []

        def track_fsync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                directories.append(True)
            real_fsync(fd)

        with patch("inverse_fragility.sidecar.os.fsync", side_effect=track_fsync):
            self.assertEqual(self.engine.handle("/fill", self.cashflow(), now=1001.0)[0], 200)
        self.assertEqual(len(directories), 4)
        self.assertTrue(analyze_audit_log(self.audit).chain_valid)
        self.assertEqual(json.loads(self.state.read_text())["sleeves"]["A"]["equity"], 9997.0)

    def test_valid_checkpoint_content_change_halts_after_restart(self):
        self.engine.close()
        payload = json.loads(self.state.read_text())
        payload["cfg"]["max_s_struct"] = 1.0
        self.state.write_text(json.dumps(payload))
        self.assertTrue(analyze_audit_log(self.audit).chain_valid)
        self.engine = self.open_engine()
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_CONTENT_MISMATCH")
        self.assertEqual(self.engine.handle("/snapshot", {
            "total_equity": 10000.0, "positions": [],
        }, now=1001.0)[0], 503)
        self.assertEqual(self.engine.handle("/health", {}, now=1001.0)[1]["status"], "halted")

    def test_old_checkpoint_cannot_be_paired_with_newer_audit_head(self):
        previous = json.loads(self.state.read_text())
        self.assertEqual(self.engine.handle("/fill", self.cashflow(), now=1001.0)[0], 200)
        current = json.loads(self.state.read_text())
        self.engine.close()
        previous["_sidecar"]["last_audit_hash"] = current["_sidecar"]["last_audit_hash"]
        self.state.write_text(json.dumps(previous))
        self.engine = self.open_engine()
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_CONTENT_MISMATCH")
        self.assertEqual(self.engine.core.sleeves["A"].equity, 10000.0)

    def test_legacy_unbound_audit_halts_without_writing(self):
        self.engine.close()
        event = json.loads(self.audit.read_text())
        del event["state_hash"]
        del event["hash"]
        event["hash"] = hashlib.sha256(json.dumps(
            event, sort_keys=True, ensure_ascii=False, allow_nan=False
        ).encode("utf-8")).hexdigest()
        self.audit.write_text(json.dumps(event, sort_keys=True, ensure_ascii=False) + "\n")
        state = json.loads(self.state.read_text())
        state["_sidecar"]["last_audit_hash"] = event["hash"]
        self.state.write_text(json.dumps(state))
        state_before, audit_before = self.state.read_bytes(), self.audit.read_bytes()
        self.assertTrue(analyze_audit_log(self.audit).chain_valid)
        self.engine = self.open_engine()
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_CONTENT_UNBOUND")
        self.assertEqual(self.engine.handle("/acknowledge_fault", {"reason": "retry"}, now=1001.0)[0], 503)
        self.assertEqual(self.state.read_bytes(), state_before)
        self.assertEqual(self.audit.read_bytes(), audit_before)

    def test_clean_checkpoint_is_bound_to_latest_audit_event(self):
        self.assertEqual(self.engine.handle("/fill", self.cashflow(), now=1001.0)[0], 200)
        state = json.loads(self.state.read_text())
        del state["_sidecar"]
        expected = hashlib.sha256(json.dumps(
            state, sort_keys=True, ensure_ascii=False, allow_nan=False
        ).encode("utf-8")).hexdigest()
        self.assertEqual(analyze_audit_log(self.audit).head_state_hash, expected)
        self.engine.close()
        self.engine = self.open_engine()
        self.assertIsNone(self.engine.startup_integrity_halt)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 9997.0)

    def test_operator_fields_cannot_forge_audit_events_or_forensics(self):
        with tempfile.TemporaryDirectory() as temporary:
            state, audit = Path(temporary) / "state", Path(temporary) / "audit"
            core = RiskCore()
            core.register_sleeve("A", 10000.0)
            legacy = json.loads(core.dump_state())
            legacy["schema_version"] = 6
            state.write_text(json.dumps(legacy))
            with SidecarEngine(state, audit, clock=lambda: 1010.0) as engine:
                self.assertEqual(engine.handle("/snapshot", {
                    "total_equity": 10000.0, "positions": [],
                }, now=1000.0)[0], 200)
                forged = {
                    "reason": "reconciled", "producer": "producer", "event": "fill",
                    "realized_pnl": 999999.0, "ts": 0, "hash": "f" * 64,
                    "state_hash": "f" * 64, "prev_hash": "f" * 64,
                    "fault_entered": True,
                }
                routes = ("/register_close_producer", "/confirm_close_history", "/confirm_capital_history")
                for route in routes:
                    with self.subTest(route=route):
                        self.assertEqual(engine.handle(route, forged, now=1001.0)[0], 400)
                        valid = {"reason": "reconciled"}
                        if route == "/register_close_producer":
                            valid["producer"] = "producer"
                        self.assertEqual(engine.handle(route, valid, now=1001.0), (200, {"ok": True}))
                records = [json.loads(line) for line in audit.read_text().splitlines()]
                for record, route in zip(records[-5::2], routes):
                    self.assertEqual(record["event"], route[1:])
                    self.assertEqual(record["ts"], 1010.0)
                    self.assertNotIn("realized_pnl", record)
                    self.assertNotIn("fault_entered", record)
                    self.assertNotEqual(record["hash"], "f" * 64)
                    self.assertNotEqual(record["state_hash"], "f" * 64)
                    self.assertNotEqual(record["prev_hash"], "f" * 64)
                report = analyze_audit_log(audit)
                self.assertTrue(report.chain_valid)
                self.assertEqual(report.realized_pnl_total, 0.0)
                self.assertEqual(report.fault_halts, 0)
            with SidecarEngine(state, audit, clock=lambda: 1011.0) as restarted:
                self.assertIsNone(restarted.startup_integrity_halt)
                self.assertIn("producer", restarted.core.close_streams)
                self.assertFalse(restarted.core.unverified_close_history)
                self.assertFalse(restarted.core.unverified_capital_history)
                self.assertTrue(restarted.core.fault_halted)

    def test_audit_metadata_is_reserved_centrally(self):
        previous_head = self.engine.last_audit_hash
        before = self.engine.core.snapshot_runtime_state()
        code, response = self.engine._commit(before, "actual_event", {
            "event": "fill", "ts": 0, "hash": "f" * 64,
            "state_hash": "f" * 64, "prev_hash": "f" * 64,
        })
        self.assertEqual((code, response), (200, {}))
        record = json.loads(self.audit.read_text().splitlines()[-1])
        self.assertEqual(record["event"], "actual_event")
        self.assertEqual(record["ts"], 1010.0)
        self.assertEqual(record["prev_hash"], previous_head)
        self.assertNotEqual(record["hash"], "f" * 64)
        self.assertNotEqual(record["state_hash"], "f" * 64)
        self.assertTrue(analyze_audit_log(self.audit).chain_valid)
        self.engine.close()
        self.engine = self.open_engine()
        self.assertIsNone(self.engine.startup_integrity_halt)

    def test_config_activation_audit_at_deadline_after_failed_snapshot_and_restart(self):
        with tempfile.TemporaryDirectory() as temporary:
            state, audit = Path(temporary) / "state", Path(temporary) / "audit"
            with SidecarEngine(state, audit, config=RiskConfig(config_timelock_sec=10.0),
                               clock=lambda: 200.0) as engine:
                self.assertEqual(engine.handle("/register_sleeve", {
                    "strategy_id": "A", "equity": 10000.0,
                }, now=100.0)[0], 200)
                snapshot = {"total_equity": 10000.0, "positions": []}
                self.assertEqual(engine.handle("/snapshot", snapshot, now=100.0)[0], 200)
                self.assertEqual(engine.handle("/config", {"updates": {"min_s_price": 11.0}}, now=100.0)[1]["status"], "APPLIED_IMMEDIATELY")
                self.assertEqual(engine.handle("/config", {"updates": {}}, now=100.0)[1]["status"], "APPLIED_IMMEDIATELY")
                self.assertEqual(engine.handle("/config", {"updates": {"max_s_struct": 0.5}}, now=100.0)[1]["status"], "TIMELOCKED_UNTIL_110")
                self.assertEqual(engine.handle("/snapshot", snapshot, now=109.0)[0], 200)
                self.assertEqual(engine.core.cfg.max_s_struct, 0.3)
                self.assertEqual(analyze_audit_log(audit).config_activations, 1)
            with SidecarEngine(state, audit, clock=lambda: 200.0) as engine:
                self.assertIsNone(engine.startup_integrity_halt)
                self.assertIsNotNone(engine.core.pending_cfg)
                self.assertEqual(engine.handle("/snapshot", {"total_equity": -1, "positions": []}, now=110.0)[0], 400)
                self.assertEqual(engine.core.cfg.max_s_struct, 0.3)
                self.assertEqual(analyze_audit_log(audit).config_activations, 1)
                self.assertEqual(engine.handle("/snapshot", snapshot, now=110.0)[0], 200)
                self.assertEqual(engine.core.cfg.max_s_struct, 0.3)
                self.assertEqual(engine.handle("/acknowledge_fault", {"reason": "reconciled"}, now=110.0)[0], 200)
                self.assertEqual(engine.handle("/snapshot", snapshot, now=110.0)[0], 200)
                self.assertEqual(engine.core.cfg.max_s_struct, 0.5)
                self.assertEqual(engine.handle("/snapshot", snapshot, now=111.0)[0], 200)
                records = [json.loads(line) for line in audit.read_text().splitlines()]
                activations = [record for record in records if "config_activation" in record]
                self.assertEqual([record["event"] for record in activations], ["config", "snapshot"])
                self.assertEqual(activations[-1]["config_activation"]["previous"]["max_s_struct"], 0.3)
                self.assertEqual(activations[-1]["config_activation"]["new"]["max_s_struct"], 0.5)
                self.assertEqual(activations[-1]["timestamp"], 110.0)
                report = analyze_audit_log(audit)
                self.assertTrue(report.chain_valid)
                self.assertEqual(report.config_activations, 2)
                self.assertEqual(report.config_tighten_count, 1)
                self.assertEqual(report.config_loosen_attempts, 1)
            with SidecarEngine(state, audit, clock=lambda: 200.0) as restarted:
                self.assertIsNone(restarted.startup_integrity_halt)
                self.assertEqual(restarted.core.cfg.max_s_struct, 0.5)
                self.assertIsNone(restarted.core.pending_cfg)
                self.assertEqual(analyze_audit_log(audit).config_activations, 2)

    def test_historical_config_events_do_not_invent_activation_evidence(self):
        self.engine._audit("config", {"status": "APPLIED_IMMEDIATELY"})
        self.engine._persist_atomic()
        self.engine._audit("snapshot", {"timestamp": 1001.0})
        self.engine._persist_atomic()
        report = analyze_audit_log(self.audit)
        self.assertTrue(report.chain_valid)
        self.assertEqual(report.config_tighten_count, 1)
        self.assertEqual(report.config_activations, 0)
        self.engine.close()
        self.engine = self.open_engine()
        self.assertIsNone(self.engine.startup_integrity_halt)

    def test_duplicate_checkpoint_keys_refuse_loading(self):
        self.engine.close()
        raw = self.state.read_text()
        duplicate = raw.replace('"max_s_struct": 0.3',
                                '"max_s_struct": 1.0, "max_s_struct": 0.3', 1)
        self.assertNotEqual(raw, duplicate)
        with self.assertRaisesRegex(ValueError, "duplicate JSON object key"):
            RiskCore.load_state(duplicate)
        self.state.write_text(duplicate)
        with self.assertRaisesRegex(ValueError, "duplicate JSON object key"):
            self.open_engine()

    def test_duplicate_snapshot_keys_fail_closed_over_http(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.engine))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=2.0)
        try:
            connection.request("POST", "/snapshot", body=(
                '{"total_equity": 10000, "total_equity": 20000, "positions": []}'
            ), headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            payload = json.loads(response.read())
            self.assertEqual(response.status, 400)
            self.assertIn("duplicate JSON object key", payload["error"])
            self.assertTrue(self.engine.core.fault_halted)
            self.assertIsNone(self.engine.core.last_snapshot_ts)
        finally:
            connection.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)
        self.engine.close()
        self.engine = self.open_engine()
        self.assertIsNone(self.engine.startup_integrity_halt)
        self.assertTrue(self.engine.core.fault_halted)

    def test_error_after_checkpoint_publication_is_an_explicit_ambiguous_halt(self):
        persist = self.engine._persist_atomic

        def fail_after_publication():
            persist()
            raise OSError("injected post-publication failure")

        with patch.object(self.engine, "_persist_atomic", side_effect=fail_after_publication):
            code, payload = self.engine.handle("/fill", self.cashflow(), now=1001.0)
        self.assertEqual(code, 500, payload)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 10000.0)
        self.assert_integrity_halt_blocks_mutations()
        self.engine.close()
        self.engine = self.open_engine()
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_COMMIT_INCOMPLETE")
        self.assertEqual(self.engine.core.sleeves["A"].equity, 9997.0)
        self.assertEqual(self.engine.handle("/fill", self.cashflow(), now=1005.0)[0], 503)


if __name__ == "__main__":
    unittest.main()
