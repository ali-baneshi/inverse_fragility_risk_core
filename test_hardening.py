"""Focused regression checks for the fail-closed input boundaries added in the audit."""

from __future__ import annotations

from dataclasses import replace

from risk_core import Position, RiskConfig, RiskCore, TradeIntent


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
    )
    assert core.sleeves["A"].in_canary is False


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


def run_hardening_tests() -> None:
    test_invalid_snapshots_fail_closed()
    test_invalid_and_duplicate_fills_fail_closed()
    test_slippage_is_side_aware()
    test_clock_skew_blocks_new_risk_but_not_exits()
    test_all_loosening_fields_are_timelocked()
    test_duplicate_sleeve_and_invalid_intent()
    test_invalid_config_and_restart_are_fail_closed()
    print("CORE HARDENING REGRESSIONS PASSED.")


if __name__ == "__main__":
    run_hardening_tests()
