"""New risk must not leave any modeled fault domain above its limit."""

import unittest

from inverse_fragility.risk_core import Position, RiskConfig, RiskCore, TradeIntent


class StructuralBoundaryTests(unittest.TestCase):
    def test_breached_unrelated_domain_blocks_entry_but_not_reduce_only(self):
        core = RiskCore(RiskConfig())
        core.register_sleeve("A", 10000.0)
        core.on_snapshot(
            timestamp=1.0, confirmed_total_equity=10000.0,
            positions=[Position("A", "BTC", "one", "USDC", "long", 4000.0)],
            asset_daily_returns={"BTC": 0.03, "ETH": 0.03},
            sleeve_unrealized_pnl={"A": 0.0},
        )
        intent = TradeIntent("A", "ETH", "two", "USDT", "long", 1000.0)
        decision = core.evaluate(intent, now=2.0)
        self.assertEqual(decision.reason, "STRUCTURAL_LIMIT_EXCEEDED")
        self.assertEqual(decision.action, "REJECT")
        self.assertIsNone(decision.order_id)
        self.assertEqual(core.in_flight, {})
        close = TradeIntent("A", "BTC", "one", "USDC", "short", 1000.0, reduce_only=True)
        self.assertEqual(core.evaluate(close, now=2.0).action, "ALLOW")

    def test_reduce_only_rejects_ghost_and_incompatible_positions(self):
        core = RiskCore(RiskConfig())
        core.register_sleeve("A", 10000.0)
        core.on_snapshot(
            timestamp=1.0, confirmed_total_equity=10000.0,
            positions=[Position("A", "BTC", "one", "USDC", "long", 4000.0)],
            sleeve_unrealized_pnl={"A": 0.0},
        )
        ghost = TradeIntent("A", "ETH", "one", "USDC", "short", 100.0, reduce_only=True)
        self.assertEqual(core.evaluate(ghost, now=2.0).reason,
                         "REDUCE_ONLY_NO_MATCHING_POSITION")
        wrong_venue = TradeIntent("A", "BTC", "two", "USDC", "short", 100.0, reduce_only=True)
        self.assertEqual(core.evaluate(wrong_venue, now=2.0).reason,
                         "REDUCE_ONLY_NO_MATCHING_POSITION")
        wrong_side = TradeIntent("A", "BTC", "one", "USDC", "long", 100.0, reduce_only=True)
        self.assertEqual(core.evaluate(wrong_side, now=2.0).reason,
                         "REDUCE_ONLY_NO_MATCHING_POSITION")
        marked_larger = TradeIntent("A", "BTC", "one", "USDC", "short", 4000.01, reduce_only=True)
        self.assertEqual(core.evaluate(marked_larger, now=2.0).reason,
                         "REDUCE_ONLY_MATCHED_POSITION")

    def test_matching_reduce_only_bypasses_clock_and_fault_gates(self):
        core = RiskCore(RiskConfig())
        core.register_sleeve("A", 10000.0)
        position = Position("A", "BTC", "one", "USDC", "long", 4000.0)
        core.on_snapshot(
            timestamp=10.0, confirmed_total_equity=10000.0,
            positions=[position], sleeve_unrealized_pnl={"A": 0.0},
        )
        core.mark_fault("test")
        close = TradeIntent("A", "BTC", "one", "USDC", "short", 100.0, reduce_only=True)
        decision = core.evaluate(close, now=1.0)
        self.assertEqual(decision.action, "ALLOW")
        self.assertEqual(decision.reason, "REDUCE_ONLY_MATCHED_POSITION")

    def test_post_approval_ratio_is_checked_without_display_rounding(self):
        core = RiskCore(RiskConfig(min_s_price=1.0, max_s_struct=1.0, initial_floor_ratio=0.01))
        core.register_sleeve("A", 12345.67)
        core.on_snapshot(
            timestamp=1.0, confirmed_total_equity=12345.67,
            positions=[Position("A", "BTC", "one", "USDC", "long", 1697.38)],
            sleeve_unrealized_pnl={"A": 0.0},
        )
        decision = core.evaluate(TradeIntent("A", "BTC", "one", "USDC", "long", 10648.29), now=2.0)
        self.assertEqual(decision.reason, "STRUCTURAL_LIMIT_EXCEEDED")
        self.assertGreater(decision.s_struct, core.cfg.max_s_struct)
        self.assertEqual(core.in_flight, {})
        smaller = core.evaluate(TradeIntent("A", "BTC", "one", "USDC", "long", 10648.28), now=2.0)
        self.assertEqual(smaller.action, "ALLOW")
        self.assertLessEqual(core._max_struct_ratio(core.positions + list(core.in_flight.values()),
                                                   core.total_equity), core.cfg.max_s_struct)


if __name__ == "__main__":
    unittest.main()
