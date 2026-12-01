"""Health and forensic evidence for risk-gate state transitions."""

import json
import tempfile
import unittest
from pathlib import Path

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.sidecar import SidecarEngine


class OperationalHealthTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.state = root / "state.json"
        self.audit = root / "audit.jsonl"
        self.engine = SidecarEngine(self.state, self.audit)
        self.addCleanup(self.engine.close)

    def register_and_snapshot(self, positions=None):
        self.assertEqual(self.engine.handle("/register_sleeve", {
            "strategy_id": "A", "equity": 10000.0,
        }, now=999.0)[0], 200)
        self.assertEqual(self.engine.handle("/register_close_producer", {
            "producer": "fixture", "reason": "test fixture",
        }, now=999.0)[0], 200)
        self.assertEqual(self.engine.handle("/snapshot", {
            "total_equity": 10000.0, "positions": positions or [],
            "sleeve_unrealized_pnl": {"A": 0.0},
        }, now=1000.0)[0], 200)

    def test_health_distinguishes_liveness_from_gate_readiness(self):
        code, health = self.engine.handle("/health", {}, now=999.0)
        self.assertEqual(code, 200)
        self.assertEqual(health["status"], "degraded")
        self.assertFalse(health["risk_gate_ready"])
        self.assertIn("NO_SNAPSHOT", health["readiness_reasons"])

        self.register_and_snapshot()
        code, health = self.engine.handle("/health", {}, now=1000.0)
        self.assertEqual(code, 200)
        self.assertEqual(health["status"], "ok")
        self.assertTrue(health["risk_gate_ready"])
        self.assertEqual(health["snapshot_age_sec"], 0.0)

        code, health = self.engine.handle("/health", {}, now=1031.0)
        self.assertEqual(code, 200)
        self.assertEqual(health["status"], "degraded")
        self.assertFalse(health["risk_gate_ready"])
        self.assertIn("STALE_SNAPSHOT", health["readiness_reasons"])

        code, health = self.engine.handle("/health", {}, now=999.0)
        self.assertEqual(code, 200)
        self.assertFalse(health["risk_gate_ready"])
        self.assertIn("CLOCK_STEPBACK", health["readiness_reasons"])

    def test_health_stays_strict_json_when_snapshot_age_overflows(self):
        self.assertEqual(self.engine.handle("/register_sleeve", {
            "strategy_id": "A", "equity": 10000.0,
        }, now=1e308)[0], 200)
        self.assertEqual(self.engine.handle("/snapshot", {
            "total_equity": 10000.0, "positions": [],
        }, now=1e308)[0], 200)
        code, health = self.engine.handle("/health", {}, now=-1e308)
        self.assertEqual(code, 200)
        self.assertIsNone(health["snapshot_age_sec"])
        self.assertIn("SNAPSHOT_AGE_UNREPRESENTABLE", health["readiness_reasons"])
        self.assertFalse(health["risk_gate_ready"])
        json.dumps(health, allow_nan=False)

    def test_missing_positions_faults_without_erasing_exposure_across_restart(self):
        position = {
            "strategy_id": "A", "asset": "BTC", "venue": "venue",
            "collateral": "USDC", "side": "long", "notional": 3000.0,
        }
        self.register_and_snapshot([position])
        intent = {
            "strategy_id": "A", "asset": "BTC", "venue": "venue",
            "collateral": "USDC", "side": "long", "desired_notional": 3000.0,
        }
        self.assertEqual(self.engine.handle("/evaluate", {"intent": intent}, now=1000.5)[1]["reason"],
                         "STRUCTURAL_BULKHEAD_FULL")
        code, response = self.engine.handle("/snapshot", {"total_equity": 10000.0}, now=1001.0)
        self.assertEqual(code, 400)
        self.assertIn("positions is required", response["error"])
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(len(self.engine.core.positions), 1)
        self.assertEqual(self.engine.core.positions[0].notional, 3000.0)
        self.assertEqual(self.engine.core.last_snapshot_ts, 1000.0)
        self.assertEqual(self.engine.handle("/evaluate", {"intent": intent}, now=1002.0)[1]["reason"],
                         "FAULT_HALT_OPERATOR_RESET_REQUIRED")
        self.engine.close()
        with SidecarEngine(self.state, self.audit, clock=lambda: 1002.0) as restarted:
            self.assertTrue(restarted.core.fault_halted)
            self.assertEqual(len(restarted.core.positions), 1)
            self.assertEqual(restarted.core.positions[0].notional, 3000.0)
            self.assertEqual(restarted.handle("/snapshot", {
                "total_equity": 10000.0, "positions": [position],
                "sleeve_unrealized_pnl": {"A": 0.0},
            }, now=1003.0)[0], 200)
            self.assertEqual(restarted.handle("/evaluate", {"intent": intent}, now=1004.0)[1]["reason"],
                             "FAULT_HALT_OPERATOR_RESET_REQUIRED")
            self.assertEqual(restarted.handle("/snapshot", {
                "total_equity": 10000.0, "positions": [],
            }, now=1005.0)[0], 200)
            self.assertEqual(restarted.core.positions, [])
            self.assertTrue(restarted.core.fault_halted)
        report = analyze_audit_log(self.audit)
        self.assertTrue(report.chain_valid)
        self.assertEqual(report.fault_halts, 1)
        self.assertEqual(report.rejected_events, 1)

    def test_snapshot_omission_retains_stress_and_explicit_one_resets_it(self):
        self.register_and_snapshot()
        for timestamp, payload, expected in (
            (1001.0, {"market_stress_mult": 2.0}, 2.0),
            (1002.0, {}, 2.0),
            (1003.0, {"market_stress_mult": 1.0}, 1.0),
        ):
            code, response = self.engine.handle("/snapshot", {
                "total_equity": 10000.0, "positions": [], **payload,
            }, now=timestamp)
            self.assertEqual(code, 200, response)
            self.assertEqual(self.engine.core.market_stress_mult, expected)
        self.assertEqual(self.engine.handle("/snapshot", {
            "total_equity": 10000.0, "positions": [], "market_stress_mult": None,
        }, now=1004.0)[0], 400)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(self.engine.core.market_stress_mult, 1.0)

    def test_insolvency_is_visible_in_health_and_forensics_once(self):
        positions = [
            {"strategy_id": "A", "asset": asset, "venue": "venue", "collateral": "USDC",
             "side": side, "notional": 10000.0, "position_id": identity, "unrealized_pnl": 0.0}
            for asset, side, identity in (("BTC", "short", "loss"), ("ETH", "long", "gain"))
        ]
        self.register_and_snapshot(positions)
        for sequence, (timestamp, pnl, identity) in enumerate(
            ((1001.0, -15000.0, "loss"), (1002.0, 1000.0, "gain")), start=1
        ):
            self.assertEqual(self.engine.handle("/fill", {
                "strategy_id": "A", "realized_pnl": pnl, "raw_return": pnl / 10000.0,
                "position_id": identity, "released_unrealized_pnl": 0.0,
                "close_producer": "fixture", "close_sequence": sequence,
                "execution_id": f"fill-{sequence}",
            }, now=timestamp)[0], 200)
        _, health = self.engine.handle("/health", {}, now=1002.0)
        self.assertEqual(health["status"], "halted")
        self.assertFalse(health["risk_gate_ready"])
        self.assertIn("FAULT_HALTED", health["readiness_reasons"])
        records = [json.loads(line) for line in self.audit.read_text().splitlines()]
        fills = [record for record in records if record["event"] == "fill"]
        self.assertTrue(fills[0]["fault_entered"])
        self.assertIn("negative", fills[0]["fault_reason"])
        self.assertFalse(fills[1].get("fault_entered", False))
        report = analyze_audit_log(self.audit)
        self.assertTrue(report.chain_valid)
        self.assertEqual(report.fault_halts, 1)

    def test_rejected_fill_records_new_halt_without_double_counting(self):
        self.register_and_snapshot()
        for timestamp in (1001.0, 1002.0):
            self.assertEqual(self.engine.handle("/fill", {
                "strategy_id": "A", "realized_pnl": "invalid", "raw_return": 0.0,
            }, now=timestamp)[0], 400)
        report = analyze_audit_log(self.audit)
        self.assertTrue(report.chain_valid)
        self.assertEqual(report.rejected_events, 2)
        self.assertEqual(report.fault_halts, 1)
        self.assertEqual(self.engine.handle("/health", {}, now=1002.0)[1]["status"], "halted")

    def test_explicit_fault_is_not_double_counted(self):
        self.register_and_snapshot()
        self.assertEqual(self.engine.mark_fault("operator test", now=1001.0)[0], 200)
        report = analyze_audit_log(self.audit)
        self.assertTrue(report.chain_valid)
        self.assertEqual(report.fault_halts, 1)

    def test_snapshot_insolvency_has_audited_halt(self):
        self.register_and_snapshot()
        position = {
            "strategy_id": "A", "asset": "BTC", "venue": "venue",
            "collateral": "USDC", "side": "long", "notional": 10000.0,
        }
        code, _ = self.engine.handle("/snapshot", {
            "total_equity": 0.0, "positions": [position],
            "sleeve_unrealized_pnl": {"A": -12000.0},
        }, now=1001.0)
        self.assertEqual(code, 200)
        self.assertEqual(self.engine.handle("/health", {}, now=1001.0)[1]["status"], "halted")
        self.assertEqual(analyze_audit_log(self.audit).fault_halts, 1)

    def test_capital_flow_insolvency_has_audited_halt(self):
        self.register_and_snapshot()
        position = {
            "strategy_id": "A", "asset": "BTC", "venue": "venue",
            "collateral": "USDC", "side": "long", "notional": 10000.0,
        }
        self.assertEqual(self.engine.handle("/snapshot", {
            "total_equity": 1000.0, "positions": [position],
            "sleeve_unrealized_pnl": {"A": -9000.0},
        }, now=1001.0)[0], 200)
        self.assertEqual(self.engine.handle("/capital_flow", {
            "strategy_id": "A", "delta_amount": -2000.0,
            "capital_flow_producer": "test", "capital_flow_sequence": 1,
        }, now=1002.0)[0], 200)
        self.assertEqual(self.engine.handle("/health", {}, now=1002.0)[1]["status"], "halted")
        self.assertEqual(analyze_audit_log(self.audit).fault_halts, 1)

    def test_restart_keeps_halt_visible(self):
        self.register_and_snapshot([{
            "strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC",
            "side": "short", "notional": 10000.0,
        }])
        self.assertEqual(self.engine.handle("/fill", {
            "strategy_id": "A", "realized_pnl": -15000.0, "raw_return": -1.5,
            "close_producer": "fixture", "close_sequence": 1, "execution_id": "fill-1",
        }, now=1001.0)[0], 200)
        self.engine.close()
        with SidecarEngine(self.state, self.audit) as restarted:
            code, health = restarted.handle("/health", {}, now=1002.0)
            self.assertEqual(code, 200)
            self.assertEqual(health["status"], "halted")
            self.assertIn("NO_SNAPSHOT", health["readiness_reasons"])
            self.assertEqual(analyze_audit_log(self.audit).fault_halts, 1)


if __name__ == "__main__":
    unittest.main()
