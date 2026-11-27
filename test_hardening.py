"""Focused regression checks for the fail-closed input boundaries added in the audit."""

from __future__ import annotations

import json
import tempfile
from dataclasses import replace
from pathlib import Path

from forensics import analyze_audit_log
from hyperliquid_paper import (
    BookSnapshot,
    _apply_entry,
    _apply_exit,
    momentum_bps,
    simulate_market_fill,
)
from risk_core import Position, RiskConfig, RiskCore, TradeIntent
from sidecar import SidecarEngine
from xray import run_xray


def _fresh_core() -> RiskCore:
    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    core.on_snapshot(1000.0, 10000.0, [], {"BTC": 0.04})
    return core


def test_invalid_snapshots_fail_closed() -> None:
    for position in (
        Position("A", "BTC", "venue", "USDC", "long", float("nan")),
        Position("A", "BTC", "venue", "USDC", "long", -5000.0),
    ):
        core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.04))
        core.register_sleeve("A", 10000.0)
        try:
            core.on_snapshot(1000.0, 10000.0, [position], {"BTC": 0.04})
        except ValueError:
            pass
        else:
            raise AssertionError("Malformed snapshot was accepted")
        assert core.recon_mismatch is True
        assert core.last_snapshot_ts is None

    core = _fresh_core()
    try:
        core.on_snapshot(1001.0, 10000.0, [], {"BTC": float("nan")})
    except ValueError:
        pass
    else:
        raise AssertionError("NaN volatility observation was accepted")
    assert core.recon_mismatch is True

    core = _fresh_core()
    try:
        core.on_snapshot(1001.0, 10000.0, [], {"BTC": 0.04}, market_stress_mult=0.5)
    except ValueError:
        pass
    else:
        raise AssertionError("Stress multiplier below 1.0 was accepted")
    assert core.recon_mismatch is True


def test_invalid_and_duplicate_fills_fail_closed() -> None:
    core = _fresh_core()
    try:
        core.on_fill(None, "A", float("nan"), 0.0, 1001.0)
    except ValueError:
        pass
    else:
        raise AssertionError("NaN realized PnL was accepted")
    assert core.sleeves["A"].equity == 10000.0
    assert core.recon_mismatch is True

    core = _fresh_core()
    decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0), 1001.0)
    assert decision.order_id is not None
    core.on_fill(decision.order_id, "A", 100.0, 0.0, 1001.0)
    assert core.sleeves["A"].equity == 10100.0
    try:
        core.on_fill(decision.order_id, "A", 100.0, 0.0, 1001.0)
    except ValueError:
        pass
    else:
        raise AssertionError("Duplicate fill was accepted")
    assert core.sleeves["A"].equity == 10100.0
    assert core.recon_mismatch is True


def test_slippage_is_side_aware() -> None:
    core = _fresh_core()
    core.on_fill(
        None,
        "A",
        0.0,
        0.0,
        1001.0,
        expected_price=100.0,
        actual_price=90.0,
        asset="BTC",
        side="long",
        position_side="long",
    )
    assert core.sleeves["A"].in_canary is False

    core = _fresh_core()
    core.on_fill(
        None,
        "A",
        0.0,
        0.0,
        1001.0,
        expected_price=100.0,
        actual_price=97.0,
        asset="BTC",
        side="short",
        position_side="short",
    )
    assert core.sleeves["A"].in_canary is True

    core = _fresh_core()
    core.on_fill(
        None,
        "A",
        0.0,
        0.0,
        1001.0,
        expected_price=100.0,
        actual_price=103.0,
        asset="BTC",
        side="long",
        position_side="long",
    )
    assert core.sleeves["A"].in_canary is True

    core = _fresh_core()
    core.on_fill(
        None,
        "A",
        0.0,
        0.0,
        1001.0,
        expected_price=100.0,
        actual_price=103.0,
        asset="BTC",
        side="short",
        position_side="long",
    )
    assert core.sleeves["A"].in_canary is False

    core = _fresh_core()
    core.on_fill(
        None,
        "A",
        0.0,
        0.0,
        1001.0,
        expected_price=100.0,
        actual_price=103.0,
        asset="BTC",
        side="long",
        position_side="short",
    )
    assert core.sleeves["A"].in_canary is True

    core = _fresh_core()
    core.on_fill(
        None,
        "A",
        0.0,
        0.0,
        1001.0,
        expected_price=100.0,
        actual_price=103.0,
        asset="BTC",
        side="short",
        position_side="short",
    )
    assert core.sleeves["A"].in_canary is False

    core = _fresh_core()
    core.on_fill(
        None,
        "A",
        0.0,
        0.0,
        1001.0,
        expected_price=100.0,
        actual_price=97.0,
        asset="BTC",
        side="short",
        position_side="long",
    )
    assert core.sleeves["A"].in_canary is True


def test_clock_skew_blocks_new_risk_but_not_exits() -> None:
    core = _fresh_core()
    blocked = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 500.0)
    assert blocked.action == "REJECT" and blocked.reason == "CLOCK_SKEW_DETECTED"
    allowed = core.evaluate(
        TradeIntent("A", "BTC", "venue", "USDC", "short", 100.0, reduce_only=True), 500.0
    )
    assert allowed.action == "ALLOW"


def test_all_loosening_fields_are_timelocked() -> None:
    core = _fresh_core()
    base = core.cfg
    loosening_updates = {
        "min_s_price": base.min_s_price - 1.0,
        "max_s_struct": base.max_s_struct + 0.1,
        "initial_floor_ratio": base.initial_floor_ratio - 0.1,
        "vol_floor": base.vol_floor - 0.01,
        "hedge_alpha": base.hedge_alpha + 0.1,
        "lease_ttl_sec": base.lease_ttl_sec + 10.0,
        "max_recon_drift": base.max_recon_drift + 0.01,
        "canary_ratio": base.canary_ratio + 0.01,
        "canary_unlock_ret": base.canary_unlock_ret - 0.01,
        "canary_unlock_trades": base.canary_unlock_trades - 1,
        "canary_unlock_sec": base.canary_unlock_sec - 60.0,
        "max_slippage_vol_mult": base.max_slippage_vol_mult + 0.1,
        "config_timelock_sec": base.config_timelock_sec - 60.0,
    }
    for field, value in loosening_updates.items():
        candidate = replace(base, **{field: value})
        status = core.request_config_update(candidate, now=1001.0)
        assert status.startswith("TIMELOCKED_"), (field, status)
        assert getattr(core.cfg, field) == getattr(base, field)

    tightened = replace(base, min_s_price=base.min_s_price + 1.0)
    assert core.request_config_update(tightened, now=1002.0) == "APPLIED_IMMEDIATELY"


def test_duplicate_sleeve_and_invalid_intent() -> None:
    core = _fresh_core()
    core.sleeves["A"].in_canary = True
    core.sleeves["A"].floor = 9000.0
    try:
        core.register_sleeve("A", 8000.0)
    except ValueError:
        pass
    else:
        raise AssertionError("Duplicate sleeve registration was accepted")
    assert core.sleeves["A"].in_canary is True
    assert core.sleeves["A"].floor == 9000.0

    bad = TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0, reduce_only="false")  # type: ignore[arg-type]
    decision = core.evaluate(bad, 1001.0)
    assert decision.action == "REJECT" and decision.reason == "INVALID_INTENT_INPUT"


def test_invalid_config_and_restart_are_fail_closed() -> None:
    try:
        RiskConfig(min_s_price=float("nan"))
    except ValueError:
        pass
    else:
        raise AssertionError("NaN config was accepted")

    core = _fresh_core()
    reborn = RiskCore.load_state(core.dump_state())
    decision = reborn.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 1001.0)
    assert decision.action == "REJECT" and decision.reason == "STALE_TELEMETRY_LEASE_EXPIRED"


def test_xray_rejects_non_finite_and_invalid_parameters() -> None:
    for returns, ruin_dd, trials in (
        ([0.01, 0.02, float("nan"), 0.03, 0.04], 0.25, 1),
        ([0.01, 0.02, 0.03, 0.04, 0.05], 0.0, 1),
        ([0.01, 0.02, 0.03, 0.04, 0.05], 0.25, 0),
    ):
        try:
            run_xray("invalid", returns, ruin_dd=ruin_dd, num_trials=trials)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid X-Ray input was accepted")


def test_forensics_rejects_unhashed_and_malformed_records() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = SidecarEngine(Path(tmp) / "state.json", audit_path)
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0})
        with open(audit_path, "a", encoding="utf-8") as f:
            f.write('{"event":"fill","realized_pnl":999}\n')
        report = analyze_audit_log(audit_path)
        assert report.chain_valid is False
        assert report.tamper_line == 2

    with tempfile.TemporaryDirectory() as tmp:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = SidecarEngine(Path(tmp) / "state.json", audit_path)
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0})
        with open(audit_path, "a", encoding="utf-8") as f:
            f.write("not-json\n")
        report = analyze_audit_log(audit_path)
        assert report.chain_valid is False
        assert report.tamper_line == 2


def test_sidecar_stress_passthrough_and_fill_audit() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = SidecarEngine(Path(tmp) / "state.json", audit_path)
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0})
        code, _ = engine.handle(
            "/snapshot",
            {
                "timestamp": 1000.0,
                "total_equity": 10000.0,
                "positions": [],
                "asset_daily_returns": {"BTC": 0.04},
                "market_stress_mult": 2.0,
            },
        )
        assert code == 200
        assert engine.core.market_stress_mult == 2.0

        code, decision = engine.handle(
            "/evaluate",
            {
                "now": 1001.0,
                "intent": {
                    "strategy_id": "A",
                    "asset": "BTC",
                    "venue": "hyperliquid",
                    "collateral": "USDC",
                    "side": "long",
                    "desired_notional": 1000.0,
                },
            },
        )
        assert code == 200 and decision["order_id"]
        code, _ = engine.handle(
            "/fill",
            {
                "order_id": decision["order_id"],
                "strategy_id": "A",
                "realized_pnl": -0.5,
                "raw_return": 0.0,
                "timestamp": 1002.0,
                "expected_price": 100.0,
                "actual_price": 100.1,
                "asset": "BTC",
                "side": "long",
                "position_side": "long",
            },
        )
        assert code == 200
        records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        snapshot = next(rec for rec in records if rec["event"] == "snapshot")
        fill = next(rec for rec in records if rec["event"] == "fill")
        assert snapshot["market_stress_mult"] == 2.0
        assert fill["order_id"] == decision["order_id"]
        assert fill["side"] == "long"
        assert fill["position_side"] == "long"
        assert fill["expected_price"] == 100.0
        assert fill["actual_price"] == 100.1
        assert analyze_audit_log(audit_path).chain_valid is True


def test_sidecar_refuses_tampered_audit_and_rejected_inputs() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        state_path = Path(tmp) / "state.json"
        audit_path = Path(tmp) / "audit.jsonl"
        engine = SidecarEngine(state_path, audit_path)
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0})
        try:
            engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 9000.0})
        except ValueError:
            pass
        else:
            raise AssertionError("Sidecar accepted duplicate sleeve registration")

        try:
            engine.handle(
                "/fill",
                {
                    "strategy_id": "A",
                    "realized_pnl": float("nan"),
                    "raw_return": 0.0,
                    "timestamp": 1000.0,
                },
            )
        except ValueError:
            pass
        else:
            raise AssertionError("Sidecar accepted a NaN fill")
        records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        assert any(rec["event"] == "fill_rejected" for rec in records)

        audit_path.write_text(
            audit_path.read_text(encoding="utf-8").replace("10000.0", "9000.0"),
            encoding="utf-8",
        )
        try:
            SidecarEngine(state_path, audit_path)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Sidecar appended to a tampered audit log")


def test_synthetic_book_fills_and_momentum() -> None:
    fill = simulate_market_fill([(100.0, 1.0), (101.0, 1.0)], "long", 250.0)
    assert fill.filled is True
    assert fill.partial is True
    # Displayed depth is only 100 + 101 = 201 notional, so a 250 request is partial.
    assert abs(fill.qty - (1.0 + 1.0)) < 1e-12
    assert abs(fill.price - 201.0 / fill.qty) < 1e-12
    assert abs(fill.notional - 201.0) < 1e-12
    assert simulate_market_fill([], "long", 100.0).filled is False
    assert abs(momentum_bps([(0.0, 100.0), (10.0, 100.5), (20.0, 101.0)], 10.0) - 49.7512) < 1e-3
    assert momentum_bps([(0.0, 100.0)], 10.0) is None


def test_paper_entry_exit_accounting() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        state_path = Path(tmp) / "state.json"
        audit_path = Path(tmp) / "audit.jsonl"
        engine = SidecarEngine(state_path, audit_path)
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0})
        engine.handle(
            "/snapshot",
            {
                "timestamp": 1000.0,
                "total_equity": 10000.0,
                "positions": [],
                "asset_daily_returns": {"BTC": 0.04},
                "market_stress_mult": 1.0,
            },
        )
        entry_book = BookSnapshot(
            coin="BTC",
            exchange_time_ms=1_001_000,
            received_at=1001.0,
            bid=100.0,
            ask=100.1,
            mid=100.05,
            spread_bps=10.0,
            bids=((100.0, 100.0),),
            asks=((100.1, 100.0),),
            latency_ms=1.0,
        )
        decision = engine.handle(
            "/evaluate",
            {
                "now": 1001.0,
                "intent": {
                    "strategy_id": "A",
                    "asset": "BTC",
                    "venue": "hyperliquid",
                    "collateral": "USDC",
                    "side": "long",
                    "desired_notional": 1000.0,
                    "horizon_days": 1.0,
                },
            },
        )[1]
        position = _apply_entry(
            engine, entry_book, decision, "long", 100.05, "BTC", "A", 0.0005
        )
        assert position is not None
        assert position.entry_price == 100.1
        assert abs(position.initial_fee - position.initial_notional * 0.0005) < 1e-12

        exit_book = BookSnapshot(
            coin="BTC",
            exchange_time_ms=1_002_000,
            received_at=1002.0,
            bid=101.0,
            ask=101.1,
            mid=101.05,
            spread_bps=9.9,
            bids=((101.0, 100.0),),
            asks=((101.1, 100.0),),
            latency_ms=1.0,
        )
        remaining, trade = _apply_exit(
            engine, exit_book, position, 101.05, "BTC", "A", 0.0005, "TEST"
        )
        assert remaining is None
        assert trade is not None
        assert trade["gross_pnl"] > 0.0
        assert trade["fees"] > 0.0
        assert trade["partial_exit_fills"] == 1
        records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        exit_fill = [rec for rec in records if rec["event"] == "fill"][-1]
        assert abs(exit_fill["raw_return"] - trade["net_pnl"] / position.initial_notional) < 1e-9
        assert analyze_audit_log(audit_path).chain_valid is True


def run_hardening_tests() -> None:
    test_invalid_snapshots_fail_closed()
    test_invalid_and_duplicate_fills_fail_closed()
    test_slippage_is_side_aware()
    test_clock_skew_blocks_new_risk_but_not_exits()
    test_all_loosening_fields_are_timelocked()
    test_duplicate_sleeve_and_invalid_intent()
    test_invalid_config_and_restart_are_fail_closed()
    test_xray_rejects_non_finite_and_invalid_parameters()
    test_forensics_rejects_unhashed_and_malformed_records()
    test_sidecar_stress_passthrough_and_fill_audit()
    test_sidecar_refuses_tampered_audit_and_rejected_inputs()
    test_synthetic_book_fills_and_momentum()
    test_paper_entry_exit_accounting()
    print("CORE HARDENING REGRESSIONS PASSED.")


if __name__ == "__main__":
    run_hardening_tests()
