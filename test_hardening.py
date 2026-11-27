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
    # Execution side alone determines adverse direction:
    # buy ("long") is adverse above expected; sell ("short") is adverse below.
    cases = [
        ("long entry (buy)", "long", False, 103.0, True),
        ("long entry (buy)", "long", False, 97.0, False),
        ("long exit (sell)", "short", True, 97.0, True),
        ("long exit (sell)", "short", True, 103.0, False),
        ("short entry (sell)", "short", False, 97.0, True),
        ("short entry (sell)", "short", False, 103.0, False),
        ("short exit (buy)", "long", True, 103.0, True),
        ("short exit (buy)", "long", True, 97.0, False),
    ]
    for label, side, is_close, actual, expect_canary in cases:
        core = _fresh_core()
        core.on_fill(
            None,
            "A",
            0.0,
            0.0,
            1001.0,
            expected_price=100.0,
            actual_price=actual,
            asset="BTC",
            side=side,
            is_close=is_close,
            counts_for_canary=False,
        )
        assert core.sleeves["A"].in_canary is expect_canary, (label, actual)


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
        "hedge_alpha": base.hedge_alpha - 0.1,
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


def test_hedge_alpha_timelock_direction() -> None:
    # Lowering hedge_alpha grants more hedge credit and loosens risk limits.
    core = _fresh_core()
    base = core.cfg
    loosened = replace(base, hedge_alpha=0.0)
    status = core.request_config_update(loosened, now=1001.0)
    assert status.startswith("TIMELOCKED_")
    assert core.cfg.hedge_alpha == base.hedge_alpha

    # Raising hedge_alpha assumes a worse hedge and tightens immediately.
    core = _fresh_core()
    tightened = replace(core.cfg, hedge_alpha=1.0)
    assert core.request_config_update(tightened, now=1001.0) == "APPLIED_IMMEDIATELY"
    assert core.cfg.hedge_alpha == 1.0


def test_clock_spoof_cannot_backdate_or_fast_forward_gates() -> None:
    core = _fresh_core()
    base = core.cfg
    loose = replace(base, min_s_price=base.min_s_price - 1.0)
    try:
        core.request_config_update(loose, now=0.0)
    except ValueError:
        pass
    else:
        raise AssertionError("Backdated config update was accepted")
    assert core.pending_cfg is None
    assert core.cfg.min_s_price == base.min_s_price

    try:
        core.on_fill(None, "A", 0.0, 0.0, 500.0)
    except ValueError:
        pass
    else:
        raise AssertionError("Backdated fill was accepted")
    assert core.recon_mismatch is True

    core = _fresh_core()
    try:
        core.on_snapshot(500.0, 10000.0, [], {"BTC": 0.04})
    except ValueError:
        pass
    else:
        raise AssertionError("Backdated snapshot was accepted")
    assert core.recon_mismatch is True
    assert core.last_snapshot_ts == 1000.0

    core = _fresh_core()
    blocked = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 500.0)
    assert blocked.action == "REJECT" and blocked.reason == "CLOCK_SKEW_DETECTED"

    # A far-future fill may advance ordering evidence, but it cannot unlock
    # the Canary time gate; only confirmed snapshots can.
    core = _fresh_core()
    sleeve = core.sleeves["A"]
    sleeve.in_canary = True
    sleeve.canary_entered_at = 1000.0
    sleeve.canary_trades = 15
    sleeve.canary_cum_ret = 0.0
    core.on_fill(None, "A", 0.0, 1.0, 10**9)
    assert sleeve.in_canary is True


def test_closing_fill_releases_mark_without_double_count() -> None:
    core = _fresh_core()
    core.on_snapshot(1001.0, 8500.0, [], {"BTC": 0.04}, sleeve_unrealized_pnl={"A": -1500.0})
    assert core.sleeves["A"].unrealized_pnl == -1500.0
    assert core.sleeves["A"].in_canary is False

    core.on_fill(None, "A", realized_pnl=-1500.0, raw_return=-0.15, timestamp=1002.0)
    assert core.sleeves["A"].equity == 8500.0
    assert core.sleeves["A"].unrealized_pnl == 0.0
    assert core.sleeves["A"].in_canary is False
    assert core.total_equity == 8500.0


def test_canary_reject_leaves_no_in_flight() -> None:
    core = _fresh_core()
    core.sleeves["A"].in_canary = True
    core.sleeves["A"].equity = 0.0
    decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 1001.0)
    assert decision.action == "REJECT"
    assert decision.order_id is None
    assert core.in_flight == {}


def test_opening_fill_does_not_count_for_canary() -> None:
    core = _fresh_core()
    sleeve = core.sleeves["A"]
    sleeve.in_canary = True
    sleeve.canary_entered_at = 1000.0
    sleeve.ema_equity = 10000.0

    core.on_fill(
        None, "A", realized_pnl=-5.0, raw_return=0.0, timestamp=1001.0,
        is_close=False, counts_for_canary=False,
    )
    assert sleeve.canary_trades == 0
    assert sleeve.canary_cum_ret == 0.0
    assert sleeve.ema_equity == 10000.0
    assert sleeve.equity == 9995.0

    core.on_fill(
        None, "A", realized_pnl=0.0, raw_return=0.01, timestamp=1002.0,
        is_close=True, counts_for_canary=True,
    )
    assert sleeve.canary_trades == 1
    assert abs(sleeve.canary_cum_ret - 0.01) < 1e-12

    try:
        core.on_fill(
            None, "A", 0.0, 0.0, 1003.0, is_close=False, counts_for_canary=True
        )
    except ValueError:
        pass
    else:
        raise AssertionError("An opening fill was allowed to count as a Canary trade")


def test_capital_flow_fail_closed() -> None:
    core = _fresh_core()
    for strategy_id, delta in (
        ("missing", 100.0),
        ("A", float("nan")),
        ("A", float("inf")),
        ("A", -10001.0),
    ):
        try:
            core.record_capital_flow(strategy_id, delta)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid capital flow accepted: {strategy_id}, {delta}")
    assert core.sleeves["A"].equity == 10000.0

    core.record_capital_flow("A", 1000.0)
    assert core.sleeves["A"].equity == 11000.0
    core.record_capital_flow("A", -1000.0, is_vault_sweep=True)
    assert core.sleeves["A"].equity == 10000.0


def test_observe_returns_does_not_renew_lease() -> None:
    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    core.observe_returns("BTC", [0.01, 0.02, 0.05])
    assert core.last_snapshot_ts is None
    decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 1000.0)
    assert decision.action == "REJECT" and decision.reason == "STALE_TELEMETRY_LEASE_EXPIRED"
    assert core.vols["BTC"].sigma_fast > 0.0

    try:
        core.request_config_update(core.cfg, now=1000.0)
    except ValueError:
        pass
    else:
        raise AssertionError("Config update was accepted without a snapshot clock")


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
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
        code, _ = engine.handle(
            "/snapshot",
            {
                "total_equity": 10000.0,
                "positions": [],
                "asset_daily_returns": {"BTC": 0.04},
                "market_stress_mult": 2.0,
            },
            now=1000.0,
        )
        assert code == 200
        assert engine.core.market_stress_mult == 2.0

        code, decision = engine.handle(
            "/evaluate",
            {
                "intent": {
                    "strategy_id": "A",
                    "asset": "BTC",
                    "venue": "hyperliquid",
                    "collateral": "USDC",
                    "side": "long",
                    "desired_notional": 1000.0,
                },
            },
            now=1001.0,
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
                "is_close": False,
                "counts_for_canary": False,
            },
            now=1002.0,
        )
        assert code == 200
        records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        snapshot = next(rec for rec in records if rec["event"] == "snapshot")
        fill = next(rec for rec in records if rec["event"] == "fill")
        assert snapshot["market_stress_mult"] == 2.0
        assert fill["order_id"] == decision["order_id"]
        assert fill["side"] == "long"
        assert fill["is_close"] is False
        assert fill["counts_for_canary"] is False
        assert fill["expected_price"] == 100.0
        assert fill["actual_price"] == 100.1
        assert analyze_audit_log(audit_path).chain_valid is True


def test_sidecar_refuses_tampered_audit_and_rejected_inputs() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        state_path = Path(tmp) / "state.json"
        audit_path = Path(tmp) / "audit.jsonl"
        engine = SidecarEngine(state_path, audit_path)
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0})
        code, _ = engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 9000.0})
        assert code == 400, "Sidecar accepted duplicate sleeve registration"

        code, _ = engine.handle(
            "/fill",
            {
                "strategy_id": "A",
                "realized_pnl": float("nan"),
                "raw_return": 0.0,
            },
        )
        assert code == 400, "Sidecar accepted a NaN fill"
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


def test_sidecar_clock_authority_ignores_body_time() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = SidecarEngine(Path(tmp) / "state.json", audit_path)
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1000.0)

        # A body "now" of 0 cannot backdate the Ulysses Timelock.
        code, result = engine.handle(
            "/config",
            {"updates": {"min_s_price": 5.0}, "now": 0.0},
            now=1001.0,
        )
        assert code == 200
        assert result["status"].startswith("TIMELOCKED_")
        assert engine.core.cfg.min_s_price == 10.0
        assert engine.core.pending_cfg_activates_at == 1001.0 + engine.core.cfg.config_timelock_sec

        # A body timestamp cannot backdate a snapshot or a fill.
        code, _ = engine.handle(
            "/snapshot",
            {"total_equity": 10000.0, "positions": [], "timestamp": 0.0},
            now=1002.0,
        )
        assert code == 200
        assert engine.core.last_snapshot_ts == 1002.0


def test_sidecar_malformed_routes_fail_closed_and_audit() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = SidecarEngine(Path(tmp) / "state.json", audit_path)
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1001.0)
        equity_before = engine.core.sleeves["A"].equity

        code, _ = engine.handle(
            "/snapshot", {"total_equity": 10000.0, "positions": "not-a-list"}, now=1002.0
        )
        assert code == 400
        assert engine.core.recon_mismatch is True
        assert engine.core.last_snapshot_ts == 1001.0

        code, _ = engine.handle(
            "/fill", {"strategy_id": "A", "raw_return": 0.0}, now=1003.0
        )
        assert code == 400
        assert engine.core.sleeves["A"].equity == equity_before

        for body in (
            {"strategy_id": "A", "delta_amount": float("nan")},
            {"strategy_id": "missing", "delta_amount": 100.0},
            {"strategy_id": "A", "delta_amount": -20000.0},
        ):
            code, _ = engine.handle("/capital_flow", body, now=1004.0)
            assert code == 400
        assert engine.core.sleeves["A"].equity == equity_before

        code, _ = engine.reject_malformed("/fill", "invalid JSON body")
        assert code == 400

        code, _ = engine.handle("/config", {"updates": {"unknown_field": 1}}, now=1005.0)
        assert code == 400

        records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        events = [record["event"] for record in records]
        assert "snapshot_rejected" in events
        assert events.count("fill_rejected") == 2
        assert events.count("capital_flow_rejected") == 3
        assert "config_rejected" in events
        assert analyze_audit_log(audit_path).chain_valid is True


def test_sidecar_config_requires_snapshot_and_seed_returns_is_audited() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = SidecarEngine(Path(tmp) / "state.json", audit_path)
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)

        code, _ = engine.handle("/config", {"updates": {"min_s_price": 5.0}}, now=1001.0)
        assert code == 400
        assert engine.core.pending_cfg is None

        code, result = engine.handle(
            "/seed_returns", {"asset": "BTC", "returns": [0.01, 0.02, 0.05]}, now=1002.0
        )
        assert code == 200
        assert engine.core.last_snapshot_ts is None
        assert result["sigma_fast"] > 0.0
        records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        assert any(record["event"] == "seed_returns" for record in records)
        assert any(record["event"] == "config_rejected" for record in records)
        assert analyze_audit_log(audit_path).chain_valid is True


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
    test_hedge_alpha_timelock_direction()
    test_clock_spoof_cannot_backdate_or_fast_forward_gates()
    test_closing_fill_releases_mark_without_double_count()
    test_canary_reject_leaves_no_in_flight()
    test_opening_fill_does_not_count_for_canary()
    test_capital_flow_fail_closed()
    test_observe_returns_does_not_renew_lease()
    test_duplicate_sleeve_and_invalid_intent()
    test_invalid_config_and_restart_are_fail_closed()
    test_xray_rejects_non_finite_and_invalid_parameters()
    test_forensics_rejects_unhashed_and_malformed_records()
    test_sidecar_stress_passthrough_and_fill_audit()
    test_sidecar_refuses_tampered_audit_and_rejected_inputs()
    test_sidecar_clock_authority_ignores_body_time()
    test_sidecar_malformed_routes_fail_closed_and_audit()
    test_sidecar_config_requires_snapshot_and_seed_returns_is_audited()
    test_synthetic_book_fills_and_momentum()
    test_paper_entry_exit_accounting()
    print("CORE HARDENING REGRESSIONS PASSED.")


if __name__ == "__main__":
    run_hardening_tests()
