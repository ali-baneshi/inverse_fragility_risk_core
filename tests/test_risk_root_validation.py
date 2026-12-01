"""Risk-root validation matches the identities used by structural checks."""

import tempfile
import unittest
from pathlib import Path

from inverse_fragility.risk_core import Position, RiskCore, TradeIntent
from inverse_fragility.sidecar import SidecarEngine


class RiskRootValidationTests(unittest.TestCase):
    def test_invalid_intent_roots_are_rejected_without_exception(self):
        for root in ("root:", "ROOT: ", " root:  "):
            with self.subTest(root=root), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary)
                with SidecarEngine(path / "state.json", path / "audit.jsonl") as engine:
                    self.assertEqual(engine.handle("/register_sleeve", {
                        "strategy_id": "A", "equity": 10000.0,
                    }, now=1.0)[0], 200)
                    self.assertEqual(engine.handle("/snapshot", {
                        "total_equity": 10000.0, "positions": [],
                    }, now=2.0)[0], 200)
                    code, result = engine.handle("/evaluate", {"intent": {
                        "strategy_id": "A", "asset": "BTC", "venue": "venue",
                        "collateral": "USDC", "side": "long", "desired_notional": 100.0,
                        "risk_roots": [root],
                    }}, now=3.0)
                    self.assertEqual(code, 400)
                    self.assertIn("risk_root", result["error"])
                    self.assertEqual(engine.core.in_flight, {})

    def test_invalid_snapshot_roots_latch_fault_and_survive_restart(self):
        for root in ("root:", "ROOT: ", " root:  "):
            with self.subTest(root=root), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary)
                with SidecarEngine(path / "state.json", path / "audit.jsonl") as engine:
                    self.assertEqual(engine.handle("/register_sleeve", {
                        "strategy_id": "A", "equity": 10000.0,
                    }, now=1.0)[0], 200)
                    code, result = engine.handle("/snapshot", {
                        "total_equity": 10000.0,
                        "positions": [{
                            "strategy_id": "A", "asset": "BTC", "venue": "venue",
                            "collateral": "USDC", "side": "long", "notional": 100.0,
                            "risk_roots": [root],
                        }],
                        "sleeve_unrealized_pnl": {"A": 0.0},
                    }, now=2.0)
                    self.assertEqual(code, 400)
                    self.assertIn("risk_root", result["error"])
                    self.assertTrue(engine.core.fault_halted)
                    self.assertEqual(engine.core.positions, [])
                with SidecarEngine(path / "state.json", path / "audit.jsonl") as restored:
                    self.assertTrue(restored.core.fault_halted)
                    self.assertEqual(restored.core.positions, [])

    def test_valid_prefixed_roots_still_approve(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            with SidecarEngine(path / "state.json", path / "audit.jsonl") as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1.0)
                engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=2.0)
                code, result = engine.handle("/evaluate", {"intent": {
                    "strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC",
                    "side": "long", "desired_notional": 100.0, "risk_roots": [" root:eth "],
                }}, now=3.0)
                self.assertEqual(code, 200)
                self.assertEqual(result["action"], "ALLOW")

    def test_whitespace_after_prefix_does_not_bypass_structural_overlap(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        core.on_snapshot(1.0, 10000.0, [Position(
            "A", "BTC", "venue1", "USDC", "long", 2900.0, risk_roots=("root: ETH",),
        )], sleeve_unrealized_pnl={"A": 0.0})
        result = core.evaluate(TradeIntent(
            "A", "ETH", "venue2", "USDT", "long", 500.0,
        ), now=2.0)
        self.assertEqual(result.action, "RESIZE")
        self.assertEqual(result.approved_notional, 100.0)


if __name__ == "__main__":
    unittest.main()
