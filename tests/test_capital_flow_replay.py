"""Capital movements require durable identities and fresh account reconciliation."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.risk_core import RiskCore, TradeIntent
from inverse_fragility.sidecar import SidecarEngine


class CapitalFlowReplayTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.state, self.audit = root / "state.json", root / "audit.jsonl"
        self.engine = SidecarEngine(self.state, self.audit)
        self.addCleanup(lambda: self.engine.close())
        self.assertEqual(self.engine.handle("/register_sleeve", {
            "strategy_id": "A", "equity": 10000.0,
        }, now=1.0)[0], 200)
        self.assertEqual(self.engine.handle("/snapshot", {
            "total_equity": 10000.0, "positions": [],
        }, now=2.0)[0], 200)
        self.flow = {"strategy_id": "A", "delta_amount": 10000.0,
                     "capital_flow_producer": "bank", "capital_flow_sequence": 1}

    def test_retry_restart_and_reconciliation_gate(self):
        self.assertEqual(self.engine.handle("/capital_flow", self.flow, now=3.0),
                         (200, {"ok": True, "duplicate": False,
                                "sleeve": vars(self.engine.core.sleeves["A"])}))
        self.assertEqual(self.engine.core.sleeves["A"].equity, 20000.0)
        self.assertTrue(self.engine.core.recon_mismatch)
        intent = {"strategy_id": "A", "asset": "BTC", "venue": "v", "collateral": "USDC",
                  "side": "long", "desired_notional": 8000.0}
        self.assertEqual(self.engine.handle("/evaluate", {"intent": intent}, now=4.0)[1]["reason"],
                         "RECONCILIATION_MISMATCH_HALT")
        self.engine.close()
        self.engine = SidecarEngine(self.state, self.audit)
        code, result = self.engine.handle("/capital_flow", self.flow, now=5.0)
        self.assertEqual(code, 200)
        self.assertTrue(result["duplicate"])
        self.assertEqual(self.engine.core.sleeves["A"].equity, 20000.0)
        self.assertTrue(self.engine.core.recon_mismatch)
        self.assertEqual(self.engine.handle("/snapshot", {
            "total_equity": 10000.0, "positions": [],
        }, now=6.0)[0], 200)
        self.assertTrue(self.engine.core.recon_mismatch)
        self.assertEqual(self.engine.handle("/evaluate", {"intent": intent}, now=7.0)[1]["reason"],
                         "RECONCILIATION_MISMATCH_HALT")
        self.assertEqual(self.engine.handle("/snapshot", {
            "total_equity": 20000.0, "positions": [],
        }, now=8.0)[0], 200)
        self.assertFalse(self.engine.core.recon_mismatch)
        self.assertTrue(self.engine.handle("/capital_flow", self.flow, now=9.0)[1]["duplicate"])
        decision = self.engine.handle("/evaluate", {"intent": intent}, now=10.0)[1]
        self.assertEqual(decision["approved_notional"], 6000.0)

    def test_zero_and_negative_flows_and_invalid_timestamps(self):
        core = self.engine.core
        self.assertTrue(core.record_capital_flow("A", 0.0, False, "zero", 1, 2.0))
        self.assertFalse(core.record_capital_flow("A", 0.0, False, "zero", 1, 2.0))
        self.assertEqual(core.sleeves["A"].equity, 10000.0)
        self.assertTrue(core.record_capital_flow("A", -100.0, True, "withdrawal", 1, 2.0))
        self.assertEqual(core.sleeves["A"].equity, 9900.0)
        self.assertTrue(core.recon_mismatch)
        before = core.dump_state()
        with self.assertRaises(ValueError):
            core.record_capital_flow("A", -10000.0, False, "withdrawal", 2, 2.0)
        expected = json.loads(before)
        expected.update(fault_halted=True, fault_reason="INVALID_CAPITAL_FLOW", recon_mismatch=True)
        self.assertEqual(json.loads(core.dump_state()), expected)
        for timestamp in (None, True, float("nan"), float("inf"), -1.0):
            with self.subTest(timestamp=timestamp):
                candidate = RiskCore.load_state(before)
                with self.assertRaises(ValueError):
                    candidate.record_capital_flow("A", 1.0, False, "withdrawal", 2, timestamp)
                self.assertTrue(candidate.fault_halted)
                self.assertEqual(candidate.sleeves["A"].equity, 9900.0)
                self.assertEqual(candidate.capital_flow_streams["withdrawal"]["sequence"], 1)

    def test_direct_rejections_fault_without_financial_mutation(self):
        baseline = self.engine.core.dump_state()
        for args in (
            (None, 1.0, False, "bank", 1, 3.0),
            ("A", float("nan"), False, "bank", 1, 3.0),
            ("A", 1.0, "false", "bank", 1, 3.0),
            ("unknown", 1.0, False, "bank", 1, 3.0),
            ("A", -20000.0, False, "bank", 1, 3.0),
            ("A", 1e-13, False, "bank", 1, 3.0),
            ("A", -1e-13, False, "bank", 1, 3.0),
        ):
            with self.subTest(args=args):
                core = RiskCore.load_state(baseline)
                with self.assertRaises(ValueError):
                    core.record_capital_flow(*args)
                expected = json.loads(baseline)
                expected.update(fault_halted=True, fault_reason="INVALID_CAPITAL_FLOW", recon_mismatch=True)
                self.assertEqual(json.loads(core.dump_state()), expected)
                core = RiskCore.load_state(core.dump_state())
                core.on_snapshot(3.5, 10000.0, [])
                self.assertTrue(core.fault_halted)
                decision = core.evaluate(TradeIntent("A", "BTC", "v", "USDC", "long", 8000.0), 4.0)
                self.assertEqual(decision.reason, "FAULT_HALT_OPERATOR_RESET_REQUIRED")

    def test_conflict_gap_and_old_sequence_fault_without_credit(self):
        self.assertEqual(self.engine.handle("/capital_flow", self.flow, now=3.0)[0], 200)
        state = self.engine.core.dump_state()
        for changes in ({"delta_amount": 10001.0}, {"is_vault_sweep": True},
                        {"strategy_id": "different"}, {"capital_flow_sequence": 3}):
            with self.subTest(changes=changes):
                core = RiskCore.load_state(state)
                event = {**self.flow, **changes}
                with self.assertRaises(ValueError):
                    core.record_capital_flow(event["strategy_id"], event["delta_amount"],
                                             event.get("is_vault_sweep", False),
                                             event["capital_flow_producer"],
                                             event["capital_flow_sequence"], 4.0)
                self.assertTrue(core.fault_halted)
                self.assertEqual(core.sleeves["A"].equity, 20000.0)
        second = {**self.flow, "delta_amount": 1.0, "capital_flow_sequence": 2}
        self.assertEqual(self.engine.handle("/capital_flow", second, now=4.0)[0], 200)
        code, _ = self.engine.handle("/capital_flow", self.flow, now=5.0)
        self.assertEqual(code, 400)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 20001.0)
        self.engine.close()
        self.engine = SidecarEngine(self.state, self.audit)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(self.engine.core.capital_flow_streams["bank"]["sequence"], 2)

    def test_missing_identity_and_checkpoint_failure_never_claim_a_flow(self):
        code, _ = self.engine.handle("/capital_flow", {"strategy_id": "A", "delta_amount": 1.0}, now=3.0)
        self.assertEqual(code, 400)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 10000.0)
        with patch.object(self.engine, "_persist_atomic", side_effect=OSError("disk full")):
            self.assertEqual(self.engine.handle("/capital_flow", self.flow, now=4.0)[0], 500)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 10000.0)
        self.assertEqual(self.engine.core.capital_flow_streams, {})
        self.engine.close()
        self.engine = SidecarEngine(self.state, self.audit)
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_COMMIT_INCOMPLETE")

    def test_rejected_flows_halt_risk_and_persist_without_booking(self):
        cases = (
            ({"strategy_id": "A", "delta_amount": -100.0}, 3.0),
            ({**self.flow, "is_vault_sweep": "false"}, 3.0),
            ({**self.flow, "strategy_id": "missing"}, 3.0),
            ({**self.flow, "delta_amount": float("nan")}, 3.0),
            ({**self.flow, "delta_amount": -20000.0}, 3.0),
            ({**self.flow, "delta_amount": 1e-13}, 3.0),
            ({**self.flow, "delta_amount": -1e-13}, 3.0),
            ({**self.flow, "capital_flow_sequence": 3}, 3.0),
            ([], 3.0),
            (self.flow, float("nan")),
            (self.flow, 10 ** 400),
        )
        for body, now in cases:
            with self.subTest(body=body, now=now), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                state, audit = root / "state.json", root / "audit.jsonl"
                with SidecarEngine(state, audit) as engine:
                    self.assertEqual(engine.handle("/register_sleeve", {
                        "strategy_id": "A", "equity": 10000.0,
                    }, now=1.0)[0], 200)
                    self.assertEqual(engine.handle("/snapshot", {
                        "total_equity": 10000.0, "positions": [],
                    }, now=2.0)[0], 200)
                    self.assertEqual(engine.handle("/capital_flow", body, now=now)[0], 400)
                    self.assertEqual(engine.core.sleeves["A"].equity, 10000.0)
                    self.assertEqual(engine.core.capital_flow_streams, {})
                    self.assertTrue(engine.core.fault_halted)
                with SidecarEngine(state, audit) as engine:
                    self.assertTrue(engine.core.fault_halted)
                    self.assertEqual(engine.core.sleeves["A"].equity, 10000.0)
                    self.assertEqual(engine.core.capital_flow_streams, {})
                    self.assertEqual(engine.handle("/snapshot", {
                        "total_equity": 10000.0, "positions": [],
                    }, now=3.5)[0], 200)
                    decision = engine.handle("/evaluate", {"intent": {
                        "strategy_id": "A", "asset": "BTC", "venue": "v",
                        "collateral": "USDC", "side": "long", "desired_notional": 8000.0,
                    }}, now=4.0)[1]
                    self.assertEqual(decision["reason"], "FAULT_HALT_OPERATOR_RESET_REQUIRED")

    def test_concurrent_retries_apply_once(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(lambda _: self.engine.handle("/capital_flow", self.flow, now=3.0),
                                      range(20)))
        self.assertTrue(all(code == 200 for code, _ in responses))
        self.assertEqual(sum(not result["duplicate"] for _, result in responses), 1)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 20000.0)
        self.assertEqual(self.engine.core.capital_flow_streams["bank"]["sequence"], 1)

    def test_invalid_streams_and_untrusted_unsequenced_calls_are_rejected(self):
        self.assertEqual(self.engine.handle("/capital_flow", self.flow, now=3.0)[0], 200)
        state = json.loads(self.engine.core.dump_state())
        for key, value in (("sequence", True), ("sequence", 0), ("strategy_id", "missing"),
                           ("delta_amount", "1"), ("is_vault_sweep", 1)):
            with self.subTest(key=key):
                invalid = deepcopy(state)
                invalid["capital_flow_streams"]["bank"][key] = value
                with self.assertRaises(ValueError):
                    RiskCore.load_state(json.dumps(invalid))
        missing = deepcopy(state)
        missing.pop("capital_flow_streams")
        with self.assertRaises(ValueError):
            RiskCore.load_state(json.dumps(missing))
        unverified = deepcopy(state)
        unverified["unverified_capital_history"] = True
        with self.assertRaises(ValueError):
            RiskCore.load_state(json.dumps(unverified))

    def test_missing_direct_arguments_fault_and_gate_after_reload(self):
        baseline = self.engine.core.dump_state()
        for args in ((), ("A",), ("A", -100.0), ("A", -100.0, False),
                     ("A", -100.0, False, "bank"),
                     ("A", -100.0, False, "bank", 1)):
            with self.subTest(args=args):
                core = RiskCore.load_state(baseline)
                with self.assertRaises(ValueError):
                    core.record_capital_flow(*args)
                expected = json.loads(baseline)
                expected.update(fault_halted=True, fault_reason="INVALID_CAPITAL_FLOW", recon_mismatch=True)
                self.assertEqual(json.loads(core.dump_state()), expected)
                core = RiskCore.load_state(core.dump_state())
                core.on_snapshot(3.0, 10000.0, [])
                decision = core.evaluate(TradeIntent("A", "BTC", "v", "USDC", "long", 3000.0), 4.0)
                self.assertEqual(decision.reason, "FAULT_HALT_OPERATOR_RESET_REQUIRED")

    def test_capital_producer_count_is_bounded(self):
        core = self.engine.core
        for index in range(128):
            core.record_capital_flow("A", 0.0, False, f"producer-{index}", 1, 3.0)
        with self.assertRaisesRegex(ValueError, "producer limit"):
            core.record_capital_flow("A", 0.0, False, "extra", 1, 3.0)
        self.assertTrue(core.fault_halted)
        self.assertEqual(len(core.capital_flow_streams), 128)

    def test_pre_v8_requires_fresh_attested_cutover_and_acknowledgement(self):
        state = json.loads(self.engine.core.dump_state())
        state["schema_version"] = 7
        state.pop("capital_flow_streams")
        state.pop("unverified_capital_history")
        core = RiskCore.load_state(json.dumps(state))
        self.assertTrue(core.unverified_capital_history)
        self.assertTrue(core.fault_halted)
        with self.assertRaises(ValueError):
            core.acknowledge_fault("not reconciled")
        with self.assertRaises(ValueError):
            core.confirm_capital_history("no snapshot", 3.0)
        core.on_snapshot(3.0, 10000.0, [])
        with self.assertRaises(ValueError):
            core.confirm_capital_history("stale", 3.0 + core.cfg.lease_ttl_sec + 1.0)
        core.confirm_capital_history("independently reconciled legacy capital events", 3.0)
        self.assertTrue(core.fault_halted)
        core.acknowledge_fault("cutover checked")
        self.assertFalse(core.fault_halted)
        self.assertFalse(RiskCore.load_state(core.dump_state()).unverified_capital_history)

    def test_legacy_multiple_fences_require_all_confirmations(self):
        for version in (3, 6):
            with self.subTest(version=version):
                state = json.loads(self.engine.core.dump_state())
                state["schema_version"] = version
                core = RiskCore.load_state(json.dumps(state))
                self.assertTrue(core.unverified_close_history)
                self.assertTrue(core.unverified_capital_history)
                core.on_snapshot(3.0, 10000.0, [])
                core.confirm_capital_history("capital history checked", 3.0)
                with self.assertRaises(ValueError):
                    core.acknowledge_fault("close history remains")
                core.confirm_close_history("close history checked", 3.0)
                core = RiskCore.load_state(core.dump_state())
                self.assertFalse(core.unverified_close_history)
                self.assertFalse(core.unverified_capital_history)
                if version == 3:
                    self.assertTrue(core.unverified_legacy_equity)
                    with self.assertRaises(ValueError):
                        core.acknowledge_fault("unverified equity remains")
                else:
                    core.acknowledge_fault("both histories checked")
                    self.assertFalse(core.fault_halted)


if __name__ == "__main__":
    unittest.main()
