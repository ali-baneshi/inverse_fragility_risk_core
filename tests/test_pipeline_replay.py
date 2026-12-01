"""Synthetic replay must use valid long-only returns and real fill sequencing."""

import unittest
from types import SimpleNamespace

from examples.pipeline_demo import DeploymentPlan, derive_deployment_plan, replay_oos
from inverse_fragility.risk_core import RiskConfig, RiskCore, TradeIntent


class PipelineReplayTests(unittest.TestCase):
    def test_calibration_does_not_round_down_either_risk_parameter(self):
        for volatility in (0.05004, 0.06):
            with self.subTest(volatility=volatility):
                report = SimpleNamespace(
                    verdict="ROBUST", safe_left_f=0.2, std_ret=volatility,
                    lab_noise_warning=False, tail_bomb_warning=False, flags=[],
                    bootstrap_ruin_prob_at_1x=0.0,
                )
                plan = derive_deployment_plan(report, ruin_dd=0.25, max_s_struct=1.0, holding_period_days=1.0)
                self.assertEqual(plan.config.vol_floor, report.std_ret)
                self.assertEqual(plan.config.min_s_price, 0.25 / (0.2 * volatility))
                core = RiskCore(plan.config)
                core.register_sleeve("A", 10000.0)
                core.on_snapshot(1000.0, 10000.0, [])
                decision = core.evaluate(
                    TradeIntent("A", "BTC", "venue", "USDC", "long", 10000.0), 1000.0,
                )
                self.assertEqual(decision.action, "RESIZE")
                self.assertEqual(decision.approved_notional, 2000.0)

    def test_entry_then_close_books_slippage_once(self):
        plan = DeploymentPlan(True, False, RiskConfig(), "test")
        raw_equity, raw_drawdown, protected_equity, protected_drawdown = replay_oos(
            [0.10], plan, slippage_shock_step=0
        )
        self.assertAlmostEqual(raw_equity, 10700.0)
        self.assertEqual(raw_drawdown, 0.0)
        self.assertAlmostEqual(protected_equity, 10210.0)
        self.assertEqual(protected_drawdown, 0.0)

    def test_rejects_nonfinite_and_impossible_long_returns(self):
        plan = DeploymentPlan(True, False, RiskConfig(), "test")
        for value in (float("nan"), float("inf"), -1.01, True, "0.1", 10**1000):
            with self.subTest(value=value), self.assertRaises(ValueError):
                replay_oos([value], plan)


if __name__ == "__main__":
    unittest.main()
