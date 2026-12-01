"""Regression checks for consistent asset identity in volatility accounting."""

import argparse
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from inverse_fragility import hyperliquid_paper
from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.hyperliquid_paper import BookSnapshot, PaperSession
from inverse_fragility.risk_core import Position, RiskCore, TradeIntent
from inverse_fragility.sidecar import SidecarEngine
from tests.test_hardening import _SummaryClient


class VolatilityIdentityTests(unittest.TestCase):
    def make_core(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        return core

    def intent(self, asset, notional=3000.0):
        return TradeIntent("A", asset, "venue", "USDC", "long", notional)

    def test_snapshot_alias_cannot_bypass_price_survival(self):
        for asset in ("BTC", "btc", " Btc "):
            with self.subTest(asset=asset):
                core = self.make_core()
                core.on_snapshot(1000, 10000, [], {"BTC": 0.5})
                decision = core.evaluate(self.intent(asset), 1000)
                self.assertEqual((decision.action, decision.approved_notional), ("RESIZE", 400.0))
                self.assertEqual(decision.s_price, 10.0)

    def test_seed_and_existing_position_use_same_asset_estimate(self):
        core = self.make_core()
        core.observe_returns(" btc ", [0.5])
        core.on_snapshot(1000, 10000, [Position("A", "btc", "venue", "USDC", "long", 300)],
                         sleeve_unrealized_pnl={"A": 0.0})
        decision = core.evaluate(self.intent("BTC", 1000), 1000)
        self.assertEqual((decision.action, decision.approved_notional), ("RESIZE", 100.0))
        self.assertEqual(decision.s_price, 10.0)

    def test_alias_observations_update_one_estimator(self):
        core = self.make_core()
        core.observe_returns("btc", [0.5])
        core.on_snapshot(1000, 10000, [], {" BTC ": 0.1})
        self.assertEqual(set(core.vols), {"BTC"})
        self.assertAlmostEqual(core.get_vol_state("btc").sigma_fast, 0.34)
        self.assertAlmostEqual(core.get_vol_state(" BTC ").sigma_slow, 0.48)
        self.assertEqual(core.sigma_eff("ETH"), 0.05)

    def test_direct_sigma_rejects_invalid_horizon_and_clamps_positive_dust(self):
        core = self.make_core()
        state = core.dump_state()
        for horizon in (True, False, None, "1", float("nan"), float("inf"),
                        -float("inf"), 0.0, -1.0, 10**400):
            with self.subTest(horizon=horizon):
                with self.assertRaises(ValueError):
                    core.sigma_eff("BTC", horizon)
                self.assertEqual(core.dump_state(), state)
        self.assertEqual(core.sigma_eff("BTC", 5e-324), core.sigma_eff("BTC", 1e-4))
        self.assertAlmostEqual(core.sigma_eff("BTC", 4.0), 0.1)

    def test_slippage_brake_uses_same_estimate(self):
        core = self.make_core()
        core.on_snapshot(1000, 10000, [], {"BTC": 0.5})
        decision = core.evaluate(self.intent("btc", 100), 1000)
        core.on_fill(decision.order_id, "A", 0, 0, 1000, expected_price=100,
                     actual_price=105, asset="btc", side="long", is_close=False,
                     counts_for_canary=False, filled_notional=105)
        self.assertFalse(core.sleeves["A"].in_canary)

    def test_legacy_volatility_collisions_merge_conservatively_and_round_trip(self):
        data = json.loads(self.make_core().dump_state())
        data["vols"] = {"BTC": {"sigma_fast": 0.5, "sigma_slow": 0.1},
                        " btc ": {"sigma_fast": 0.2, "sigma_slow": 0.4}}
        core = RiskCore.load_state(json.dumps(data))
        core.on_snapshot(1000, 10000, [])
        self.assertEqual(core.evaluate(self.intent("btc"), 1000).approved_notional, 400.0)
        self.assertEqual(json.loads(core.dump_state())["vols"],
                         {"BTC": {"sigma_fast": 0.5, "sigma_slow": 0.4}})
        restored = RiskCore.load_state(core.dump_state())
        self.assertEqual(restored.sigma_eff(" btc "), 0.5)

    def test_duplicate_snapshot_aliases_are_rejected_atomically(self):
        core = self.make_core()
        core.on_snapshot(1000, 10000, [], {"BTC": 0.5})
        before = core.dump_state()
        with self.assertRaises(ValueError):
            core.on_snapshot(1001, 10000, [], {"BTC": 0.4, " btc ": 0.1})
        self.assertTrue(core.fault_halted)
        self.assertEqual(core.vols, RiskCore.load_state(before).vols)
        self.assertEqual(core.last_snapshot_ts, 1000)

    def test_sidecar_seed_snapshot_restart_and_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            state, audit = Path(directory) / "state.json", Path(directory) / "audit.jsonl"
            with SidecarEngine(state, audit, clock=lambda: 1000) as engine:
                self.assertEqual(engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000}, now=1000)[0], 200)
                code, payload = engine.handle("/seed_returns", {"asset": " btc ", "returns": [0.5]}, now=1000)
                self.assertEqual((code, payload["sigma_fast"]), (200, 0.5))
                self.assertEqual(engine.handle("/snapshot", {"total_equity": 10000, "positions": []}, now=1000)[0], 200)
                code, decision = engine.handle("/evaluate", {"intent": {
                    "strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC",
                    "side": "long", "desired_notional": 3000}}, now=1000)
                self.assertEqual((code, decision["approved_notional"], decision["s_price"]), (200, 400.0, 10.0))
            with SidecarEngine(state, audit, clock=lambda: 1000) as engine:
                self.assertEqual(engine.core.sigma_eff(" BtC "), 0.5)
            self.assertTrue(analyze_audit_log(audit).chain_valid)

    def test_sidecar_snapshot_alias_and_duplicate_rejection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with SidecarEngine(root / "state.json", root / "audit.jsonl", clock=lambda: 1000) as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000}, now=1000)
                engine.handle("/snapshot", {"total_equity": 10000, "positions": [],
                                            "asset_daily_returns": {"BTC": 0.5}}, now=1000)
                code, decision = engine.handle("/evaluate", {"intent": {
                    "strategy_id": "A", "asset": "btc", "venue": "venue", "collateral": "USDC",
                    "side": "long", "desired_notional": 3000}}, now=1000)
                self.assertEqual((code, decision["approved_notional"], decision["s_price"]), (200, 400.0, 10.0))
                code, _ = engine.handle("/snapshot", {"total_equity": 10000, "positions": [],
                    "asset_daily_returns": {"BTC": 0.4, " btc ": 0.1}}, now=1001)
                self.assertEqual(code, 400)
                self.assertTrue(engine.core.fault_halted)
                self.assertEqual(engine.core.sigma_eff("btc"), 0.5)
                self.assertIn(decision["order_id"], engine.core.in_flight)
            self.assertTrue(analyze_audit_log(root / "audit.jsonl").chain_valid)

    def test_paper_shock_uses_seeded_alias(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with SidecarEngine(root / "state.json", root / "audit.jsonl") as engine:
                self.assertEqual(engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000})[0], 200)
                engine.core.observe_returns("BTC", [0.5])
                session = PaperSession(engine, None, SimpleNamespace(coin="btc", strategy_id="A", equity=10000), root / "ticks")
                def book(timestamp, mid):
                    return BookSnapshot("btc", int(timestamp * 1000), timestamp, mid, mid, mid,
                                        0.0, ((mid, 1.0),), ((mid, 1.0),), 0.0)
                self.assertIsNone(session._observe_market_volatility(book(86400, 100)))
                self.assertIsNone(session._observe_market_volatility(book(86410, 120)))

    def test_paper_summary_with_noncanonical_coin(self):
        with tempfile.TemporaryDirectory() as directory:
            args = argparse.Namespace(
                coin="btc", strategy_id="A", equity=10000.0, duration=0.1, poll_sec=0.05,
                context_sec=100.0, lookback_sec=1.0, max_hold_sec=100.0, fee_bps=5.0,
                horizon_days=1.0, seed_days=30, timeout_sec=1.0, stale_action_sec=10.0,
                book_freshness_sec=5.0, context_stale_sec=60.0, max_retries=0,
                backoff_base_sec=0.01, backoff_max_sec=0.02, out_dir=directory, clean=True,
            )
            with patch.object(hyperliquid_paper, "HyperliquidPublicClient", _SummaryClient):
                summary = hyperliquid_paper.run_paper_session(args)
            stored = json.loads((Path(directory) / "state.json").read_text())["vols"]["BTC"]
            self.assertEqual(summary["initialization"]["sigma_fast"], round(stored["sigma_fast"], 10))
            self.assertEqual(summary["initialization"]["sigma_slow"], round(stored["sigma_slow"], 10))


if __name__ == "__main__":
    unittest.main()
