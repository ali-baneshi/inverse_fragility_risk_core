"""Per-position mark validation for multi-leg sleeves."""

import json
import tempfile
import unittest
from pathlib import Path

from inverse_fragility.risk_core import Position, RiskCore, TradeIntent
from inverse_fragility.sidecar import SidecarEngine

def _fixture_fill(core, *args, **kwargs):
    if kwargs.get("is_close", True):
        if "fixture" not in core.close_streams:
            core.register_close_producer("fixture", "test fixture")
        sequence = core.close_streams["fixture"]["sequence"] + 1
        kwargs.update(close_producer="fixture", close_sequence=sequence,
                      execution_id=f"fill-{sequence}")
    return core.on_fill(*args, **kwargs)


class LegAccountingTests(unittest.TestCase):
    def marked_core(self):
        core = RiskCore()
        core.register_sleeve("strategy", 10000.0)
        positions = [
            Position("strategy", "BTC", "venue", "USDC", "long", 1000.0,
                     position_id="loss", unrealized_pnl=-100.0),
            Position("strategy", "ETH", "venue", "USDC", "short", 1000.0,
                     position_id="gain", unrealized_pnl=100.0),
        ]
        core.on_snapshot(1000.0, 10000.0, positions,
                         sleeve_unrealized_pnl={"strategy": 0.0})
        return core

    def test_opening_reservation_cannot_settle_a_phantom_close(self):
        core = RiskCore()
        core.register_sleeve("strategy", 10000.0)
        core.on_snapshot(1000.0, 10000.0, [])
        decision = core.evaluate(
            TradeIntent("strategy", "BTC", "venue", "USDC", "long", 1000.0), 1001.0
        )
        with self.assertRaisesRegex(ValueError, "opening reservation"):
            _fixture_fill(core, decision.order_id, "strategy", 150.0, 0.05, 1002.0)
        self.assertTrue(core.fault_halted)
        self.assertEqual(core.sleeves["strategy"].equity, 10000.0)
        self.assertIn(decision.order_id, core.in_flight)
        self.assertEqual(core.positions, [])

    def test_unreserved_phantom_close_is_rejected(self):
        core = RiskCore()
        core.register_sleeve("strategy", 10000.0)
        core.on_snapshot(1000.0, 10000.0, [])
        with self.assertRaisesRegex(ValueError, "recorded position"):
            _fixture_fill(core, None, "strategy", 150.0, 0.05, 1001.0)
        self.assertTrue(core.fault_halted)
        self.assertEqual(core.sleeves["strategy"].equity, 10000.0)

    def test_zero_notional_position_cannot_authorize_a_phantom_close(self):
        for notional in (0.0, -0.0):
            with self.subTest(notional=notional):
                core = RiskCore()
                core.register_sleeve("strategy", 10000.0)
                empty_position = Position("strategy", "BTC", "venue", "USDC", "long", notional)
                with self.assertRaisesRegex(ValueError, "notional must be positive"):
                    core.on_snapshot(1000.0, 10000.0, [empty_position],
                                     sleeve_unrealized_pnl={"strategy": 0.0})
                self.assertTrue(core.fault_halted)
                self.assertEqual(core.positions, [])
                self.assertEqual(core.sleeves["strategy"].equity, 10000.0)
                with self.assertRaisesRegex(ValueError, "snapshot accepted since startup"):
                    _fixture_fill(core, None, "strategy", 1000000.0, 0.1, 1001.0,
                                 asset="BTC", side="short", released_unrealized_pnl=0.0)
                self.assertEqual(core.sleeves["strategy"].equity, 10000.0)

    def test_flat_sleeve_cannot_report_an_unbacked_unrealized_mark(self):
        for mark in (-100.0, 100.0):
            with self.subTest(mark=mark):
                core = RiskCore()
                core.register_sleeve("strategy", 10000.0)
                with self.assertRaisesRegex(ValueError, "without a position"):
                    core.on_snapshot(1000.0, 10000.0 + mark, [],
                                     sleeve_unrealized_pnl={"strategy": mark})
                self.assertTrue(core.fault_halted)
                self.assertIsNone(core.last_snapshot_ts)
                self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 0.0)

    def test_checkpoint_rejects_zero_notional_positions(self):
        payload = json.loads(self.marked_core().dump_state())
        payload["positions"][0]["notional"] = 0.0
        with self.assertRaisesRegex(ValueError, "notional must be positive"):
            RiskCore.load_state(json.dumps(payload))

    def test_checkpoint_rejects_flat_sleeve_with_unrealized_mark(self):
        payload = json.loads(self.marked_core().dump_state())
        payload["positions"] = []
        payload["sleeves"]["strategy"]["unrealized_pnl"] = 100.0
        with self.assertRaisesRegex(ValueError, "without a position"):
            RiskCore.load_state(json.dumps(payload))

    def test_sidecar_persists_zero_notional_snapshot_fault(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state, audit = root / "state.json", root / "audit.jsonl"
            with SidecarEngine(state, audit, clock=lambda: 1000.0) as engine:
                self.assertEqual(engine.handle("/register_sleeve", {
                    "strategy_id": "strategy", "equity": 10000.0,
                }, now=999.0)[0], 200)
                code, response = engine.handle("/snapshot", {
                    "total_equity": 10000.0,
                    "positions": [{"strategy_id": "strategy", "asset": "BTC",
                                   "venue": "venue", "collateral": "USDC",
                                   "side": "long", "notional": 0.0}],
                    "sleeve_unrealized_pnl": {"strategy": 0.0},
                }, now=1000.0)
                self.assertEqual(code, 400, response)
                self.assertTrue(engine.core.fault_halted)
                self.assertEqual(engine.core.positions, [])
            with SidecarEngine(state, audit, clock=lambda: 1001.0) as restored:
                self.assertTrue(restored.core.fault_halted)
                self.assertEqual(restored.core.sleeves["strategy"].equity, 10000.0)

    def test_restored_close_requires_new_snapshot(self):
        restored = RiskCore.load_state(self.marked_core().dump_state())
        with self.assertRaisesRegex(ValueError, "snapshot accepted since startup"):
            _fixture_fill(restored, None, "strategy", 100.0, 0.1, 1001.0,
                             released_unrealized_pnl=100.0, position_id="gain")
        self.assertTrue(restored.fault_halted)
        self.assertEqual(restored.sleeves["strategy"].equity, 10000.0)
        self.assertEqual(len(restored.positions), 2)
        exit_intent = TradeIntent("strategy", "ETH", "venue", "USDC", "long", 100.0,
                                  reduce_only=True)
        self.assertEqual(restored.evaluate(exit_intent, 1002.0).action, "ALLOW")

    def test_single_position_rejects_wrong_asset_or_closing_side(self):
        for asset, side in (("ETH", "short"), ("BTC", "long")):
            with self.subTest(asset=asset, side=side):
                core = RiskCore()
                core.register_sleeve("strategy", 10000.0)
                position = Position("strategy", "BTC", "venue", "USDC", "long", 1000.0)
                core.on_snapshot(1000.0, 10000.0, [position],
                                 sleeve_unrealized_pnl={"strategy": 0.0})
                with self.assertRaises(ValueError):
                    _fixture_fill(core, None, "strategy", 100.0, 0.1, 1001.0,
                                 asset=asset, side=side)
                self.assertTrue(core.fault_halted)
                self.assertEqual(core.sleeves["strategy"].equity, 10000.0)
                self.assertEqual(core.positions, [position])

    def test_sidecar_persists_rejected_phantom_close_and_reservation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state, audit = root / "state.json", root / "audit.jsonl"
            with SidecarEngine(state, audit, clock=lambda: 1002.0) as engine:
                self.assertEqual(engine.handle("/register_sleeve", {
                    "strategy_id": "strategy", "equity": 10000.0,
                }, now=999.0)[0], 200)
                self.assertEqual(engine.handle("/register_close_producer", {
                    "producer": "fixture", "reason": "test fixture",
                }, now=999.0)[0], 200)
                self.assertEqual(engine.handle("/snapshot", {
                    "total_equity": 10000.0, "positions": [],
                }, now=1000.0)[0], 200)
                code, decision = engine.handle("/evaluate", {"intent": {
                    "strategy_id": "strategy", "asset": "BTC", "venue": "venue",
                    "collateral": "USDC", "side": "long", "desired_notional": 1000.0,
                }}, now=1001.0)
                self.assertEqual(code, 200)
                code, _ = engine.handle("/fill", {
                    "order_id": decision["order_id"], "strategy_id": "strategy",
                    "realized_pnl": 150.0, "raw_return": 0.05,
                    "close_producer": "fixture", "close_sequence": 1, "execution_id": "fill-1",
                }, now=1002.0)
                self.assertEqual(code, 400)
                self.assertTrue(engine.core.fault_halted)
                self.assertEqual(engine.core.sleeves["strategy"].equity, 10000.0)
                self.assertIn(decision["order_id"], engine.core.in_flight)
            with SidecarEngine(state, audit, clock=lambda: 1003.0) as restored:
                self.assertTrue(restored.core.fault_halted)
                self.assertEqual(restored.core.sleeves["strategy"].equity, 10000.0)
                self.assertIn(decision["order_id"], restored.core.in_flight)

    def test_zero_net_mark_allows_valid_identified_leg_release(self):
        core = self.marked_core()
        _fixture_fill(core, None, "strategy", 100.0, 0.1, 1001.0,
                     released_unrealized_pnl=100.0, position_id="gain")
        self.assertEqual(core.sleeves["strategy"].equity, 10100.0)
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, -100.0)
        self.assertEqual(core.confirmed_total_equity, 10000.0)
        self.assertFalse(core.fault_halted)

    def test_partial_release_cannot_exceed_remaining_leg_mark(self):
        core = self.marked_core()
        _fixture_fill(core, None, "strategy", -60.0, -0.06, 1001.0,
                     counts_for_canary=False, released_unrealized_pnl=-60.0,
                     position_id="loss")
        self.assertEqual(core.sleeves["strategy"].equity, 9940.0)
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 60.0)
        with self.assertRaises(ValueError):
            _fixture_fill(core, None, "strategy", -50.0, -0.05, 1002.0,
                         counts_for_canary=False, released_unrealized_pnl=-50.0,
                         position_id="loss")
        self.assertEqual(core.sleeves["strategy"].equity, 9940.0)
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 60.0)
        self.assertTrue(core.fault_halted)

    def test_unidentified_or_wrong_sign_release_fails_closed(self):
        for position_id, release in ((None, -10.0), ("missing", -10.0),
                                     ("gain", -10.0)):
            with self.subTest(position_id=position_id):
                core = self.marked_core()
                with self.assertRaises(ValueError):
                    _fixture_fill(core, None, "strategy", -10.0, -0.01, 1001.0,
                                 released_unrealized_pnl=release,
                                 position_id=position_id)
                self.assertEqual(core.sleeves["strategy"].equity, 10000.0)
                self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 0.0)
                self.assertTrue(core.fault_halted)

    def test_mismatched_leg_marks_and_duplicate_ids_reject_snapshot(self):
        for marks in ((-100.0, 99.0), (-100.0, 100.0)):
            core = RiskCore()
            core.register_sleeve("strategy", 10000.0)
            duplicate = marks[1] == 100.0
            positions = [
                Position("strategy", "BTC", "venue", "USDC", "long", 1000.0,
                         position_id="one", unrealized_pnl=marks[0]),
                Position("strategy", "ETH", "venue", "USDC", "short", 1000.0,
                         position_id="one" if duplicate else "two",
                         unrealized_pnl=marks[1]),
            ]
            with self.assertRaises(ValueError):
                core.on_snapshot(1000.0, 10000.0, positions,
                                 sleeve_unrealized_pnl={"strategy": 0.0})
            self.assertTrue(core.fault_halted)
            self.assertEqual(core.sleeves["strategy"].equity, 10000.0)

    def test_one_identified_leg_consumes_mark_even_without_explicit_id(self):
        core = RiskCore()
        core.register_sleeve("strategy", 10000.0)
        position = Position("strategy", "BTC", "venue", "USDC", "long", 1000.0,
                            position_id="only", unrealized_pnl=100.0)
        core.on_snapshot(1000.0, 10100.0, [position],
                         sleeve_unrealized_pnl={"strategy": 100.0})
        _fixture_fill(core, None, "strategy", 60.0, 0.06, 1001.0,
                     counts_for_canary=False, released_unrealized_pnl=60.0)
        with self.assertRaises(ValueError):
            _fixture_fill(core, None, "strategy", 50.0, 0.05, 1002.0,
                         counts_for_canary=False, released_unrealized_pnl=50.0,
                         position_id="only")
        self.assertEqual(core.sleeves["strategy"].equity, 10060.0)
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 40.0)

    def test_position_mark_sum_overflow_fails_closed(self):
        core = RiskCore()
        core.register_sleeve("strategy", 10000.0)
        positions = [
            Position("strategy", "BTC", "venue", "USDC", "long", 1000.0,
                     position_id="one", unrealized_pnl=1e308),
            Position("strategy", "ETH", "venue", "USDC", "long", 1000.0,
                     position_id="two", unrealized_pnl=1e308),
        ]
        with self.assertRaises(ValueError):
            core.on_snapshot(1000.0, 10000.0, positions,
                             sleeve_unrealized_pnl={"strategy": 1e308})
        self.assertTrue(core.fault_halted)

    def test_completed_unidentified_close_releases_full_single_mark(self):
        core = RiskCore()
        core.register_sleeve("strategy", 10000.0)
        position = Position("strategy", "BTC", "venue", "USDC", "long", 1000.0)
        core.on_snapshot(1000.0, 10100.0, [position],
                         sleeve_unrealized_pnl={"strategy": 100.0})
        with self.assertRaises(ValueError):
            _fixture_fill(core, None, "strategy", 0.0, 0.0, 1001.0,
                         released_unrealized_pnl=0.0)
        self.assertEqual(core.sleeves["strategy"].equity, 10000.0)
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 100.0)
        self.assertTrue(core.fault_halted)

    def test_completed_close_rejects_tiny_unreleased_mark(self):
        for mark in (1e-9, -1e-9, 1e-12):
            for identified in (False, True):
                with self.subTest(mark=mark, identified=identified):
                    core = RiskCore()
                    core.register_sleeve("strategy", 10000.0)
                    position = Position(
                        "strategy", "BTC", "venue", "USDC", "long", 1000.0,
                        position_id="only" if identified else None,
                        unrealized_pnl=mark if identified else None,
                    )
                    core.on_snapshot(1000.0, 10000.0 + mark, [position],
                                     sleeve_unrealized_pnl={"strategy": mark})
                    with self.assertRaises(ValueError):
                        _fixture_fill(core, None, "strategy", 0.0, 0.0, 1001.0,
                                     released_unrealized_pnl=0.0)
                    self.assertTrue(core.fault_halted)
                    self.assertEqual(core.sleeves["strategy"].unrealized_pnl, mark)
                    self.assertEqual(len(RiskCore.load_state(core.dump_state()).positions), 1)

    def test_completed_last_leg_reconciles_snapshot_mark_roundoff(self):
        core = RiskCore()
        core.register_sleeve("strategy", 10000.0)
        position = Position("strategy", "BTC", "venue", "USDC", "long", 1000.0,
                            position_id="only", unrealized_pnl=2e-9)
        core.on_snapshot(1000.0, 10000.0, [position],
                         sleeve_unrealized_pnl={"strategy": 1e-9})
        _fixture_fill(core, None, "strategy", 0.0, 0.0, 1001.0,
                     released_unrealized_pnl=2e-9)
        self.assertFalse(core.fault_halted)
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 0.0)
        self.assertEqual(len(RiskCore.load_state(core.dump_state()).positions), 0)

    def test_partial_close_preserves_small_remaining_mark(self):
        core = RiskCore()
        core.register_sleeve("strategy", 10000.0)
        position = Position("strategy", "BTC", "venue", "USDC", "long", 1000.0,
                            position_id="only", unrealized_pnl=1e-10)
        core.on_snapshot(1000.0, 10000.0, [position],
                         sleeve_unrealized_pnl={"strategy": 1e-10})
        _fixture_fill(core, None, "strategy", 0.0, 0.0, 1001.0,
                     counts_for_canary=False, released_unrealized_pnl=0.0)
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 1e-10)
        self.assertEqual(RiskCore.load_state(core.dump_state()).sleeves["strategy"].unrealized_pnl, 1e-10)

    def test_partial_close_cannot_cross_tiny_position_mark(self):
        for mark in (1e-10, -1e-10):
            for identified in (False, True):
                with self.subTest(mark=mark, identified=identified):
                    core = RiskCore()
                    core.register_sleeve("strategy", 10000.0)
                    position = Position(
                        "strategy", "BTC", "venue", "USDC", "long", 1000.0,
                        position_id="only" if identified else None,
                        unrealized_pnl=mark if identified else None,
                    )
                    core.on_snapshot(1000.0, 10000.0, [position],
                                     sleeve_unrealized_pnl={"strategy": mark})
                    with self.assertRaises(ValueError):
                        _fixture_fill(core, None, "strategy", 0.0, 0.0, 1001.0,
                                     counts_for_canary=False,
                                     released_unrealized_pnl=mark * 2.0)
                    self.assertTrue(core.fault_halted)
                    self.assertEqual(core.sleeves["strategy"].unrealized_pnl, mark)

    def test_completed_unidentified_close_removes_known_position(self):
        core = RiskCore()
        core.register_sleeve("strategy", 10000.0)
        position = Position("strategy", "BTC", "venue", "USDC", "long", 1000.0)
        core.on_snapshot(1000.0, 10100.0, [position],
                         sleeve_unrealized_pnl={"strategy": 100.0})
        _fixture_fill(core, None, "strategy", 100.0, 0.1, 1001.0,
                     released_unrealized_pnl=100.0)
        self.assertEqual(core.positions, [])
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 0.0)

    def test_identified_positions_and_marks_survive_checkpoint(self):
        core = self.marked_core()
        _fixture_fill(core, None, "strategy", -100.0, -0.1, 1001.0,
                     released_unrealized_pnl=-100.0, position_id="loss")
        restored = RiskCore.load_state(core.dump_state())
        self.assertIsNone(restored.last_snapshot_ts)
        self.assertEqual(len(restored.positions), 1)
        self.assertEqual(restored.positions[0].position_id, "gain")
        self.assertEqual(restored.positions[0].unrealized_pnl, 100.0)
        restored.on_snapshot(1002.0, 10000.0, restored.positions,
                             sleeve_unrealized_pnl={"strategy": 100.0})
        _fixture_fill(restored, None, "strategy", 100.0, 0.1, 1002.0,
                         released_unrealized_pnl=100.0, position_id="gain")
        self.assertEqual(restored.sleeves["strategy"].equity, 10000.0)
        self.assertEqual(restored.positions, [])

    def test_current_checkpoint_rejects_missing_or_inconsistent_positions(self):
        state = json.loads(self.marked_core().dump_state())
        missing = dict(state)
        missing.pop("positions", None)
        with self.assertRaises(ValueError):
            RiskCore.load_state(json.dumps(missing))
        state["positions"][0]["unrealized_pnl"] = -99.0
        with self.assertRaises(ValueError):
            RiskCore.load_state(json.dumps(state))

    def test_checkpoint_rejects_duplicate_ids_and_unknown_sleeves(self):
        for failure in ("duplicate", "unknown_sleeve"):
            with self.subTest(failure=failure):
                state = json.loads(self.marked_core().dump_state())
                if failure == "duplicate":
                    state["positions"][1]["position_id"] = "loss"
                else:
                    state["positions"][1]["strategy_id"] = "missing"
                with self.assertRaises(ValueError):
                    RiskCore.load_state(json.dumps(state))

    def test_legacy_version_four_requires_a_fresh_position_snapshot(self):
        state = json.loads(self.marked_core().dump_state())
        state["schema_version"] = 4
        state.pop("positions")
        restored = RiskCore.load_state(json.dumps(state))
        self.assertEqual(restored.positions, [])
        self.assertIsNone(restored.last_snapshot_ts)
        decision = restored.evaluate(
            TradeIntent("strategy", "BTC", "venue", "USDC", "long", 100.0), 1001.0
        )
        self.assertEqual(decision.reason, "STALE_TELEMETRY_LEASE_EXPIRED")

    def test_mixed_identified_and_new_entry_state_can_restart(self):
        core = self.marked_core()
        decision = core.evaluate(
            TradeIntent("strategy", "SOL", "venue", "USDC", "long", 100.0), 1001.0
        )
        self.assertIsNotNone(decision.order_id)
        _fixture_fill(core, decision.order_id, "strategy", 0.0, 0.0, 1001.0,
                     is_close=False, counts_for_canary=False, filled_notional=100.0)
        restored = RiskCore.load_state(core.dump_state())
        self.assertEqual(len(restored.positions), 3)
        self.assertEqual(sum(position.position_id is None for position in restored.positions), 1)
        with self.assertRaisesRegex(ValueError, "all positions in a marked sleeve"):
            restored.on_snapshot(1002.0, 10000.0, restored.positions,
                                 sleeve_unrealized_pnl={"strategy": 0.0})
        with self.assertRaises(ValueError):
            _fixture_fill(restored, None, "strategy", -100.0, -0.1, 1002.0,
                             released_unrealized_pnl=-100.0, position_id="loss")

    def test_sidecar_restores_identified_positions(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state, audit = root / "state.json", root / "audit.jsonl"
            with SidecarEngine(state, audit, clock=lambda: 1002.0) as engine:
                self.assertEqual(engine.handle("/register_sleeve", {
                    "strategy_id": "strategy", "equity": 10000.0,
                }, now=999.0)[0], 200)
                self.assertEqual(engine.handle("/register_close_producer", {
                    "producer": "fixture", "reason": "test fixture",
                }, now=999.0)[0], 200)
                positions = [
                    {"strategy_id": "strategy", "asset": asset, "venue": "venue",
                     "collateral": "USDC", "side": side, "notional": 1000.0,
                     "position_id": identity, "unrealized_pnl": mark}
                    for asset, side, identity, mark in (
                        ("BTC", "long", "loss", -100.0),
                        ("ETH", "short", "gain", 100.0),
                    )
                ]
                self.assertEqual(engine.handle("/snapshot", {
                    "total_equity": 10000.0, "positions": positions,
                    "sleeve_unrealized_pnl": {"strategy": 0.0},
                }, now=1000.0)[0], 200)
                self.assertEqual(engine.handle("/fill", {
                    "strategy_id": "strategy", "position_id": "loss",
                    "realized_pnl": -100.0, "raw_return": -0.1,
                    "released_unrealized_pnl": -100.0,
                    "close_producer": "fixture", "close_sequence": 1, "execution_id": "fill-1",
                }, now=1001.0)[0], 200)
            with SidecarEngine(state, audit, clock=lambda: 1002.0) as restarted:
                self.assertIsNone(restarted.core.last_snapshot_ts)
                self.assertEqual(restarted.core.positions[0].position_id, "gain")
                self.assertEqual(restarted.handle("/snapshot", {
                    "total_equity": 10000.0,
                    "positions": [positions[1]],
                    "sleeve_unrealized_pnl": {"strategy": 100.0},
                }, now=1002.0)[0], 200)
                self.assertEqual(restarted.handle("/fill", {
                    "strategy_id": "strategy", "position_id": "gain",
                    "realized_pnl": 100.0, "raw_return": 0.1,
                    "released_unrealized_pnl": 100.0,
                    "close_producer": "fixture", "close_sequence": 2, "execution_id": "fill-2",
                }, now=1002.0)[0], 200)
                self.assertEqual(restarted.core.sleeves["strategy"].equity, 10000.0)
                self.assertEqual(restarted.core.positions, [])

    def test_snapshot_rejects_overflowing_marked_equity_before_mutation(self):
        core = RiskCore()
        core.register_sleeve("strategy", 1e308)
        position = Position("strategy", "BTC", "venue", "USDC", "long", 1000.0,
                            position_id="one", unrealized_pnl=1e308)
        with self.assertRaises(ValueError):
            core.on_snapshot(1000.0, 1e308, [position],
                             sleeve_unrealized_pnl={"strategy": 1e308})
        self.assertIsNone(core.last_snapshot_ts)
        self.assertEqual(core.positions, [])
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 0.0)
        self.assertTrue(core.fault_halted)

    def test_sidecar_routes_identified_leg_release(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with SidecarEngine(root / "state.json", root / "audit.jsonl") as engine:
                code, payload = engine.handle("/register_sleeve", {
                    "strategy_id": "strategy", "equity": 10000.0,
                }, now=999.0)
                self.assertEqual(code, 200, payload)
                self.assertEqual(engine.handle("/register_close_producer", {
                    "producer": "fixture", "reason": "test fixture",
                }, now=999.0)[0], 200)
                positions = [
                    {"strategy_id": "strategy", "asset": asset, "venue": "venue",
                     "collateral": "USDC", "side": side, "notional": 1000.0,
                     "position_id": identity, "unrealized_pnl": mark}
                    for asset, side, identity, mark in (
                        ("BTC", "long", "loss", -100.0),
                        ("ETH", "short", "gain", 100.0),
                    )
                ]
                code, payload = engine.handle("/snapshot", {
                    "total_equity": 10000.0, "positions": positions,
                    "sleeve_unrealized_pnl": {"strategy": 0.0},
                }, now=1000.0)
                self.assertEqual(code, 200, payload)
                code, payload = engine.handle("/fill", {
                    "strategy_id": "strategy", "position_id": "gain",
                    "realized_pnl": 100.0, "raw_return": 0.1,
                    "released_unrealized_pnl": 100.0,
                    "close_producer": "fixture", "close_sequence": 1, "execution_id": "fill-1",
                }, now=1001.0)
                self.assertEqual(code, 200, payload)
                self.assertEqual(engine.core.sleeves["strategy"].equity, 10100.0)
                self.assertEqual(engine.core.sleeves["strategy"].unrealized_pnl, -100.0)
                self.assertFalse(engine.core.fault_halted)


if __name__ == "__main__":
    unittest.main()
