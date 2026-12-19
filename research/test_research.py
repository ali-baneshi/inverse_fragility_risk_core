"""Fast, deterministic offline check of the Path A research harness.

Runs the full 5-stage study on a compact synthetic fixture generated in memory
(so ``run_all.py`` always passes on a fresh clone with no multi-MB data files),
plus targeted regressions for the audit findings.  When a real
``research/data/manifest.json`` is present it is verified too.
"""

from __future__ import annotations

import json
import hashlib
import math
import sys
import tempfile
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research import fetch_public_data
from research import strategy_research as research
from inverse_fragility.sidecar import SidecarEngine
from inverse_fragility.forensics import analyze_audit_log

DAY_MS = 86_400_000
HOUR_MS = 3_600_000
N_DAYS = 2000
START = datetime(2023, 1, 1, tzinfo=timezone.utc)


def _synth_bars(seed: int, n: int = N_DAYS):
    import random

    rng = random.Random(seed)
    price = 100.0
    out = []
    for i in range(n):
        phase = (i // 25) % 5
        drift = {0: 0.014, 1: 0.0, 2: -0.012, 3: 0.010, 4: 0.0}[phase]
        r = drift + rng.gauss(0.0, 0.012)
        o = price
        c = price * (1.0 + r)
        h = max(o, c) * (1.0 + abs(rng.gauss(0.0, 0.008)))
        l = min(o, c) * (1.0 - abs(rng.gauss(0.0, 0.008)))
        v = 0.0 if i < 150 else 1000.0 + rng.random() * 500.0
        hourly = 0.00004 if (i % 50) < 30 else 0.000002
        ms = int(START.timestamp() * 1000) + i * DAY_MS
        out.append((ms, o, h, l, c, v, hourly))
        price = c
    return out


def _write_fixture(data_dir: Path, seed: int = 7) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    for coin, offset in (("BTC", 0), ("ETH", 1), ("SOL", 2)):
        bars = _synth_bars(seed + offset)
        candles = [
            {"s": coin, "t": ms, "T": ms + DAY_MS - 1, "i": "1d",
             "o": o, "h": h, "l": l, "c": c, "v": v, "n": int(v)}
            for (ms, o, h, l, c, v, _hourly) in bars
        ]
        funding = []
        for (ms, _o, _h, _l, _c, _v, hourly) in bars:
            for hour in range(24):
                funding.append({"coin": coin, "time": ms + hour * HOUR_MS, "fundingRate": hourly})
        (data_dir / f"candles_{coin}_1d.json").write_text(json.dumps(candles), encoding="utf-8")
        (data_dir / f"funding_{coin}.json").write_text(json.dumps(funding), encoding="utf-8")
    datasets = {}
    for path in data_dir.glob("*.json"):
        datasets[path.name] = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    (data_dir / "manifest.json").write_text(json.dumps({"datasets": datasets}), encoding="utf-8")


def _stage5_runs(metrics):
    return {
        key: value
        for key, value in metrics["stage5_replay"].items()
        if isinstance(value, dict) and "forensics" in value
    }


def test_last_bar_exit_no_indexerror() -> None:
    import random

    rng = random.Random(3)
    syn = []
    price = 100.0
    for i in range(40):
        c = price * (1.0 + rng.gauss(0.0, 0.01))
        syn.append(
            research.DailyBar(
                day=f"2024-01-{i+1:02d}", open=price, high=max(price, c),
                low=min(price, c), close=c, volume=1000.0, funding=0.00004,
            )
        )
        price = c
    # Force a funding collapse on the very last bar: a naive exit would index past the end.
    syn[-1] = research.DailyBar(
        day=syn[-1].day, open=syn[-1].open, high=syn[-1].high, low=syn[-1].low,
        close=syn[-1].close, volume=syn[-1].volume, funding=-0.01,
    )
    trades = research.carry_trades(syn, 0.0, 0.05, 0.0007, 0.001)
    if not (isinstance(trades, list)):
        raise AssertionError()


def test_t_stat_matches_xray_formula() -> None:
    returns = [0.01, -0.02, 0.03, 0.005, -0.01, 0.04, -0.015, 0.02]
    n = len(returns)
    mean = sum(returns) / n
    std = math.sqrt(sum((r - mean) ** 2 for r in returns) / (n - 1))
    xray_t = (mean / std) * math.sqrt(n)
    if not (abs(research._t_stat(returns) - xray_t) < 1e-12):
        raise AssertionError()


def test_same_day_collision_is_clock_clean() -> None:
    """Two sleeves acting on the same day must never trip CLOCK_SKEW_DETECTED."""
    import random

    rng = random.Random(11)
    bars = []
    price = 100.0
    for i in range(12):
        c = price * (1.0 + rng.gauss(0.0, 0.01))
        bars.append(
            research.DailyBar(
                day=f"2024-02-{i+1:02d}", open=price, high=max(price, c),
                low=min(price, c), close=c, volume=1000.0, funding=0.00003,
            )
        )
        price = c
    days = [bar.day for bar in bars]
    trend_trade = research.Trade(2, 6, days[2], days[6], 0.01)
    carry_trade = research.Trade(2, 6, days[2], days[6], 0.005)
    closes = []
    original_handle = SidecarEngine.handle
    def observe(engine, route, body, **kwargs):
        if route == "/fill" and body.get("is_close"):
            closes.append(dict(body))
        return original_handle(engine, route, body, **kwargs)
    with tempfile.TemporaryDirectory() as tmp, patch.object(SidecarEngine, "handle", new=observe):
        out = research._run_dual(
            Path(tmp), [trend_trade], bars, [carry_trade],
            # A wide structural cap lets both sleeves hold a same-day position
            # so the shared intra-day cursor is actually exercised; the live
            # dual run uses max_s_struct=0.9 for the same reason.
            replace(research.RiskConfig(), max_s_struct=0.9),
            False, 0.0007, [0.0] * len(bars), [0.0] * len(bars),
        )
        f = out["forensics"]
        if not (f['chain_valid'] is True):
            raise AssertionError()
        if not (f['clock_skew_rejects'] == 0):
            raise AssertionError(f)
        if not (f['recon_halts'] == 0):
            raise AssertionError(f)
        if not (f['evaluations'] >= 4):
            raise AssertionError()
        if not (closes):
            raise AssertionError()
        if not ([item['close_sequence'] for item in closes] == list(range(1, len(closes) + 1))):
            raise AssertionError()
        if not (len({item['execution_id'] for item in closes}) == len(closes)):
            raise AssertionError()
        if not ({item['close_producer'] for item in closes} == {'research-close'}):
            raise AssertionError()


def test_snapshot_never_uses_current_close_return() -> None:
    bars = [
        research.DailyBar(f"2024-03-0{i}", 100.0, 101.0, 99.0, 100.0, 1000.0, 0.0001)
        for i in range(1, 4)
    ]
    seen = []
    with tempfile.TemporaryDirectory():
        engine = type("Engine", (), {})()
        with patch.object(
            research,
            "_snapshot",
            side_effect=lambda *args: seen.append(args[6]),
        ):
            research._replay(
                engine,
                bars,
                "BTC",
                {},
                {},
                0.0007,
                1_700_000_000.0,
                [0.10, 0.20, 0.30],
            )
    # ``asset_returns`` is pre-aligned to the last completed return per bar;
    # the replay must forward entry ``index`` verbatim, never shift it.
    if not (seen == [0.1, 0.2, 0.3]):
        raise AssertionError()


def test_dual_sleeve_uses_explicit_config() -> None:
    bars = [
        research.DailyBar(f"2024-04-0{i}", 100.0, 101.0, 99.0, 100.0, 1000.0, 0.0001)
        for i in range(1, 5)
    ]
    days = [bar.day for bar in bars]
    trend_trade = research.Trade(0, 2, days[0], days[2], 0.01)
    carry_trade = research.Trade(0, 2, days[0], days[2], 0.005)
    cfg = research.RiskConfig(min_s_price=12.0)
    with tempfile.TemporaryDirectory() as tmp:
        out = research._run_dual(
            Path(tmp), [trend_trade], bars, [carry_trade],
            cfg, False, 0.0007, [0.0] * len(bars), [0.0] * len(bars),
        )
    if not (out['config']['min_s_price'] == 12.0):
        raise AssertionError()
    if not (out['sweep_every'] == 30):
        raise AssertionError()
    if not ('shared' in out['carry_risk_representation']):
        raise AssertionError()


def test_stage5_prior_returns_avoid_synthetic_zero_and_lookahead() -> None:
    is_bars = [
        research.DailyBar("d0", 100.0, 100.0, 100.0, 100.0, 1000.0, 0.0001),
        research.DailyBar("d1", 100.0, 110.0, 100.0, 110.0, 1000.0, 0.0001),
    ]
    oos_bars = [
        research.DailyBar("d2", 110.0, 121.0, 110.0, 121.0, 1000.0, 0.0001),
        research.DailyBar("d3", 121.0, 121.0, 121.0, 121.0, 1000.0, 0.0001),
        research.DailyBar("d4", 121.0, 121.0, 121.0, 121.0, 1000.0, 0.0001),
    ]
    is_returns = research._daily_returns(is_bars)
    prior = research._prior_completed_returns(oos_bars, is_returns[-1], is_bars[-1].close)
    if not (prior[0] == is_returns[-1]):
        raise AssertionError()
    if not (abs(prior[0] - 0.1) < 1e-12):
        raise AssertionError()
    if not (abs(prior[1] - (121.0 / 110.0 - 1.0)) < 1e-12):
        raise AssertionError()
    if not (prior[2] == 0.0):
        raise AssertionError()
    if not (all((value is not None for value in prior))):
        raise AssertionError()

    for index in range(len(oos_bars)):
        mutated = [
            replace(bar, close=bar.close * 3.0) if position == index else bar
            for position, bar in enumerate(oos_bars)
        ]
        mutated_prior = research._prior_completed_returns(
            mutated, is_returns[-1], is_bars[-1].close
        )
        if not (mutated_prior[index] == prior[index]):
            raise AssertionError(index)


def test_snapshot_omits_returns_when_no_prior_completed_bar() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        engine, _ = research._fresh_engine(Path(tmp), "probe", None)
        engine.handle(
            "/register_sleeve",
            {"strategy_id": "trend_sleeve", "equity": 10000.0},
            now=1000.0,
        )
        engine.handle(
            "/seed_returns", {"asset": "BTC", "returns": [0.04] * 30}, now=1000.5
        )
        sigma_fast = engine.core.vols["BTC"].sigma_fast
        sigma_slow = engine.core.vols["BTC"].sigma_slow
        bars = [research.DailyBar("d0", 100.0, 100.0, 100.0, 100.0, 1000.0, 0.0001)]
        books = {"trend_sleeve": research._Book("trend_sleeve", 10000.0)}
        research._snapshot(engine, books, bars, 0, "BTC", 1_700_000_000.0, None)
        if not (engine.core.vols['BTC'].sigma_fast == sigma_fast):
            raise AssertionError()
        if not (engine.core.vols['BTC'].sigma_slow == sigma_slow):
            raise AssertionError()


def test_stage5_negative_equity_fails_closed() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        engine, _ = research._fresh_engine(Path(tmp), "negative", None)
        engine.handle(
            "/register_sleeve",
            {"strategy_id": "trend_sleeve", "equity": 10000.0},
            now=1000.0,
        )
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1001.0)
        bars = [research.DailyBar("d0", 100.0, 100.0, 100.0, 100.0, 1000.0, 0.0001)]
        books = {"trend_sleeve": research._Book("trend_sleeve", -5.0)}
        try:
            research._snapshot(engine, books, bars, 0, "BTC", 1_700_000_000.0, None)
        except RuntimeError:
            pass
        else:
            raise AssertionError("negative replay equity produced a fabricated snapshot")


def test_research_summary_selection_counts_match_grids() -> None:
    original = research.DATA_DIR
    try:
        with tempfile.TemporaryDirectory() as data_tmp, tempfile.TemporaryDirectory() as out_tmp:
            data_dir = Path(data_tmp)
            _write_fixture(data_dir)
            research.DATA_DIR = data_dir
            metrics = research.run(Path(out_tmp))
    finally:
        research.DATA_DIR = original
    for grid_name, selected_key in (
        ("trend_grid", "trend_selected"),
        ("carry_grid", "carry_selected"),
    ):
        grid = metrics["stage3_is"][grid_name]
        eligible = [cell for cell in grid if cell["eligible"]]
        for cell in eligible:
            if not (cell['stats']['n'] >= 10):
                raise AssertionError((grid_name, cell))
            if not (cell['plateau'] is True):
                raise AssertionError((grid_name, cell))
            if not (cell['stress_mean'] > 0.0):
                raise AssertionError((grid_name, cell))
            if not (all((value > 0.0 for value in cell['siblings'].values()))):
                raise AssertionError((grid_name, cell))
        if metrics["stage3_is"][selected_key] is None:
            if not (eligible == []):
                raise AssertionError(grid_name)
        else:
            if not (eligible):
                raise AssertionError(grid_name)


def test_trend_fee_parity_and_same_day_actions() -> None:
    if not (research._trend_net_return(100.0, 200.0, 0.0007) == (200.0 - 100.0 - 100.0 * 0.0007 - 200.0 * 0.0007) / 100.0):
        raise AssertionError()
    if not (research._trend_net_return(100.0, 50.0, 0.0007) == (50.0 - 100.0 - 100.0 * 0.0007 - 50.0 * 0.0007) / 100.0):
        raise AssertionError()
    days = ["d0", "d1", "d2", "d3", "d4"]
    trades = [
        research.Trade(1, 1, "d1", "d1", 0.01),
        research.Trade(1, 2, "d1", "d2", 0.02),
        research.Trade(2, 3, "d2", "d3", 0.03),
    ]
    actions, skipped = research._plans_on_timeline(trades, days, "trend")
    if not (skipped == 1):
        raise AssertionError()
    if not ([a['action'] for a in actions[2]] == ['exit', 'enter']):
        raise AssertionError()


def test_full_harness_on_synthetic_fixture() -> None:
    original = research.DATA_DIR
    digests = []
    try:
        for _ in range(2):
            with tempfile.TemporaryDirectory() as data_tmp, tempfile.TemporaryDirectory() as out_tmp:
                data_dir = Path(data_tmp)
                _write_fixture(data_dir)
                research.DATA_DIR = data_dir
                metrics = research.run(Path(out_tmp))
                digests.append(metrics["metrics_sha256"])
                if not (metrics['stage3_is']['trials'] == research.M_TRIALS == 18):
                    raise AssertionError()
                if not (len(metrics['stage3_is']['trend_grid']) == 9):
                    raise AssertionError()
                if not (len(metrics['stage3_is']['carry_grid']) == 9):
                    raise AssertionError()
                runs = _stage5_runs(metrics)
                if not (runs):
                    raise AssertionError('no Stage 5 replay produced forensics')
                for name, run in runs.items():
                    f = run["forensics"]
                    if not (f['chain_valid'] is True):
                        raise AssertionError(name)
                    if not (f['clock_skew_rejects'] == 0):
                        raise AssertionError((name, f))
                    if not (f['recon_halts'] == 0):
                        raise AssertionError((name, f))
                    if not (analyze_audit_log(Path(out_tmp) / f['audit_name']).chain_valid is True):
                        raise AssertionError()
                # Volatility must be seeded from IS returns, never the 0.05 fallback.
                audit_lines = (Path(out_tmp) / runs["dual_sleeve"]["forensics"]["audit_name"]).read_text().splitlines()
                events = [json.loads(line)["event"] for line in audit_lines]
                if not ('seed_returns' in events):
                    raise AssertionError()
                # Stage 4 -> Stage 5 wiring: plan-protected run is present (or honestly blocked).
                if not ('carry_plan_protected' in metrics['stage5_replay']):
                    raise AssertionError()
                # No absolute local paths leak into the committed summary.
                text = (Path(out_tmp) / "path_a_summary.json").read_text()
                if not ('/home/' not in text and '/Users/' not in text):
                    raise AssertionError()
    finally:
        research.DATA_DIR = original
    if not (digests[0] == digests[1]):
        raise AssertionError('deterministic metrics digest changed between runs')


def test_stage4_plan_ignores_out_of_sample_returns() -> None:
    """Stage 5 config/Canary must be derived from IS data only.

    Perturbing every OOS close must not change the Stage 4 deployment plan or
    the Stage 5 RiskConfig / Canary state.
    """
    original = research.DATA_DIR
    try:
        with tempfile.TemporaryDirectory() as data_tmp:
            data_dir = Path(data_tmp)
            _write_fixture(data_dir)
            research.DATA_DIR = data_dir
            windowed, meta = research.load_study_window()

            def perturbed():
                out = {}
                for coin, bars in windowed.items():
                    is_bars, oos_bars = research.split(bars)
                    carry_bars = research.carry_window(bars)
                    carry_oos_start = research.split(carry_bars)[1][0].day
                    shifted = [
                        replace(
                            bar,
                            open=bar.open * 1.03,
                            high=bar.high * 1.03,
                            low=bar.low * 1.03,
                            close=bar.close * 1.03,
                        )
                        for bar in oos_bars
                    ]
                    out[coin] = is_bars + shifted
                    out[coin] = [
                        replace(bar, funding=(bar.funding * 1.7 if bar.funding is not None else None))
                        if bar.day >= carry_oos_start else bar
                        for bar in out[coin]
                    ]
                return out

            with tempfile.TemporaryDirectory() as out_tmp:
                with patch.object(
                    research, "load_study_window", return_value=(windowed, meta)
                ):
                    base = research.run(Path(out_tmp))
                with patch.object(
                    research, "load_study_window", return_value=(perturbed(), meta)
                ):
                    shifted = research.run(Path(out_tmp) / "shifted")
    finally:
        research.DATA_DIR = original

    for key in ("trend_convex", "carry_concave"):
        if key not in base["stage4_holdout"]:
            continue
        left = base["stage4_holdout"][key]
        right = shifted["stage4_holdout"][key]
        if not (left['plan_source'] == 'in_sample_only'):
            raise AssertionError()
        if not (left['plan_config'] == right['plan_config']):
            raise AssertionError(key)
        if not (left['deploy'] == right['deploy']):
            raise AssertionError(key)
        if not (left['start_in_canary'] == right['start_in_canary']):
            raise AssertionError(key)
        if not (left['is_xray'] == right['is_xray']):
            raise AssertionError(key)

    for name, run in _stage5_runs(base).items():
        other = _stage5_runs(shifted)[name]
        if not (run.get('config') == other.get('config')):
            raise AssertionError(name)
        if not (run.get('start_in_canary') == other.get('start_in_canary')):
            raise AssertionError(name)
        if not (run.get('carry_start_in_canary') == other.get('carry_start_in_canary')):
            raise AssertionError(name)


def test_day0_stress_proxy_has_no_lookahead() -> None:
    """Perturbing bars[0].close must not change the day-0 market stress proxy."""
    history = [
        research.DailyBar(
            f"2024-01-{i + 1:02d}", 100.0, 101.0, 99.0,
            100.0 + (i % 4) * 0.7, 1000.0, 0.0001,
        )
        for i in range(8)
    ]

    def bars_with(close0: float):
        return [
            research.DailyBar(
                f"2024-02-{i + 1:02d}", 100.0, 101.0, 99.0,
                close0 if i == 0 else 100.0, 1000.0, 0.0001,
            )
            for i in range(8)
        ]

    base = research._stress_proxy(bars_with(100.0), 0, history)
    shifted = research._stress_proxy(bars_with(500.0), 0, history)
    if not (math.isfinite(base)):
        raise AssertionError()
    if not (base == shifted):
        raise AssertionError('day-0 stress proxy leaked bars[0].close (lookahead bias)')


def test_same_day_exit_entry_observes_return_once() -> None:
    """A same-day exit+entry must observe each day's return exactly once."""
    from collections import Counter

    bars = [
        research.DailyBar(f"2024-06-{i + 1:02d}", 100.0, 101.0, 99.0, 100.0, 1000.0, 0.0001)
        for i in range(5)
    ]
    days = [bar.day for bar in bars]
    trades = [
        research.Trade(1, 2, days[1], days[2], 0.01),
        research.Trade(2, 3, days[2], days[3], 0.01),
    ]
    actions, _ = research._plans_on_timeline(trades, days, "trend")
    if not ([a['action'] for a in actions[2]] == ['exit', 'enter']):
        raise AssertionError()

    seen: list[tuple[int, object]] = []
    original = research._snapshot

    def spy(*args, **kwargs):
        seen.append((args[3], args[6]))
        return original(*args, **kwargs)

    with tempfile.TemporaryDirectory() as tmp:
        engine = SidecarEngine(Path(tmp) / "s.json", Path(tmp) / "a.jsonl")
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1.0)
        books = {"A": research._Book(strategy_id="A", cash=10000.0)}
        with patch.object(research, "_snapshot", side_effect=spy):
            research._replay(
                engine, bars, "BTC", books, {"A": actions}, 0.0007,
                1_700_000_000.0, [0.1, 0.2, 0.3, 0.4, 0.5], 0, [],
            )
    counts = Counter(index for index, ret in seen if ret is not None)
    if not (counts):
        raise AssertionError('no asset returns were observed')
    if not (all((count == 1 for count in counts.values()))):
        raise AssertionError(counts)
    # Day 2 both exits and re-enters; the re-confirmation snapshot must pass None.
    if not ([ret for index, ret in seen if index == 2].count(None) >= 1):
        raise AssertionError()


def test_duplicate_close_does_not_change_research_cash() -> None:
    bars = [research.DailyBar(f"2024-06-0{day}", 100.0, 101.0, 99.0, 100.0, 1000.0, 0.0001)
            for day in range(1, 5)]
    trade = research.Trade(0, 2, bars[0].day, bars[2].day, 0.0)
    actions, _ = research._plans_on_timeline([trade], [bar.day for bar in bars], "trend")
    with tempfile.TemporaryDirectory() as tmp:
        engine = SidecarEngine(Path(tmp) / "s.json", Path(tmp) / "a.jsonl")
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1.0)
        book = research._Book(strategy_id="A", cash=10000.0)
        cash_before_close = []
        handle = engine.handle
        def duplicate(route, body, **kwargs):
            if route == "/fill" and body.get("is_close"):
                cash_before_close.append(book.cash)
                return 200, {"ok": True, "duplicate": True}
            return handle(route, body, **kwargs)
        try:
            with patch.object(engine, "handle", side_effect=duplicate):
                research._replay(engine, bars, "BTC", {"A": book}, {"A": actions}, 0.0007,
                                 1_700_000_000.0, [0.0] * len(bars))
        except RuntimeError as exc:
            if not ('ambiguous' in str(exc)):
                raise AssertionError()
        else:
            raise AssertionError("duplicate close was accepted")
        finally:
            engine.close()
        if not (cash_before_close and book.cash == cash_before_close[0]):
            raise AssertionError()
        if not (book.position is not None):
            raise AssertionError()


def run_research_tests() -> None:
    test_last_bar_exit_no_indexerror()
    test_t_stat_matches_xray_formula()
    test_same_day_collision_is_clock_clean()
    test_snapshot_never_uses_current_close_return()
    test_dual_sleeve_uses_explicit_config()
    test_trend_fee_parity_and_same_day_actions()
    test_stage5_prior_returns_avoid_synthetic_zero_and_lookahead()
    test_snapshot_omits_returns_when_no_prior_completed_bar()
    test_stage5_negative_equity_fails_closed()
    test_research_summary_selection_counts_match_grids()
    test_full_harness_on_synthetic_fixture()
    test_stage4_plan_ignores_out_of_sample_returns()
    test_day0_stress_proxy_has_no_lookahead()
    test_same_day_exit_entry_observes_return_once()
    test_duplicate_close_does_not_change_research_cash()
    if (research.DATA_DIR / "manifest.json").exists():
        manifest = fetch_public_data.verify_snapshot()
        if not (len(manifest['datasets']) == 6):
            raise AssertionError()
    print("PATH A RESEARCH HARNESS PASSED (synthetic fixture + regressions)")


if __name__ == "__main__":
    run_research_tests()
