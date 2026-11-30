"""Synthetic replay must use valid long-only returns and real fill sequencing."""

import unittest

from pipeline_demo import DeploymentPlan, replay_oos
from risk_core import RiskConfig


class PipelineReplayTests(unittest.TestCase):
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
