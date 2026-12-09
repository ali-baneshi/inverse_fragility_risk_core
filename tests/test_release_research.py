import math
import unittest
import json
import tempfile
import argparse
import contextlib
import io
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from examples import pipeline_demo
from inverse_fragility import xray
from inverse_fragility import cli
from research import fetch_public_data
from research import strategy_research as research


class ReleaseResearchTests(unittest.TestCase):
    def test_standardized_moments_satisfy_pearson_inequality(self):
        samples = [-0.08, -0.01, 0.02, 0.03, 0.07, 0.15]
        original = xray._deflated_sharpe_prob
        with patch.object(xray, "_bootstrap_ruin_prob", return_value=0.0), \
                patch.object(xray, "_deflated_sharpe_prob", wraps=original) as calculation:
            xray.run_xray("moments", samples)
        _, _, skew, kurtosis, _, _ = calculation.call_args.args
        mean = sum(samples) / len(samples)
        std = math.sqrt(sum((value - mean) ** 2 for value in samples) / len(samples))
        expected_skew = sum(((value - mean) / std) ** 3 for value in samples) / len(samples)
        expected_kurtosis = sum(((value - mean) / std) ** 4 for value in samples) / len(samples)
        self.assertAlmostEqual(skew, expected_skew)
        self.assertAlmostEqual(kurtosis, expected_kurtosis)
        self.assertGreaterEqual(kurtosis + 1e-12, 1.0 + skew * skew)

    def test_overfit_diagnostics_only_report_failed_comparisons(self):
        with patch.object(xray, "_bootstrap_ruin_prob", return_value=0.0):
            with patch.object(xray, "_deflated_sharpe_prob", return_value=0.9):
                dsr_only = xray.run_xray("dsr", [0.02] * 9 + [0.01])
            with patch.object(xray, "_deflated_sharpe_prob", return_value=0.99):
                t_only = xray.run_xray("t", [0.001, -0.001] * 5)
        dsr_flag = next(flag for flag in dsr_only.flags if flag.startswith("LAB_OVERFIT_RISK"))
        t_flag = next(flag for flag in t_only.flags if flag.startswith("LAB_OVERFIT_RISK"))
        self.assertIn("DSR=", dsr_flag)
        self.assertNotIn("noise_bar=", dsr_flag)
        self.assertIn("noise_bar=", t_flag)
        self.assertNotIn("DSR=", t_flag)

    def test_default_bootstrap_horizon_does_not_track_sample_length(self):
        short_history = xray._bootstrap_ruin_prob([-0.01] * 5, 1.0, 0.25, n_sims=5)
        long_history = xray._bootstrap_ruin_prob([-0.01] * 100, 1.0, 0.25, n_sims=5)
        self.assertEqual(short_history, 1.0)
        self.assertEqual(long_history, short_history)

    def test_expected_maximum_for_two_normals(self):
        self.assertAlmostEqual(xray._expected_max_normal(2), 1 / math.sqrt(math.pi), places=3)

    def test_constant_positive_returns_have_nonzero_deflated_probability(self):
        with patch.object(xray, "_bootstrap_ruin_prob", return_value=0.0):
            report = xray.run_xray("constant", [0.01] * 10)
        self.assertGreater(report.deflated_sharpe_prob, 0.5)

    def test_overflowing_returns_fail_with_validation_error(self):
        for returns in ([10**1000] * 5, [1e308, -1e308, 0.0, 0.0, 0.0]):
            with self.subTest(returns=returns), self.assertRaises(ValueError):
                xray.run_xray("overflow", returns)

    def test_deployment_requires_holding_period(self):
        with patch.object(xray, "_bootstrap_ruin_prob", return_value=0.0):
            report = xray.run_xray("constant", [0.01] * 10)
        with self.assertRaises(ValueError):
            pipeline_demo.derive_deployment_plan(report)

    def test_cli_missing_holding_period_is_diagnostic_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            args = argparse.Namespace(csv="returns.csv", column="return", ruin_dd=0.25,
                                      trials=1, out=str(path), holding_period_days=None)
            with patch.object(cli, "_load_returns_from_csv", return_value=[0.01] * 10), \
                    patch.object(xray, "_bootstrap_ruin_prob", return_value=0.0), \
                    contextlib.redirect_stdout(io.StringIO()):
                cli.cmd_xray(args)
            result = json.loads(path.read_text())
        self.assertFalse(result["deploy"])
        self.assertIsNone(result["holding_period_days"])

    def test_xray_labels_qualify_estimates_and_preserve_legacy_json(self):
        returns = [-0.01, 0.02, 0.03, -0.005, 0.01, 0.025]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            args = argparse.Namespace(csv="returns.csv", column="return", ruin_dd=0.25,
                                      trials=1, out=str(path), holding_period_days=None)
            cli_output = io.StringIO()
            demo_output = io.StringIO()
            with patch.object(cli, "_load_returns_from_csv", return_value=returns), \
                    patch.object(xray, "_bootstrap_ruin_prob", return_value=0.0):
                expected = xray.run_xray("returns", returns)
                with contextlib.redirect_stdout(cli_output):
                    cli.cmd_xray(args)
                with contextlib.redirect_stdout(demo_output):
                    xray._demo()
            payload = json.loads(path.read_text())
        self.assertEqual(payload["report"], asdict(expected))
        self.assertAlmostEqual(payload["report"]["trades_for_95pct_proof"],
                               (1.645 * expected.std_ret / expected.mean_ret) ** 2)
        for output in (cli_output.getvalue(), demo_output.getvalue()):
            self.assertIn("95% normal-approx. threshold", output)
            self.assertIn("modeled", output.lower())
            self.assertIn("Bootstrap DD-hit estimate", output)
            self.assertNotIn("95% Proof", output)
            self.assertNotIn("Ruin Odds", output)

    def test_empty_snapshot_manifest_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "manifest.json").write_text(json.dumps({"datasets": {}}))
            with patch.object(fetch_public_data, "DATA_DIR", path), self.assertRaises(ValueError):
                fetch_public_data.verify_snapshot()

    def test_daily_funding_requires_distinct_utc_hour_buckets(self):
        day = 1704067200000
        hour = 3600000
        complete = [{"time": day + index * hour + 17000, "fundingRate": "0.001"}
                    for index in range(24)]
        duplicate_hour = [{"time": day + index * 60000, "fundingRate": "0.001"}
                          for index in range(24)]
        partial = complete[:23]
        self.assertEqual(fetch_public_data.validate_funding("BTC", complete)["complete_24h_days"], 1)
        self.assertEqual(fetch_public_data.validate_funding("BTC", partial)["partial_days"], 1)
        with self.assertRaisesRegex(ValueError, "hour"):
            fetch_public_data.validate_funding("BTC", duplicate_hour)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            candles = [{"t": day + index * fetch_public_data.DAY_MS,
                        "o": "100", "h": "101", "l": "99", "c": "100", "v": "1"}
                       for index in range(3)]
            records = complete + [
                {"time": day + fetch_public_data.DAY_MS + index * hour + 17000,
                 "fundingRate": "0.002"} for index in range(23)
            ] + [{"time": day + 2 * fetch_public_data.DAY_MS, "fundingRate": "0.005"}]
            (root / "candles_BTC_1d.json").write_text(json.dumps(candles))
            (root / "funding_BTC.json").write_text(json.dumps(records))
            with patch.object(research, "DATA_DIR", root):
                loaded = research.load_asset("BTC")
            self.assertAlmostEqual(loaded[0].funding, 0.024)
            self.assertIsNone(loaded[1].funding)
            self.assertIsNone(loaded[2].funding)

    def test_invalid_fetched_dataset_does_not_replace_its_previous_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            candles_path = root / "candles_BTC_1d.json"
            funding_path = root / "funding_BTC.json"
            candles_path.write_bytes(b"previous candles")
            funding_path.write_bytes(b"previous funding")
            valid_candles = [
                {"t": (index + 1) * fetch_public_data.DAY_MS,
                 "T": (index + 2) * fetch_public_data.DAY_MS - 1,
                 "o": "100", "h": "101", "l": "99", "c": "100", "v": "1"}
                for index in range(100)
            ]
            with patch.object(fetch_public_data, "DATA_DIR", root), \
                    patch.object(fetch_public_data, "COINS", ("BTC",)), \
                    patch.object(fetch_public_data, "fetch_daily_candles", return_value=[]):
                with self.assertRaises(ValueError):
                    fetch_public_data.fetch_snapshot()
                self.assertEqual(candles_path.read_bytes(), b"previous candles")
            with patch.object(fetch_public_data, "DATA_DIR", root), \
                    patch.object(fetch_public_data, "COINS", ("BTC",)), \
                    patch.object(fetch_public_data, "fetch_daily_candles", return_value=valid_candles), \
                    patch.object(fetch_public_data, "fetch_funding", return_value=[{"time": 1, "fundingRate": "nan"}]):
                with self.assertRaises(ValueError):
                    fetch_public_data.fetch_snapshot()
                self.assertEqual(funding_path.read_bytes(), b"previous funding")

    def test_vaulted_wealth_counts_in_equity(self):
        book = research._Book("test", 80.0, vaulted=20.0, equity_curve=[100.0])
        self.assertEqual(research._book_metrics(book, 100.0)["final_equity"], 100.0)

    def test_drawdown_includes_first_bar_and_vaulted_capital(self):
        book = research._Book("test", 60.0, vaulted=20.0, equity_curve=[90.0, 80.0, 85.0])
        metrics = research._book_metrics(book, 100.0)
        self.assertEqual(metrics["final_equity"], 85.0)
        self.assertAlmostEqual(metrics["total_return"], -0.15)
        self.assertAlmostEqual(metrics["max_drawdown"], 0.20)

    def test_daily_volatility_and_blocking_flags(self):
        report = SimpleNamespace(verdict="ROBUST", safe_left_f=0.2, std_ret=0.12,
                                 lab_noise_warning=False, tail_bomb_warning=False, flags=[],
                                 bootstrap_ruin_prob_at_1x=0.0)
        plan = pipeline_demo.derive_deployment_plan(report, holding_period_days=4.0)
        self.assertAlmostEqual(plan.config.vol_floor, 0.06)
        report.flags = ["LAB_OVERFIT_RISK (DSR=0.9 < 0.95)"]
        self.assertFalse(pipeline_demo.derive_deployment_plan(report, holding_period_days=4.0).deploy)
        report.flags = ["LUCKY_OUTLIER_DEPENDENT"]
        self.assertFalse(pipeline_demo.derive_deployment_plan(report, holding_period_days=4.0).deploy)
        report.flags = []
        report.bootstrap_ruin_prob_at_1x = 0.5
        self.assertFalse(pipeline_demo.derive_deployment_plan(report, holding_period_days=4.0).deploy)

    def test_terminal_close_uses_close_price_and_full_trade_pnl(self):
        bars = [research.DailyBar(f"d{index}", 100.0, 120.0, 100.0,
                                  120.0 if index == 2 else 100.0, 1.0, 0.001)
                for index in range(3)]
        cost = 0.0007
        expected = research._trend_net_return(100.0, 120.0, cost)
        trade = research.Trade(0, 2, "d0", "d2", expected, True)
        with tempfile.TemporaryDirectory() as directory:
            result = research._run_single(Path(directory), "terminal", bars, [trade],
                                          "trend", cost, [0.0] * 5, [0.0] * 3)
        self.assertEqual(result["protected"]["trades"], 1)
        self.assertAlmostEqual(result["protected"]["trade_returns"][0], expected)

    def test_terminal_carry_includes_last_day_funding(self):
        bars = [research.DailyBar(f"d{index}", 100.0, 100.0, 100.0, 100.0, 1.0, 0.01)
                for index in range(3)]
        cost = 0.0007
        expected = 0.03 - 4 * cost - research.CARRY_BASIS_SHOCK_BPS / 10000
        trade = research.Trade(0, 2, "d0", "d2", expected, True)
        with tempfile.TemporaryDirectory() as directory:
            result = research._run_single(Path(directory), "terminal_carry", bars, [trade],
                                          "carry", cost, [0.0] * 5, [0.0] * 3)
        self.assertEqual(result["protected"]["trades"], 1)
        self.assertAlmostEqual(result["protected"]["trade_returns"][0], expected)

    def test_carry_generation_rejects_incomplete_funding_while_exposed(self):
        bars = [research.DailyBar(f"d{index}", 100, 101, 99, 100, 1, 0.01)
                for index in range(12)]
        for index in (9, 11):
            with self.subTest(missing_index=index):
                altered = list(bars)
                altered[index] = research.DailyBar(f"d{index}", 100, 101, 99, 100, 1, None)
                with self.assertRaisesRegex(ValueError, "incomplete funding.*d"):
                    research.carry_trades(altered, 0.0, 0.0, 0.0, 0.0)

    def test_carry_replay_rejects_incomplete_funding_while_exposed(self):
        bars = [research.DailyBar("d0", 100, 101, 99, 100, 1, 0.01),
                research.DailyBar("d1", 100, 101, 99, 100, 1, None),
                research.DailyBar("d2", 100, 101, 99, 100, 1, 0.01)]
        with tempfile.TemporaryDirectory() as directory:
            engine, _ = research._fresh_engine(Path(directory), "missing_funding")
            self.addCleanup(engine.close)
            engine.handle("/register_sleeve", {"strategy_id": "carry", "equity": 5000}, now=1.0)
            book = research._Book("carry", 5000.0)
            plans = {"carry": {0: [{"action": "enter", "kind": "carry"}],
                               2: [{"action": "exit", "kind": "carry"}]}}
            with self.assertRaisesRegex(RuntimeError, "incomplete funding.*d1"):
                research._replay(engine, bars, "BTC", {"carry": book}, plans, 0.0, 10000.0, [None] * 3)

    def test_stage3_does_not_read_out_of_sample_funding(self):
        bars = [research.DailyBar(f"2024-01-{index + 1:02d}", 100, 101, 99, 100, 1, 0.01)
                for index in range(20)]
        bars[-1] = research.DailyBar(bars[-1].day, 100, 101, 99, 100, 1, None)
        windowed = {coin: list(bars) for coin in ("BTC", "ETH", "SOL")}
        report, _ = research.stage3(windowed)
        self.assertEqual(len(report["carry_grid"]), 9)

    def test_profitable_vault_sweep_preserves_total_wealth(self):
        bars = [research.DailyBar("d0", 100.0, 100.0, 100.0, 100.0, 1.0, 0.0)]
        bars.extend(research.DailyBar(f"d{index}", 200.0, 200.0, 200.0, 200.0, 1.0, 0.0)
                    for index in range(1, 5))
        trade = research.Trade(0, 2, "d0", "d2", 1.0)
        with tempfile.TemporaryDirectory() as directory:
            result = research._run_single(Path(directory), "vault", bars, [trade],
                                          "trend", 0.0, [0.0] * 5, [0.0] * 5,
                                          sweep_every=3)
        self.assertGreater(result["vault_sweeps"], 0)
        self.assertGreater(result["vault_total"], 0)
        self.assertGreater(result["protected"]["final_equity"], 5000)
        self.assertTrue(result["forensics"]["chain_valid"])

    def test_stage3_never_probes_inverted_corner_parameters(self):
        bars = [research.DailyBar(f"2024-01-{index + 1:02d}", 100, 101, 99, 100, 1, 0.001)
                for index in range(20)]
        windowed = {coin: bars for coin in ("BTC", "ETH", "SOL")}
        checked = []

        def valid_probe(series, entry, exit_, *args):
            checked.append((entry, exit_))
            self.assertLessEqual(exit_, entry)
            return [research.Trade(index, index + 1, series[index].day, series[index + 1].day, 0.01)
                    for index in range(5)]

        with patch.object(research, "trend_trades", side_effect=valid_probe), \
                patch.object(research, "carry_trades", side_effect=valid_probe):
            research.stage3(windowed)
        self.assertTrue(checked)

    def test_stage3_rejects_single_trade_sibling_transfer(self):
        btc = [research.DailyBar(f"2024-01-{index + 1:02d}", 100, 101, 99, 100, 1, 0.001)
               for index in range(80)]
        eth = [research.DailyBar(bar.day, 101, 102, 100, 101, 1, 0.001) for bar in btc]
        sol = [research.DailyBar(bar.day, 102, 103, 101, 102, 1, 0.001) for bar in btc]
        windowed = {"BTC": btc, "ETH": eth, "SOL": sol}

        def trade_sample(series, entry, exit_, *args):
            count = 1 if series[0].open != 100 else 25
            return [research.Trade(index, index + 1, series[index].day, series[index + 1].day, 0.01)
                    for index in range(count)]

        with patch.object(research, "trend_trades", side_effect=trade_sample), \
                patch.object(research, "carry_trades", side_effect=trade_sample):
            report, selected = research.stage3(windowed)
        self.assertTrue(all(cell["siblings"]["ETH"] > 0 for cell in report["trend_grid"]))
        self.assertTrue(all(not cell["eligible"] for cell in report["trend_grid"]))
        self.assertIsNone(selected["trend"])

    def test_replay_fails_loudly_when_exit_evaluation_is_rejected(self):
        bars = [research.DailyBar(f"d{index}", 100.0, 101.0, 99.0, 100.0, 1.0, 0.0)
                for index in range(3)]
        trade = research.Trade(0, 2, "d0", "d2", 0.0, True)
        with tempfile.TemporaryDirectory() as directory:
            engine, _ = research._fresh_engine(Path(directory), "rejected_exit")
            self.addCleanup(engine.close)
            original = engine.handle

            def reject_exit(route, payload, **kwargs):
                if route == "/evaluate" and payload["intent"].get("reduce_only"):
                    return 200, {"action": "REJECT", "reason": "injected"}
                return original(route, payload, **kwargs)

            with patch.object(engine, "handle", side_effect=reject_exit), \
                    patch.object(research, "_fresh_engine", return_value=(engine, Path(directory) / "audit")):
                with self.assertRaisesRegex(RuntimeError, "replay exit evaluation rejected"):
                    research._run_single(Path(directory), "ignored", bars, [trade],
                                         "trend", 0.0, [0.0] * 5, [0.0] * 3)


if __name__ == "__main__":
    unittest.main()
