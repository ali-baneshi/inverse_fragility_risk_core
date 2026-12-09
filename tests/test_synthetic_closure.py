"""Fixture-only checks for the preregistered synthetic study."""

import ast
import contextlib
import inspect
import io
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from examples import pipeline_demo
from inverse_fragility import xray
from inverse_fragility.risk_core import RiskConfig
from research import synthetic_closure as study


def _demo_assignments(name):
    tree = ast.parse(inspect.getsource(pipeline_demo.main))
    assignments = [node for node in ast.walk(tree) if isinstance(node, ast.Assign)
                   and any(isinstance(target, ast.Name) and target.id == name for target in node.targets)]
    return sorted(assignments, key=lambda node: node.lineno)


def _evaluate(expression, environment):
    return eval(compile(ast.Expression(expression), "pipeline_demo fixture", "eval"), environment)


class SyntheticClosureTests(unittest.TestCase):
    def test_calibration_preserves_sequential_demo_generators(self):
        rng = random.Random(13)
        environment = {"rng": rng, "range": lambda unused: range(6)}
        expected = {}
        for kind, name in (("trend", "is_trend"), ("bomb", "is_bomb"), ("overfit", "is_overfit")):
            expected[kind] = _evaluate(_demo_assignments(name)[0].value, environment)
        self.assertEqual(study._calibration_returns(seed=13, steps=6), expected)

    def test_out_of_sample_matches_demo_with_fixture_seed(self):
        for kind, assignment in zip(("trend", "bomb", "overfit"), _demo_assignments("oos")):
            with self.subTest(kind=kind):
                environment = {"rgen": random.Random(31), "range": lambda unused: range(117)}
                expected = _evaluate(assignment.value, environment)
                self.assertEqual(study._out_of_sample(kind, 31, 117), expected)
                self.assertEqual(study._out_of_sample(kind, 31, 117), expected)
        with self.assertRaises(ValueError):
            study._out_of_sample("unknown", 31, 6)

    def test_blocked_plan_is_cash_and_trend_shock_is_forwarded(self):
        plan = pipeline_demo.DeploymentPlan(False, True, RiskConfig(), "fixture blocked")
        with patch.object(study, "replay_oos", wraps=pipeline_demo.replay_oos) as replay:
            outcome = study._simulate_path("trend", 31, plan, 6)
        self.assertEqual(replay.call_args.kwargs["slippage_shock_step"], 100)
        self.assertEqual(outcome["gated"], outcome["cash"])
        self.assertEqual(outcome["cash"], {"terminal_equity": 10000.0, "max_drawdown_pct": 0.0})
        self.assertEqual(outcome, study._simulate_path("trend", 31, plan, 6))

    def test_paired_means_and_bootstrap_interpolation(self):
        paths = [
            {"raw_1x": {"terminal_equity": 80.0, "max_drawdown_pct": 40.0},
             "gated": {"terminal_equity": 100.0, "max_drawdown_pct": 0.0},
             "cash": {"terminal_equity": 100.0, "max_drawdown_pct": 0.0}},
            {"raw_1x": {"terminal_equity": 120.0, "max_drawdown_pct": 20.0},
             "gated": {"terminal_equity": 110.0, "max_drawdown_pct": 10.0},
             "cash": {"terminal_equity": 100.0, "max_drawdown_pct": 0.0}},
        ]
        means, differences = study._summarize(paths, [[0, 0], [0, 1], [1, 1]])
        self.assertEqual(means["raw_1x"], {"mean_terminal_equity": 100.0, "mean_max_drawdown_pct": 30.0})
        self.assertEqual(means["gated"], {"mean_terminal_equity": 105.0, "mean_max_drawdown_pct": 5.0})
        equity = differences["gated_minus_raw_1x"]["terminal_equity"]
        drawdown = differences["gated_minus_raw_1x"]["max_drawdown_percentage_points"]
        self.assertEqual(equity["mean"], 5.0)
        self.assertEqual(equity["bootstrap_95pct_ci"], [-9.25, 19.25])
        self.assertEqual(drawdown["mean"], -25.0)
        self.assertEqual(drawdown["bootstrap_95pct_ci"], [-39.25, -10.75])
        self.assertEqual(differences["gated_minus_cash"]["terminal_equity"]["mean"], 5.0)
        self.assertEqual(study._bootstrap_indices(2, 3, 13), [[1, 1], [0, 0], [0, 0]])

    def test_complete_fixture_study_is_deterministic(self):
        with patch.object(study, "EVALUATION_SEEDS", (31, 32)), \
                patch.object(study, "PATH_STEPS", 6), \
                patch.object(study, "BOOTSTRAP_RESAMPLES", 3), \
                patch.object(xray, "_bootstrap_ruin_prob", return_value=0.0):
            first = study.run_study()
            second = study.run_study()
        self.assertEqual(first, second)
        self.assertEqual(first["schema_version"], 1)
        for scenario in first["scenarios"].values():
            self.assertEqual([path["seed"] for path in scenario["paths"]], [31, 32])
            if not scenario["plan"]["deploy"]:
                self.assertTrue(all(path["gated"] == path["cash"] for path in scenario["paths"]))

    def test_output_requires_a_new_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "output.json"
            path.write_text("preserve existing", encoding="utf-8")
            with patch.object(study, "run_study") as run, contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    study.main(["--output", str(path)])
            run.assert_not_called()
            self.assertEqual(path.read_text(encoding="utf-8"), "preserve existing")
            fresh = Path(directory) / "fresh.json"
            with patch.object(study, "run_study", return_value={"schema_version": 1}):
                study.main(["--output", str(fresh)])
            self.assertEqual(json.loads(fresh.read_text(encoding="utf-8")), {"schema_version": 1})


if __name__ == "__main__":
    unittest.main()
