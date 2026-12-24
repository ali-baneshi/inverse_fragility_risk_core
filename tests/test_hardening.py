"""Focused regression checks for the fail-closed input boundaries added in the audit."""

from __future__ import annotations

import hashlib
import http.client
import json
import subprocess
import sys
import threading
import tempfile
import time
import uuid
from contextlib import ExitStack
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from examples.adapter_example import GuardedExchange, _MockExchange
from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.hyperliquid_paper import (
    BookSnapshot,
    HyperliquidPublicClient,
    LocalMonotonicClock,
    MarketContext,
    PaperConfig,
    PaperBroker,
    PaperPosition,
    PaperSession,
    _apply_entry,
    _apply_exit,
    _last_mid,
    _seed_volatility,
    _snapshot,
    _stats,
    momentum_bps,
    run_paper_session,
    simulate_market_fill,
    simulate_market_fill_by_qty,
)
from inverse_fragility.market_stress import CryptoMarketTelemetry, compute_crypto_stress_mult
from examples.reference_bot import _position_return, _trend_exit_accounting, run_reference_bot
from inverse_fragility.risk_core import Position, RiskConfig, RiskCore, TradeIntent
from inverse_fragility.sidecar import MAX_BODY_BYTES, AuthConfig, SidecarEngine, make_handler
from inverse_fragility.xray import run_xray


def _fresh_core() -> RiskCore:
    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    core.on_snapshot(1000.0, 10000.0, [], {"BTC": 0.04})
    return core


def _test_close(core: RiskCore, *args: object, **kwargs: object):
    producer = "test-close"
    if producer not in core.close_streams:
        core.register_close_producer(producer, "synthetic test")
    sequence = core.close_streams[producer]["sequence"] + 1
    return core.on_fill(*args, **kwargs, close_producer=producer,
                        close_sequence=sequence, execution_id=f"test-{sequence}")


def _test_capital(core: RiskCore, strategy_id: str, amount: float, is_vault_sweep: bool = False):
    sequence = core.capital_flow_streams.get("test", {}).get("sequence", 0) + 1
    return core.record_capital_flow(strategy_id, amount, is_vault_sweep, "test", sequence,
                                    core.clock_high_water or 0.0)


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
        if not (core.recon_mismatch is True):
            raise AssertionError()
        if not (core.last_snapshot_ts is None):
            raise AssertionError()

    core = _fresh_core()
    try:
        core.on_snapshot(1001.0, 10000.0, [], {"BTC": float("nan")})
    except ValueError:
        pass
    else:
        raise AssertionError("NaN volatility observation was accepted")
    if not (core.recon_mismatch is True):
        raise AssertionError()

    core = _fresh_core()
    try:
        core.on_snapshot(1001.0, 10000.0, [], {"BTC": 0.04}, market_stress_mult=0.5)
    except ValueError:
        pass
    else:
        raise AssertionError("Stress multiplier below 1.0 was accepted")
    if not (core.recon_mismatch is True):
        raise AssertionError()


def test_invalid_and_duplicate_fills_fail_closed() -> None:
    core = _fresh_core()
    try:
        core.on_fill(None, "A", float("nan"), 0.0, 1001.0)
    except ValueError:
        pass
    else:
        raise AssertionError("NaN realized PnL was accepted")
    if not (core.sleeves["A"].equity == 10000.0):
        raise AssertionError()
    if not (core.recon_mismatch is True):
        raise AssertionError()

    core = _fresh_core()
    decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0), 1001.0)
    if not (decision.order_id is not None):
        raise AssertionError()
    core.on_fill(decision.order_id, "A", 100.0, 0.01, 1001.0,
                 is_close=False, counts_for_canary=False, filled_notional=1000.0)
    if not (core.sleeves["A"].equity == 10100.0):
        raise AssertionError()
    try:
        core.on_fill(decision.order_id, "A", 100.0, 0.01, 1001.0,
                     is_close=False, counts_for_canary=False, filled_notional=1000.0)
    except ValueError:
        pass
    else:
        raise AssertionError("Duplicate fill was accepted")
    if not (core.sleeves["A"].equity == 10100.0):
        raise AssertionError()
    if not (core.recon_mismatch is True):
        raise AssertionError()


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
        if is_close:
            core.register_close_producer("test-close", "synthetic test")
            close_identity = {"close_producer": "test-close", "close_sequence": 1, "execution_id": "test-1"}
            position_side = "short" if side == "long" else "long"
            position = Position("A", "BTC", "venue", "USDC", position_side, 100.0)
            core.on_snapshot(1000.0, 10000.0, [position], sleeve_unrealized_pnl={"A": 0.0})
            order_id = None
        else:
            close_identity = {}
            decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", side, 100.0), 1000.0)
            order_id = decision.order_id
            if not (order_id is not None):
                raise AssertionError()
        core.on_fill(
            order_id,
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
            released_unrealized_pnl=0.0 if is_close else None,
            filled_notional=100.0 * actual / 100.0 if not is_close else None,
            **close_identity,
        )
        if not (core.sleeves["A"].in_canary is expect_canary):
            raise AssertionError((label, actual))


def test_clock_skew_blocks_new_risk_but_not_exits() -> None:
    core = _fresh_core()
    core.on_snapshot(
        1001.0, 10000.0,
        [Position("A", "BTC", "venue", "USDC", "long", 100.0)],
        {"BTC": 0.04},
        sleeve_unrealized_pnl={"A": 0.0},
    )
    blocked = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 500.0)
    if not (blocked.action == "REJECT" and blocked.reason == "CLOCK_SKEW_DETECTED"):
        raise AssertionError()
    allowed = core.evaluate(
        TradeIntent("A", "BTC", "venue", "USDC", "short", 100.0, reduce_only=True), 500.0
    )
    if not (allowed.action == "ALLOW"):
        raise AssertionError()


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
        if not (status.startswith("TIMELOCKED_")):
            raise AssertionError((field, status))
        if not (getattr(core.cfg, field) == getattr(base, field)):
            raise AssertionError()

    tightened = replace(base, min_s_price=base.min_s_price + 1.0)
    if not (core.request_config_update(tightened, now=1002.0) == "APPLIED_IMMEDIATELY"):
        raise AssertionError()


def test_hedge_alpha_timelock_direction() -> None:
    # Lowering hedge_alpha grants more hedge credit and loosens risk limits.
    core = _fresh_core()
    base = core.cfg
    loosened = replace(base, hedge_alpha=0.0)
    status = core.request_config_update(loosened, now=1001.0)
    if not (status.startswith("TIMELOCKED_")):
        raise AssertionError()
    if not (core.cfg.hedge_alpha == base.hedge_alpha):
        raise AssertionError()

    # Raising hedge_alpha assumes a worse hedge and tightens immediately.
    core = _fresh_core()
    tightened = replace(core.cfg, hedge_alpha=1.0)
    if not (core.request_config_update(tightened, now=1001.0) == "APPLIED_IMMEDIATELY"):
        raise AssertionError()
    if not (core.cfg.hedge_alpha == 1.0):
        raise AssertionError()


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
    if not (core.pending_cfg is None):
        raise AssertionError()
    if not (core.cfg.min_s_price == base.min_s_price):
        raise AssertionError()

    try:
        _test_close(core, None, "A", 0.0, 0.0, 500.0)
    except ValueError:
        pass
    else:
        raise AssertionError("Backdated fill was accepted")
    if not (core.recon_mismatch is True):
        raise AssertionError()

    core = _fresh_core()
    try:
        core.on_snapshot(500.0, 10000.0, [], {"BTC": 0.04})
    except ValueError:
        pass
    else:
        raise AssertionError("Backdated snapshot was accepted")
    if not (core.recon_mismatch is True):
        raise AssertionError()
    if not (core.last_snapshot_ts == 1000.0):
        raise AssertionError()

    core = _fresh_core()
    blocked = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 500.0)
    if not (blocked.action == "REJECT" and blocked.reason == "CLOCK_SKEW_DETECTED"):
        raise AssertionError()

    # A far-future fill may advance ordering evidence, but it cannot unlock
    # the Canary time gate; only confirmed snapshots can.
    core = _fresh_core()
    position = Position("A", "BTC", "venue", "USDC", "long", 100.0)
    core.on_snapshot(1000.0, 10000.0, [position], sleeve_unrealized_pnl={"A": 0.0})
    sleeve = core.sleeves["A"]
    sleeve.in_canary = True
    sleeve.canary_entered_at = 1000.0
    sleeve.canary_trades = 15
    sleeve.canary_cum_ret = 0.0
    _test_close(core, None, "A", 1.0, 1.0, 10**9)
    if not (sleeve.in_canary is True):
        raise AssertionError()


def test_closing_fill_releases_mark_without_double_count() -> None:
    core = _fresh_core()
    position = Position("A", "BTC", "venue", "USDC", "long", 10000.0)
    core.on_snapshot(1001.0, 8500.0, [position], {"BTC": 0.04}, sleeve_unrealized_pnl={"A": -1500.0})
    if not (core.sleeves["A"].unrealized_pnl == -1500.0):
        raise AssertionError()
    if not (core.sleeves["A"].in_canary is False):
        raise AssertionError()

    _test_close(core, None, "A", realized_pnl=-1500.0, raw_return=-0.15, timestamp=1002.0)
    if not (core.sleeves["A"].equity == 8500.0):
        raise AssertionError()
    if not (core.sleeves["A"].unrealized_pnl == 0.0):
        raise AssertionError()
    if not (core.sleeves["A"].in_canary is False):
        raise AssertionError()
    if not (core.total_equity == 8500.0):
        raise AssertionError()


def test_multi_position_release_uses_explicit_leg_mark() -> None:
    positions = [
        Position("A", "BTC", "venue", "USDC", "long", 1000.0,
                 position_id="loss", unrealized_pnl=-50.0),
        Position("A", "ETH", "venue", "USDC", "long", 1000.0,
                 position_id="gain", unrealized_pnl=150.0),
    ]
    core = _fresh_core()
    core.on_snapshot(
        1001.0,
        10000.0,
        positions,
        {"BTC": 0.04, "ETH": 0.04},
        sleeve_unrealized_pnl={"A": 100.0},
    )
    _test_close(core,
        None,
        "A",
        realized_pnl=-50.0,
        raw_return=-0.01,
        timestamp=1002.0,
        is_close=True,
        counts_for_canary=True,
        released_unrealized_pnl=-50.0,
        position_id="loss",
    )
    if not (core.recon_mismatch is False):
        raise AssertionError()
    if not (abs(core.sleeves["A"].unrealized_pnl - 150.0) < 1e-9):
        raise AssertionError()

    core = _fresh_core()
    core.on_snapshot(
        1001.0,
        10000.0,
        [replace(position, position_id=None, unrealized_pnl=None) for position in positions],
        {"BTC": 0.04, "ETH": 0.04},
        sleeve_unrealized_pnl={"A": 0.0},
    )
    try:
        _test_close(core,
            None,
            "A",
            realized_pnl=-50.0,
            raw_return=-0.01,
            timestamp=1002.0,
            is_close=True,
            counts_for_canary=True,
            released_unrealized_pnl=-50.0,
        )
    except ValueError:
        pass
    else:
        raise AssertionError("Zero sleeve mark allowed an unprovable release")
    if not (core.recon_mismatch is True):
        raise AssertionError()

    core = _fresh_core()
    core.on_snapshot(
        1001.0,
        10000.0,
        positions,
        {"BTC": 0.04, "ETH": 0.04},
        sleeve_unrealized_pnl={"A": 100.0},
    )
    try:
        _test_close(core, None, "A", -50.0, -0.01, 1002.0)
    except ValueError:
        pass
    else:
        raise AssertionError("Multi-position close omitted an explicit unrealized release")
    if not (core.recon_mismatch is True):
        raise AssertionError()

    core = _fresh_core()
    try:
        core.on_fill(
            None,
            "A",
            0.0,
            0.0,
            1001.0,
            is_close=False,
            counts_for_canary=False,
            released_unrealized_pnl=-10.0,
        )
    except ValueError:
        pass
    else:
        raise AssertionError("Opening fill released unrealized PnL")
    if not (core.recon_mismatch is True):
        raise AssertionError()


def test_canary_slippage_shock_restarts_probation() -> None:
    core = _fresh_core()
    sleeve = core.sleeves["A"]
    sleeve.in_canary = True
    sleeve.canary_cum_ret = 0.20
    sleeve.canary_trades = 7
    sleeve.canary_entered_at = 900.0
    decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 1001.0)
    if not (decision.order_id is not None):
        raise AssertionError()
    core.on_fill(
        decision.order_id,
        "A",
        0.0,
        0.0,
        1001.0,
        expected_price=100.0,
        actual_price=103.0,
        asset="BTC",
        side="long",
        is_close=False,
        counts_for_canary=False,
        filled_notional=decision.approved_notional * 1.03,
    )
    if not (sleeve.in_canary is True):
        raise AssertionError()
    if not (sleeve.canary_cum_ret == 0.0):
        raise AssertionError()
    if not (sleeve.canary_trades == 0):
        raise AssertionError()
    # Entering Canary is never backdated to a stale snapshot heartbeat: the
    # fill timestamp (1001.0) is the later of heartbeat and fill time.
    if not (sleeve.canary_entered_at == 1001.0):
        raise AssertionError()


def test_floor_breach_is_checked_on_partial_fills_and_empty_snapshot_marks() -> None:
    core = _fresh_core()
    position = Position("A", "BTC", "venue", "USDC", "long", 100.0)
    core.on_snapshot(1000.0, 10000.0, [position], sleeve_unrealized_pnl={"A": 0.0})
    sleeve = core.sleeves["A"]
    sleeve.equity = 8100.0
    sleeve.floor = 8000.0
    _test_close(core,
        None,
        "A",
        realized_pnl=-50.0,
        raw_return=-0.01,
        timestamp=1001.0,
        is_close=True,
        counts_for_canary=False,
        released_unrealized_pnl=0.0,
    )
    if not (sleeve.in_canary is True):
        raise AssertionError()

    core = _fresh_core()
    sleeve = core.sleeves["A"]
    sleeve.equity = 8100.0
    sleeve.floor = 8000.0
    core.on_snapshot(1001.0, 8100.0, [], None, None, 1.0)
    if not (sleeve.in_canary is True):
        raise AssertionError()


def test_canary_unlock_respects_stricter_initial_floor() -> None:
    core = RiskCore(
        RiskConfig(
            min_s_price=10.0,
            max_s_struct=0.30,
            vol_floor=0.04,
            initial_floor_ratio=0.92,
            canary_unlock_ret=0.0,
            canary_unlock_trades=0,
            canary_unlock_sec=0.0,
        )
    )
    core.register_sleeve("A", 10000.0)
    position = Position("A", "BTC", "venue", "USDC", "long", 100.0)
    core.on_snapshot(1000.0, 10000.0, [position], {"BTC": 0.04}, sleeve_unrealized_pnl={"A": 0.0})
    sleeve = core.sleeves["A"]
    sleeve.in_canary = True
    sleeve.canary_entered_at = 1000.0
    _test_close(core, None, "A", 0.0, 0.0, 1001.0)
    if not (sleeve.in_canary is False):
        raise AssertionError()
    if not (abs(sleeve.floor - 9200.0) < 1e-9):
        raise AssertionError()


def test_exact_price_capacity_and_huge_desired_notional() -> None:
    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=1.0, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    core.on_snapshot(1000.0, 10000.0, [], {"BTC": 0.04, "ETH": 0.04})
    intent = TradeIntent("A", "BTC", "venue", "USDC", "long", 1e14)
    positions = [
        Position("A", "BTC", "venue", "USDC", "long", 1000.0),
        Position("A", "ETH", "venue", "USDC", "short", 2000.0),
    ]
    if not (abs(core._available_price_notional(intent, positions, 2000.0) - 3500.0) < 1e-9):
        raise AssertionError()
    if not (abs(core._available_price_notional(intent, [], 2000.0) - 5000.0) < 1e-9):
        raise AssertionError()
    # Adding to the smaller side while the cushion sits between the two
    # piecewise regimes: own=40, opposite=80, M=95.  The hedged regime caps
    # the added dollar-vol at (95-80-0.25*40)/0.25 = 20, i.e. $500 notional.
    if not (abs(core._available_price_notional(intent, positions, 950.0) - 500.0) < 1e-9):
        raise AssertionError()
    # At the regime boundary (M=(1+alpha)*opposite=100) both formulas agree.
    if not (abs(core._available_price_notional(intent, positions, 1000.0) - 1000.0) < 1e-9):
        raise AssertionError()
    # Past the boundary the unhedged marginal cost applies.
    if not (abs(core._available_price_notional(intent, positions, 1100.0) - 1250.0) < 1e-9):
        raise AssertionError()

    decision = core.evaluate(intent, 1001.0)
    if not (decision.action == "RESIZE"):
        raise AssertionError()
    if not (abs(decision.approved_notional - 5000.0) < 1e-9):
        raise AssertionError()
    if not (decision.order_id is not None):
        raise AssertionError()


def test_sub_cent_approval_is_rejected_without_reservation() -> None:
    core = RiskCore(
        RiskConfig(min_s_price=10.0, max_s_struct=1.0, vol_floor=0.04, canary_ratio=0.00001)
    )
    core.register_sleeve("A", 100.0)
    core.on_snapshot(1000.0, 100.0, [], {"BTC": 0.04})
    core.sleeves["A"].in_canary = True
    decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 1001.0)
    if not (decision.action == "REJECT"):
        raise AssertionError()
    if not (decision.reason == "BELOW_MINIMUM_NOTIONAL"):
        raise AssertionError()
    if not (decision.order_id is None):
        raise AssertionError()
    if not (core.in_flight == {}):
        raise AssertionError()


def test_non_positive_ledger_reconciles_against_confirmed_equity() -> None:
    core = _fresh_core()
    core.sleeves["A"].equity = 1000.0
    core.on_snapshot(
        1001.0,
        5000.0,
        [Position("A", "BTC", "venue", "USDC", "long", 1000.0)],
        {"BTC": 0.04},
        sleeve_unrealized_pnl={"A": -1200.0},
    )
    if not (core.recon_mismatch is True):
        raise AssertionError()


def test_clock_high_water_survives_restart() -> None:
    core = _fresh_core()
    status = core.request_config_update(replace(core.cfg, min_s_price=9.0), now=1001.0)
    if not (status.startswith("TIMELOCKED_")):
        raise AssertionError()
    reborn = RiskCore.load_state(core.dump_state())
    if not (reborn.clock_high_water == 1001.0):
        raise AssertionError()
    if not (reborn.last_snapshot_ts is None):
        raise AssertionError()
    decision = reborn.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 1000.0)
    if not (decision.reason == "CLOCK_SKEW_DETECTED"):
        raise AssertionError()
    try:
        reborn.request_config_update(replace(reborn.cfg, min_s_price=8.0), now=1000.0)
    except ValueError:
        pass
    else:
        raise AssertionError("Restart allowed a backdated config update")


def test_capital_flow_rebases_zero_equity_and_scales_vault_hwm() -> None:
    core = _fresh_core()
    sleeve = core.sleeves["A"]
    _test_capital(core, "A", 1000.0)
    if not (sleeve.vault_hwm == 11000.0):
        raise AssertionError()
    _test_capital(core, "A", -1000.0)
    if not (abs(sleeve.vault_hwm - 10000.0) < 1e-9):
        raise AssertionError()

    sleeve.equity = 0.0
    sleeve.ema_equity = 0.0
    sleeve.floor = 8000.0
    sleeve.vault_hwm = 0.0
    _test_capital(core, "A", 1000.0)
    if not (sleeve.equity == 1000.0):
        raise AssertionError()
    if not (sleeve.floor == 8000.0):
        raise AssertionError()
    if not (sleeve.ema_equity == 0.0):
        raise AssertionError()
    if not (sleeve.vault_hwm == 1000.0):
        raise AssertionError()


def test_canary_reject_leaves_no_in_flight() -> None:
    core = _fresh_core()
    core.sleeves["A"].in_canary = True
    core.sleeves["A"].equity = 0.0
    decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 1001.0)
    if not (decision.action == "REJECT"):
        raise AssertionError()
    if not (decision.order_id is None):
        raise AssertionError()
    if not (core.in_flight == {}):
        raise AssertionError()


def test_opening_fill_does_not_count_for_canary() -> None:
    core = _fresh_core()
    sleeve = core.sleeves["A"]
    sleeve.in_canary = True
    sleeve.canary_entered_at = 1000.0
    sleeve.ema_equity = 10000.0

    decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 1001.0)
    if not (decision.order_id is not None):
        raise AssertionError()
    core.on_fill(
        decision.order_id, "A", realized_pnl=-5.0, raw_return=0.0, timestamp=1001.0,
        is_close=False, counts_for_canary=False, filled_notional=100.0,
    )
    if not (sleeve.canary_trades == 0):
        raise AssertionError()
    if not (sleeve.canary_cum_ret == 0.0):
        raise AssertionError()
    if not (sleeve.ema_equity == 10000.0):
        raise AssertionError()
    if not (sleeve.equity == 9995.0):
        raise AssertionError()

    _test_close(core,
        None, "A", realized_pnl=1.0, raw_return=0.01, timestamp=1002.0,
        is_close=True, counts_for_canary=True,
    )
    if not (sleeve.canary_trades == 1):
        raise AssertionError()
    if not (abs(sleeve.canary_cum_ret - 0.01) < 1e-12):
        raise AssertionError()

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
            _test_capital(core, strategy_id, delta)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid capital flow accepted: {strategy_id}, {delta}")
    if not (core.sleeves["A"].equity == 10000.0):
        raise AssertionError()

    _test_capital(core, "A", 1000.0)
    if not (core.sleeves["A"].equity == 11000.0):
        raise AssertionError()
    _test_capital(core, "A", -1000.0, is_vault_sweep=True)
    if not (core.sleeves["A"].equity == 10000.0):
        raise AssertionError()


def test_observe_returns_does_not_renew_lease() -> None:
    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    core.observe_returns("BTC", [0.01, 0.02, 0.05])
    if not (core.last_snapshot_ts is None):
        raise AssertionError()
    decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 1000.0)
    if not (decision.action == "REJECT" and decision.reason == "STALE_TELEMETRY_LEASE_EXPIRED"):
        raise AssertionError()
    if not (core.vols["BTC"].sigma_fast > 0.0):
        raise AssertionError()

    try:
        core.request_config_update(core.cfg, now=1000.0)
    except ValueError:
        pass
    else:
        raise AssertionError("Config update was accepted without a snapshot clock")

    try:
        core.observe_returns("BTC", [])
    except ValueError:
        pass
    else:
        raise AssertionError("Empty returns were accepted")

    for bad_id in (None, 123, ""):
        try:
            core.on_cancel(bad_id)  # type: ignore[arg-type]
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid order id was accepted: {bad_id!r}")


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
    if not (core.sleeves["A"].in_canary is True):
        raise AssertionError()
    if not (core.sleeves["A"].floor == 9000.0):
        raise AssertionError()

    bad = TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0, reduce_only="false")  # type: ignore[arg-type]
    decision = core.evaluate(bad, 1001.0)
    if not (decision.action == "REJECT" and decision.reason == "INVALID_INTENT_INPUT"):
        raise AssertionError()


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
    if not (decision.action == "REJECT" and decision.reason == "STALE_TELEMETRY_LEASE_EXPIRED"):
        raise AssertionError()


def test_xray_rejects_non_finite_and_invalid_parameters() -> None:
    for returns, ruin_dd, trials in (
        ([0.01, 0.02, float("nan"), 0.03, 0.04], 0.25, 1),
        ([0.01, 0.02, 0.03, 0.04, 0.05], 0.0, 1),
        ([0.01, 0.02, 0.03, 0.04, 0.05], 0.25, 0),
        ([1e308] * 4 + [-0.1], 0.25, 1),
        ([1e100] * 5, 0.25, 1),
    ):
        try:
            run_xray("invalid", returns, ruin_dd=ruin_dd, num_trials=trials)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid X-Ray input was accepted")


def test_market_stress_rejects_non_finite_and_invalid_bounds() -> None:
    telemetry = CryptoMarketTelemetry(1.0, 0.2, 2.0, 0.10)
    if not (1.0 <= compute_crypto_stress_mult(telemetry) <= 3.0):
        raise AssertionError()
    for bad in (
        CryptoMarketTelemetry(float("nan"), 0.2, 2.0, 0.10),
        CryptoMarketTelemetry(1.0, float("inf"), 2.0, 0.10),
        CryptoMarketTelemetry(1.0, 0.2, float("nan"), 0.10),
        CryptoMarketTelemetry(1.0, 0.2, 2.0, float("inf")),
    ):
        try:
            compute_crypto_stress_mult(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid telemetry was accepted: {bad}")
    for bad_max in (0.99, float("nan"), True):
        try:
            compute_crypto_stress_mult(telemetry, bad_max)  # type: ignore[arg-type]
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid max_mult was accepted: {bad_max!r}")
    for bad in (
        CryptoMarketTelemetry(-1.0, 0.2, 2.0, 0.10),
        CryptoMarketTelemetry(1.0, -0.2, 2.0, 0.10),
        CryptoMarketTelemetry(1.0, 0.2, 0.0, 0.10),
        CryptoMarketTelemetry(1.0, 0.2, -1.0, 0.10),
        CryptoMarketTelemetry(1.0, 0.2, 2.0, -0.10),
    ):
        try:
            compute_crypto_stress_mult(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Negative telemetry was accepted: {bad}")


def test_adapter_rejects_invalid_expected_price_without_reservation() -> None:
    core = _fresh_core()
    exchange = _MockExchange(equity=10000.0)
    guarded = GuardedExchange(exchange, core, strategy_id="A", venue="venue", collateral="USDC")
    for bad_price in (0.0, -1.0, float("nan"), float("inf"), True, "100"):
        try:
            guarded.create_order(
                "BTC", "long", desired_notional=100.0, expected_price=bad_price, now=1001.0
            )
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid expected price was accepted: {bad_price!r}")
        if not (core.in_flight == {}):
            raise AssertionError()


def test_forensics_rejects_unhashed_and_malformed_records() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0})
        with open(audit_path, "a", encoding="utf-8") as f:
            f.write('{"event":"fill","realized_pnl":999}\n')
        report = analyze_audit_log(audit_path)
        if not (report.chain_valid is False):
            raise AssertionError()
        if not (report.tamper_line == 2):
            raise AssertionError()

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0})
        with open(audit_path, "a", encoding="utf-8") as f:
            f.write("not-json\n")
        report = analyze_audit_log(audit_path)
        if not (report.chain_valid is False):
            raise AssertionError()
        if not (report.tamper_line == 2):
            raise AssertionError()

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        state_payload = json.loads(RiskCore().dump_state())
        state_hash = hashlib.sha256(json.dumps(
            state_payload, sort_keys=True, ensure_ascii=False, allow_nan=False
        ).encode("utf-8")).hexdigest()
        records = [
            {
                "ts": 1.0,
                "event": "evaluate",
                "intent": {"desired_notional": "not-a-number", "reduce_only": False},
                "decision": {"action": "ALLOW", "reason": "TEST", "approved_notional": "bad"},
            },
            {
                "ts": 2.0,
                "event": "fill",
                "realized_pnl": "bad",
                "state_hash": state_hash,
            },
        ]
        previous = "0" * 64
        with open(audit_path, "w", encoding="utf-8") as handle:
            for record in records:
                body = {**record, "prev_hash": previous}
                digest = hashlib.sha256(
                    json.dumps(
                        body, sort_keys=True, ensure_ascii=False, allow_nan=False
                    ).encode("utf-8")
                ).hexdigest()
                body["hash"] = digest
                handle.write(
                    json.dumps(body, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
                )
                previous = digest
        report = analyze_audit_log(audit_path)
        if not (report.chain_valid is True):
            raise AssertionError()
        if not (report.total_evaluations == 1):
            raise AssertionError()
        if not (report.total_desired_notional == 0.0):
            raise AssertionError()
        if not (report.realized_pnl_total == 0.0):
            raise AssertionError()
        # The hardened startup integrity model requires a pre-existing audit
        # log to be paired with a matching state checkpoint; otherwise the
        # engine fails closed (AUDIT_STATE_MISSING).  Provide the checkpoint so
        # this test still proves the sidecar can append to a hash-valid log
        # that also contains malformed (but correctly hashed) records.
        state_payload["_sidecar"] = {
            "schema_version": 1,
            "last_audit_hash": report.head_hash,
        }
        (Path(tmp) / "state.json").write_text(
            json.dumps(state_payload), encoding="utf-8"
        )
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
        code, _ = engine.handle(
            "/register_sleeve", {"strategy_id": "A", "equity": 1000.0}, now=1000.0
        )
        if not (code == 200):
            raise AssertionError()


def test_sidecar_stress_passthrough_and_fill_audit() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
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
        if not (code == 200):
            raise AssertionError()
        if not (engine.core.market_stress_mult == 2.0):
            raise AssertionError()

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
        if not (code == 200 and decision["order_id"]):
            raise AssertionError()
        code, _ = engine.handle(
            "/fill",
            {
                "order_id": decision["order_id"],
                "filled_notional": decision["approved_notional"] * 1.001,
                "strategy_id": "A",
                "realized_pnl": -0.5,
                "raw_return": 0.0,
                "expected_price": 100.0,
                "actual_price": 100.1,
                "asset": "BTC",
                "side": "long",
                "is_close": False,
                "counts_for_canary": False,
            },
            now=1002.0,
        )
        if not (code == 200):
            raise AssertionError()
        records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        snapshot = next(rec for rec in records if rec["event"] == "snapshot")
        fill = next(rec for rec in records if rec["event"] == "fill")
        if not (snapshot["market_stress_mult"] == 2.0):
            raise AssertionError()
        if not (fill["order_id"] == decision["order_id"]):
            raise AssertionError()
        if not (fill["side"] == "long"):
            raise AssertionError()
        if not (fill["is_close"] is False):
            raise AssertionError()
        if not (fill["counts_for_canary"] is False):
            raise AssertionError()
        if not (fill["expected_price"] == 100.0):
            raise AssertionError()
        if not (fill["actual_price"] == 100.1):
            raise AssertionError()
        if not (analyze_audit_log(audit_path).chain_valid is True):
            raise AssertionError()


def test_sidecar_refuses_tampered_audit_and_rejected_inputs() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        state_path = Path(tmp) / "state.json"
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(state_path, audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0})
        code, _ = engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 9000.0})
        if not (code == 400):
            raise AssertionError("Sidecar accepted duplicate sleeve registration")

        code, _ = engine.handle(
            "/fill",
            {
                "strategy_id": "A",
                "realized_pnl": float("nan"),
                "raw_return": 0.0,
            },
        )
        if not (code == 400):
            raise AssertionError("Sidecar accepted a NaN fill")
        records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        if not (any(rec["event"] == "fill_rejected" for rec in records)):
            raise AssertionError()

        audit_path.write_text(
            audit_path.read_text(encoding="utf-8").replace("10000.0", "9000.0"),
            encoding="utf-8",
        )
        engine.close()
        try:
            SidecarEngine(state_path, audit_path)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Sidecar appended to a tampered audit log")


def test_sidecar_clock_authority_ignores_body_time() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1000.0)

        code, result = engine.handle(
            "/config",
            {"updates": {"min_s_price": 5.0}, "now": 0.0},
            now=1001.0,
        )
        if not (code == 400 and "now" in result["error"]):
            raise AssertionError()
        code, result = engine.handle("/config", {"updates": {"min_s_price": 5.0}}, now=1001.0)
        if not (code == 200):
            raise AssertionError()
        if not (result["status"].startswith("TIMELOCKED_")):
            raise AssertionError()
        if not (engine.core.cfg.min_s_price == 10.0):
            raise AssertionError()
        if not (engine.core.pending_cfg_activates_at == 1001.0 + engine.core.cfg.config_timelock_sec):
            raise AssertionError()

        code, _ = engine.handle(
            "/snapshot",
            {"total_equity": 10000.0, "positions": [], "timestamp": 0.0},
            now=1002.0,
        )
        if not (code == 400 and engine.core.fault_halted):
            raise AssertionError()
        if not (engine.core.last_snapshot_ts == 1000.0):
            raise AssertionError()


def test_sidecar_malformed_routes_fail_closed_and_audit() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1001.0)
        equity_before = engine.core.sleeves["A"].equity

        code, _ = engine.handle(
            "/snapshot", {"total_equity": 10000.0, "positions": "not-a-list"}, now=1002.0
        )
        if not (code == 400):
            raise AssertionError()
        if not (engine.core.recon_mismatch is True):
            raise AssertionError()
        if not (engine.core.last_snapshot_ts == 1001.0):
            raise AssertionError()

        code, _ = engine.handle(
            "/fill", {"strategy_id": "A", "raw_return": 0.0}, now=1003.0
        )
        if not (code == 400):
            raise AssertionError()
        if not (engine.core.sleeves["A"].equity == equity_before):
            raise AssertionError()

        for body in (
            {"strategy_id": "A", "delta_amount": float("nan")},
            {"strategy_id": "missing", "delta_amount": 100.0},
            {"strategy_id": "A", "delta_amount": -20000.0},
        ):
            code, _ = engine.handle("/capital_flow", {**body, "capital_flow_producer": "test",
                                                       "capital_flow_sequence": 1}, now=1004.0)
            if not (code == 400):
                raise AssertionError()
        if not (engine.core.sleeves["A"].equity == equity_before):
            raise AssertionError()

        code, _ = engine.reject_malformed("/fill", "invalid JSON body")
        if not (code == 400):
            raise AssertionError()

        code, _ = engine.handle("/config", {"updates": {"unknown_field": 1}}, now=1005.0)
        if not (code == 400):
            raise AssertionError()

        records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        events = [record["event"] for record in records]
        if not ("snapshot_rejected" in events):
            raise AssertionError()
        if not (events.count("fill_rejected") == 2):
            raise AssertionError()
        if not (events.count("capital_flow_rejected") == 3):
            raise AssertionError()
        if not ("config_rejected" in events):
            raise AssertionError()
        if not (analyze_audit_log(audit_path).chain_valid is True):
            raise AssertionError()


def test_sidecar_rejects_boolean_numeric_payloads() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
        code, _ = engine.handle("/register_sleeve", {"strategy_id": "A", "equity": True}, now=999.0)
        if not (code == 400):
            raise AssertionError()
        code, _ = engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
        if not (code == 200):
            raise AssertionError()
        code, _ = engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1000.0)
        if not (code == 200):
            raise AssertionError()
        code, _ = engine.handle("/snapshot", {"total_equity": True, "positions": []}, now=1000.5)
        if not (code == 400):
            raise AssertionError()
        code, _ = engine.handle("/capital_flow", {"strategy_id": "A", "delta_amount": True,
                                                  "capital_flow_producer": "test",
                                                  "capital_flow_sequence": 1}, now=1001.0)
        if not (code == 400):
            raise AssertionError()
        code, _ = engine.handle(
            "/fill", {"strategy_id": "A", "realized_pnl": True, "raw_return": 0.0}, now=1001.0
        )
        if not (code == 400):
            raise AssertionError()
        events = [json.loads(line)["event"] for line in audit_path.read_text().splitlines()]
        if not ("register_sleeve_rejected" in events):
            raise AssertionError()
        if not ("snapshot_rejected" in events):
            raise AssertionError()
        if not ("capital_flow_rejected" in events):
            raise AssertionError()
        if not ("fill_rejected" in events):
            raise AssertionError()
        if not (analyze_audit_log(audit_path).chain_valid is True):
            raise AssertionError()


def test_sidecar_config_requires_snapshot_and_seed_returns_is_audited() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)

        code, _ = engine.handle("/config", {"updates": {"min_s_price": 5.0}}, now=1001.0)
        if not (code == 400):
            raise AssertionError()
        if not (engine.core.pending_cfg is None):
            raise AssertionError()

        code, result = engine.handle(
            "/seed_returns", {"asset": "BTC", "returns": [0.01, 0.02, 0.05]}, now=1002.0
        )
        if not (code == 200):
            raise AssertionError()
        if not (engine.core.last_snapshot_ts is None):
            raise AssertionError()
        if not (result["sigma_fast"] > 0.0):
            raise AssertionError()
        records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        if not (any(record["event"] == "seed_returns" for record in records)):
            raise AssertionError()
        if not (any(record["event"] == "config_rejected" for record in records)):
            raise AssertionError()
        if not (analyze_audit_log(audit_path).chain_valid is True):
            raise AssertionError()


def test_sidecar_http_boundaries_fail_closed_without_bricking_forensics() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        state_path = Path(tmp) / "state.json"
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(state_path, audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1001.0)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(engine))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address

        def request(
            method: str,
            path: str,
            body: object = None,
            headers: dict[str, str] | None = None,
        ) -> tuple[int, dict]:
            connection = http.client.HTTPConnection(host, port, timeout=3.0)
            connection.putrequest(method, path, skip_accept_encoding=True)
            raw: bytes | None = None
            if body is not None:
                raw = json.dumps(body, allow_nan=True).encode("utf-8")
                connection.putheader("Content-Type", "application/json")
                connection.putheader("Content-Length", str(len(raw)))
            for key, value in (headers or {}).items():
                connection.putheader(key, value)
            connection.endheaders()
            if raw is not None:
                connection.send(raw)
            response = connection.getresponse()
            payload = response.read()
            status = response.status
            connection.close()
            return status, json.loads(payload or b"{}")

        try:
            if not (request("GET", "/health")[0] == 200):
                raise AssertionError()
            if not (request("GET", "/snapshot")[0] == 405):
                raise AssertionError()
            if not (request("GET", "/fill")[0] == 405):
                raise AssertionError()
            if not (engine.core.recon_mismatch is False):
                raise AssertionError()
            if not (request("POST", "/health", {})[0] == 405):
                raise AssertionError()

            bad_roots = {
                "intent": {
                    "strategy_id": "A",
                    "asset": "ETH",
                    "venue": "venue",
                    "collateral": "USDC",
                    "side": "long",
                    "desired_notional": 100.0,
                    "risk_roots": "ETH",
                }
            }
            if not (request("POST", "/evaluate", bad_roots)[0] == 400):
                raise AssertionError()
            bad_number = {
                "intent": {
                    "strategy_id": "A",
                    "asset": "BTC",
                    "venue": "venue",
                    "collateral": "USDC",
                    "side": "long",
                    "desired_notional": "not_a_number",
                }
            }
            if not (request("POST", "/evaluate", bad_number)[0] == 400):
                raise AssertionError()
            # Literal non-finite JSON tokens (not the string "NaN"): the server
            # must reject them and still leave a forensics-clean audit log.
            literal_nan = {
                "intent": {
                    "strategy_id": "A",
                    "asset": "BTC",
                    "venue": "venue",
                    "collateral": "USDC",
                    "side": "long",
                    "desired_notional": float("nan"),
                }
            }
            literal_inf = {
                "intent": {
                    "strategy_id": "A",
                    "asset": "BTC",
                    "venue": "venue",
                    "collateral": "USDC",
                    "side": "long",
                    "desired_notional": float("inf"),
                }
            }
            if not (request("POST", "/evaluate", literal_nan)[0] == 400):
                raise AssertionError()
            if not (request("POST", "/evaluate", literal_inf)[0] == 400):
                raise AssertionError()

            if not (request("POST", "/seed_returns", {"asset": "BTC", "returns": []})[0] == 400):
                raise AssertionError()
            for bad_id in (None, 123, ""):
                if not (request("POST", "/cancel", {"order_id": bad_id})[0] == 400):
                    raise AssertionError()

            if not (request("POST", "/snapshot", headers={"Content-Length": "abc"})[0] == 400):
                raise AssertionError()
            if not (request("POST", "/snapshot", headers={"Content-Length": "-1"})[0] == 400):
                raise AssertionError()
            if not (request(
                    "POST",
                    "/snapshot",
                    headers={"Content-Length": str(MAX_BODY_BYTES + 1)},
                )[0]
                == 413):
                raise AssertionError()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)

        report = analyze_audit_log(audit_path)
        if not (report.chain_valid is True):
            raise AssertionError()
        if not (report.rejected_events >= 7):
            raise AssertionError()
        if not (engine.core.recon_mismatch is True):
            raise AssertionError()
        if not (engine.core.fault_halted is True):
            raise AssertionError()
        engine.close()
        with SidecarEngine(state_path, audit_path) as reopened:
            if not (reopened.core.recon_mismatch is True):
                raise AssertionError()
            if not (reopened.core.fault_halted is True):
                raise AssertionError()


def test_synthetic_book_fills_and_momentum() -> None:
    fill = simulate_market_fill([(100.0, 1.0), (101.0, 1.0)], "long", 250.0)
    if not (fill.filled is True):
        raise AssertionError()
    if not (fill.partial is True):
        raise AssertionError()
    # Displayed depth is only 100 + 101 = 201 notional, so a 250 request is partial.
    if not (abs(fill.qty - (1.0 + 1.0)) < 1e-12):
        raise AssertionError()
    if not (abs(fill.price - 201.0 / fill.qty) < 1e-12):
        raise AssertionError()
    if not (abs(fill.notional - 201.0) < 1e-12):
        raise AssertionError()
    if not (simulate_market_fill([], "long", 100.0).filled is False):
        raise AssertionError()
    by_qty = simulate_market_fill_by_qty([(100.0, 0.5), (101.0, 1.0)], "long", 1.2)
    if not (by_qty.filled is True and by_qty.partial is False):
        raise AssertionError()
    if not (abs(by_qty.qty - 1.2) < 1e-12):
        raise AssertionError()
    if not (abs(by_qty.price - (0.5 * 100.0 + 0.7 * 101.0) / 1.2) < 1e-12):
        raise AssertionError()
    if not (by_qty.levels_consumed == 2):
        raise AssertionError()
    if not (simulate_market_fill_by_qty([], "long", 1.0).filled is False):
        raise AssertionError()
    if not (abs(momentum_bps([(0.0, 100.0), (10.0, 100.5), (20.0, 101.0)], 10.0) - 49.7512) < 1e-3):
        raise AssertionError()
    if not (momentum_bps([(0.0, 100.0)], 10.0) is None):
        raise AssertionError()


def test_paper_entry_exit_accounting() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        state_path = Path(tmp) / "state.json"
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(state_path, audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
        engine.handle(
            "/snapshot",
            {
                "total_equity": 10000.0,
                "positions": [],
                "asset_daily_returns": {"BTC": 0.04},
                "market_stress_mult": 1.0,
            },
            now=1000.0,
        )
        broker = PaperBroker(cash=10000.0)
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
            now=1001.0,
        )[1]
        position = _apply_entry(
            engine, broker, entry_book, decision, "long", 100.05, "BTC", "A", 0.0005, 1.0, 5
        )
        if not (position is not None):
            raise AssertionError()
        if not (broker.position is position):
            raise AssertionError()
        if not (position.entry_price == 100.1):
            raise AssertionError()
        if not (abs(position.initial_fee - position.initial_notional * 0.0005) < 1e-12):
            raise AssertionError()
        if not (position.entry_levels_consumed == 1):
            raise AssertionError()
        if not (abs(broker.cash - engine.core.sleeves["A"].equity) < 1e-9):
            raise AssertionError()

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
        remaining, trade, fill_info = _apply_test_exit(
            engine, broker, exit_book, 101.05, "BTC", "A", 0.0005, "TEST", 1.0
        )
        if not (remaining is None):
            raise AssertionError()
        if not (broker.position is None):
            raise AssertionError()
        if not (trade is not None):
            raise AssertionError()
        if not (fill_info is not None and fill_info["levels_consumed"] == 1):
            raise AssertionError()
        if not (trade["gross_pnl"] > 0.0):
            raise AssertionError()
        if not (trade["fees"] > 0.0):
            raise AssertionError()
        if not (trade["exit_fill_count"] == 1):
            raise AssertionError()
        if not (trade["partial_exit_fill_count"] == 0):
            raise AssertionError()
        if not (trade["entry_levels_consumed"] == 1):
            raise AssertionError()
        if not (trade["exit_levels_consumed"] == 1):
            raise AssertionError()
        if not (abs(broker.cash - engine.core.sleeves["A"].equity) < 1e-9):
            raise AssertionError()
        records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        exit_fill = [rec for rec in records if rec["event"] == "fill"][-1]
        if not (abs(exit_fill["raw_return"] - trade["net_pnl"] / position.initial_notional) < 1e-9):
            raise AssertionError()
        if not (analyze_audit_log(audit_path).chain_valid is True):
            raise AssertionError()


def _paper_book(
    received_at: float,
    bid: float,
    ask: float,
    bids: tuple,
    asks: tuple,
) -> BookSnapshot:
    return BookSnapshot(
        coin="BTC",
        exchange_time_ms=int(received_at * 1000),
        received_at=received_at,
        bid=bid,
        ask=ask,
        mid=(bid + ask) / 2.0,
        spread_bps=(ask - bid) / ((bid + ask) / 2.0) * 10_000.0,
        bids=bids,
        asks=asks,
        latency_ms=1.0,
    )


def _paper_engine(tmp: str, resources: ExitStack) -> tuple[SidecarEngine, PaperBroker]:
    engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"))
    engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
    engine.handle(
        "/snapshot",
        {"total_equity": 10000.0, "positions": [], "asset_daily_returns": {"BTC": 0.04}},
        now=1000.0,
    )
    return engine, PaperBroker(cash=10000.0)


def _apply_test_exit(engine: SidecarEngine, broker: PaperBroker, book: BookSnapshot, *args: object):
    producer = "test-close"
    if producer not in engine.core.close_streams:
        code, payload = engine.handle(
            "/register_close_producer", {"producer": producer, "reason": "synthetic test"}, now=book.received_at
        )
        if not (code == 200):
            raise AssertionError(payload)
    sequence = engine.core.close_streams[producer]["sequence"] + 1
    return _apply_exit(engine, broker, book, *args, close_producer=producer,
                       close_sequence=sequence, execution_id=f"test-{sequence}")


def _open_short(engine: SidecarEngine, broker: PaperBroker, book: BookSnapshot) -> None:
    decision = engine.handle(
        "/evaluate",
        {
            "intent": {
                "strategy_id": "A",
                "asset": "BTC",
                "venue": "hyperliquid",
                "collateral": "USDC",
                "side": "short",
                "desired_notional": 1000.0,
                "horizon_days": 1.0,
            }
        },
        now=book.received_at,
    )[1]
    if not (decision["action"] in ("ALLOW", "RESIZE", "CANARY")):
        raise AssertionError()
    position = _apply_entry(
        engine, broker, book, decision, "short", book.mid, "BTC", "A", 0.0005, 1.0, 5
    )
    if not (position is not None and abs(position.qty - 10.0) < 1e-12):
        raise AssertionError()


def test_paper_short_exit_uses_target_quantity_without_dust() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        engine, broker = _paper_engine(tmp, resources)
        entry_book = _paper_book(1001.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        _open_short(engine, broker, entry_book)

        # A higher-priced, multi-level ask book.  Sizing by best-level notional
        # would leave residual short dust; sizing by target quantity must not.
        exit_book = _paper_book(
            1002.0, 101.0, 101.1, ((101.0, 10.0),), ((101.0, 4.0), (102.0, 10.0))
        )
        remaining, trade, fill_info = _apply_test_exit(
            engine, broker, exit_book, exit_book.mid, "BTC", "A", 0.0005, "TEST", 1.0
        )
        if not (remaining is None):
            raise AssertionError()
        if not (broker.position is None):
            raise AssertionError()
        if not (trade is not None):
            raise AssertionError()
        if not (fill_info is not None):
            raise AssertionError()
        if not (abs(fill_info["filled_qty"] - 10.0) < 1e-12):
            raise AssertionError()
        if not (fill_info["levels_consumed"] == 2):
            raise AssertionError()
        if not (trade["exit_levels_consumed"] == 2):
            raise AssertionError()
        if not (abs(broker.cash - engine.core.sleeves["A"].equity) < 1e-9):
            raise AssertionError()


def test_paper_thin_book_partial_exit_retries_across_ticks() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        engine, broker = _paper_engine(tmp, resources)
        entry_book = _paper_book(1001.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        _open_short(engine, broker, entry_book)

        thin_book = _paper_book(1002.0, 101.0, 101.1, ((101.0, 10.0),), ((101.0, 3.0),))
        remaining, trade, fill_info = _apply_test_exit(
            engine, broker, thin_book, thin_book.mid, "BTC", "A", 0.0005, "TEST", 1.0
        )
        if not (remaining is not None and trade is None):
            raise AssertionError()
        if not (fill_info is not None and fill_info["partial"] is True):
            raise AssertionError()
        if not (abs(broker.position.qty - 7.0) < 1e-12):
            raise AssertionError()
        if not (abs(broker.cash - engine.core.sleeves["A"].equity) < 1e-9):
            raise AssertionError()

        deep_book = _paper_book(1003.0, 101.0, 101.1, ((101.0, 10.0),), ((101.0, 10.0),))
        remaining, trade, fill_info = _apply_test_exit(
            engine, broker, deep_book, deep_book.mid, "BTC", "A", 0.0005, "TEST", 1.0
        )
        if not (remaining is None and broker.position is None):
            raise AssertionError()
        if not (trade is not None):
            raise AssertionError()
        if not (trade["exit_fill_count"] == 2):
            raise AssertionError()
        if not (trade["partial_exit_fill_count"] == 1):
            raise AssertionError()
        if not (trade["exit_levels_consumed"] == 2):
            raise AssertionError()
        if not (abs(trade["exit_notional"] - (3.0 * 101.0 + 7.0 * 101.0)) < 1e-9):
            raise AssertionError()
        if not (abs(broker.cash - engine.core.sleeves["A"].equity) < 1e-9):
            raise AssertionError()


def test_paper_independent_ledger_triggers_reconciliation_halt() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        engine, broker = _paper_engine(tmp, resources)
        book = _paper_book(1001.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        confirmed, _ = _snapshot(engine, broker, book, "BTC", "A", 1.0, 1.0, book.received_at)
        if not (abs(confirmed - engine.core.total_equity) < 1e-9):
            raise AssertionError()
        if not (engine.core.recon_mismatch is False):
            raise AssertionError()

        # An unrecorded broker cash flow must be detected against the core ledger.
        broker.apply_drift(-500.0)
        confirmed, _ = _snapshot(engine, broker, book, "BTC", "A", 1.0, 1.0, book.received_at + 1)
        if not (abs(confirmed - 9500.0) < 1e-9):
            raise AssertionError()
        if not (engine.core.recon_mismatch is True):
            raise AssertionError()

        blocked = engine.handle(
            "/evaluate",
            {
                "intent": {
                    "strategy_id": "A", "asset": "BTC", "venue": "hyperliquid",
                    "collateral": "USDC", "side": "long", "desired_notional": 100.0,
                }
            },
            now=book.received_at + 2,
        )[1]
        if not (blocked["action"] == "REJECT"):
            raise AssertionError()
        if not (blocked["reason"] == "RECONCILIATION_MISMATCH_HALT"):
            raise AssertionError()
        allowed = engine.handle(
            "/evaluate",
            {
                "intent": {
                    "strategy_id": "A", "asset": "BTC", "venue": "hyperliquid",
                    "collateral": "USDC", "side": "short", "desired_notional": 100.0,
                    "reduce_only": True,
                }
            },
            now=book.received_at + 2,
        )[1]
        if not (allowed["action"] == "REJECT" and
                allowed["reason"] == "REDUCE_ONLY_NO_MATCHING_POSITION"):
            raise AssertionError()


class _FakeClock:
    def __init__(self, start: float) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += max(0.0, seconds)


class _ScriptedBookClient:
    def __init__(
        self,
        clock: _FakeClock,
        mids: list[float],
        *,
        fail_at: tuple[float, ...] = (),
        frozen: bool = False,
    ) -> None:
        self.clock = clock
        self.mids = mids
        self.fail_at = set(fail_at)
        self.frozen = frozen
        self.index = 0
        self.request_count = 0
        self.retry_count = 0
        self.reconnect_count = 0

    def fetch_book(self, coin: str) -> BookSnapshot:
        now = self.clock()
        if now in self.fail_at:
            raise ConnectionError("scripted network outage")
        mid = self.mids[min(self.index, len(self.mids) - 1)]
        self.index += 1
        exchange_ms = 1_000_000 if self.frozen else int(now * 1000)
        return BookSnapshot(
            coin=coin,
            exchange_time_ms=exchange_ms,
            received_at=now,
            bid=mid - 0.05,
            ask=mid + 0.05,
            mid=mid,
            spread_bps=10.0,
            bids=((mid - 0.05, 100.0),),
            asks=((mid + 0.05, 100.0),),
            latency_ms=1.0,
        )

    def fetch_context(self, coin: str) -> MarketContext:
        return MarketContext(
            coin=coin,
            received_at=self.clock(),
            mark_px=100.0,
            mid_px=100.0,
            funding_hourly=0.0,
            abs_funding_annual=0.0,
            open_interest=1.0,
            day_notional_volume=1.0,
            oi_to_volume=1.0,
            stress_mult=1.0,
            latency_ms=1.0,
            size_decimals=5,
        )


def _paper_config(tmp: str, **overrides: object) -> PaperConfig:
    values: dict[str, object] = {
        "coin": "BTC",
        "strategy_id": "A",
        "equity": 10000.0,
        "duration": 6.0,
        "poll_sec": 1.0,
        "context_sec": 100.0,
        "lookback_sec": 1.0,
        "max_hold_sec": 100.0,
        "fee_bps": 0.0,
        "horizon_days": 1.0,
        "stale_action_sec": 1.0,
        "book_freshness_sec": 5.0,
        "context_stale_sec": 100.0,
        "out_dir": Path(tmp),
        "allow_estimated_funding": True,
    }
    values.update(overrides)
    return PaperConfig(**values)  # type: ignore[arg-type]


def test_paper_stale_pending_entry_expires_after_outage() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(1000.0)
        client = _ScriptedBookClient(
            clock, [100.0, 101.0, 102.0, 103.0], fail_at=(1002.0, 1003.0, 1004.0)
        )
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        session.run()
        if not (session.error is None):
            raise AssertionError()
        if not (session.pending_expired == 1):
            raise AssertionError()
        expired_ticks = [tick for tick in session.ticks if tick.get("pending_expired")]
        if not (len(expired_ticks) == 1):
            raise AssertionError()
        if not (expired_ticks[0]["action"]["action"] == "EXPIRED"):
            raise AssertionError()
        if not (expired_ticks[0]["action"]["reason"] == "STALE_PENDING_ACTION"):
            raise AssertionError()
        if not (expired_ticks[0]["action"]["age_sec"] > 1.0):
            raise AssertionError()
        if not (not any(
            tick.get("action", {}).get("kind") == "entry"
            and tick.get("action", {}).get("action") in ("ALLOW", "RESIZE", "CANARY")
            for tick in session.ticks
        )):
            raise AssertionError()


def test_paper_frozen_book_stops_lease_renewal() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(1000.0)
        client = _ScriptedBookClient(clock, [100.0, 101.0, 102.0, 103.0], frozen=True)
        engine = resources.enter_context(SidecarEngine(
            Path(tmp) / "state.json",
            Path(tmp) / "audit.jsonl",
            config=RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.04, lease_ttl_sec=1.0),
        ))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp, duration=4.0, book_freshness_sec=0.5),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        session.run()
        if not ("PAPER_FEED_DEGRADED_AT_SHUTDOWN" in session.error):
            raise AssertionError()
        if not (session.stale_book_ticks == 3):
            raise AssertionError()
        if not (all(
            tick.get("error") == "stale_frozen_book"
            for tick in session.ticks
            if tick.get("seq", 0) > 1
        )):
            raise AssertionError()
        if not (engine.core.last_snapshot_ts == 1000.0):
            raise AssertionError()
        blocked = engine.handle(
            "/evaluate",
            {
                "intent": {
                    "strategy_id": "A", "asset": "BTC", "venue": "hyperliquid",
                    "collateral": "USDC", "side": "long", "desired_notional": 100.0,
                }
            },
            now=1003.0,
        )[1]
        if not (blocked["action"] == "REJECT"):
            raise AssertionError()
        if not (blocked["reason"] == "STALE_TELEMETRY_LEASE_EXPIRED"):
            raise AssertionError()


def test_paper_normal_exit_uses_decision_mid_and_triggers_canary_on_gap() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(1000.0)
        client = _ScriptedBookClient(clock, [110.0])
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle(
            "/snapshot",
            {"total_equity": 10000.0, "positions": [], "asset_daily_returns": {"BTC": 0.04}},
            now=1000.0,
        )
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp, duration=10.0, stale_action_sec=5.0),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        session.last_progress = clock.now
        entry_book = _paper_book(1000.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        _open_short(engine, session.broker, entry_book)
        session.pending_action = {
            "kind": "exit",
            "exit_reason": "TEST",
            "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        clock.now = 1001.0
        with open(Path(tmp) / "ticks.jsonl", "w", encoding="utf-8") as ticks_file:
            session._tick(ticks_file)

        if not (engine.core.sleeves["A"].in_canary is True):
            raise AssertionError()
        if not (session.trades[-1]["exit_slippage_bps"] > 900.0):
            raise AssertionError()
        if not (session.ticks[-1]["action"]["stale_delay_sec"] == 0.0):
            raise AssertionError()


def test_paper_stale_exit_preserves_reference_and_exposes_outage_gap() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(1000.0)
        client = _ScriptedBookClient(clock, [110.0])
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle(
            "/snapshot",
            {"total_equity": 10000.0, "positions": [], "asset_daily_returns": {"BTC": 0.04}},
            now=1000.0,
        )
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp, duration=20.0, stale_action_sec=1.0),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        session.last_progress = clock.now
        entry_book = _paper_book(1000.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        _open_short(engine, session.broker, entry_book)
        session.pending_action = {
            "kind": "exit",
            "exit_reason": "TEST",
            "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        clock.now = 1010.0
        with open(Path(tmp) / "ticks.jsonl", "w", encoding="utf-8") as ticks_file:
            session._tick(ticks_file)

        # A stale exit must keep the original decision reference so the outage
        # price gap is surfaced to the Reality-Gap Canary brake instead of being
        # silently refreshed away against the current book.
        if not (engine.core.sleeves["A"].in_canary is True):
            raise AssertionError()
        if not (session.trades[-1]["exit_slippage_bps"] > 900.0):
            raise AssertionError()
        action = session.ticks[-1]["action"]
        if not (action["stale_delay_sec"] > 9.0):
            raise AssertionError()
        if not (action.get("outage_gap_bps", 0.0) > 900.0):
            raise AssertionError()


def test_paper_end_of_run_records_decision_and_last_mid_ignores_error_tick() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(1000.0)
        client = _ScriptedBookClient(clock, [100.0])
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle(
            "/snapshot",
            {"total_equity": 10000.0, "positions": [], "asset_daily_returns": {"BTC": 0.04}},
            now=1000.0,
        )
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp, duration=0.0),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        session.broker.apply_entry(
            PaperPosition(
                side="short",
                qty=10.0,
                initial_qty=10.0,
                entry_price=100.0,
                initial_notional=1000.0,
                initial_fee=0.0,
                entry_mid=100.0,
                entry_ts=1000.0,
                entry_slippage_bps=0.0,
                size_decimals=5,
            ),
            0.0,
        )
        session.run()
        if not (session.error is None):
            raise AssertionError()
        if not (session.broker.position is None):
            raise AssertionError()
        if not (session.ticks[-1]["end_of_run"] is True):
            raise AssertionError()
        if not (session.ticks[-1]["action"]["kind"] == "exit"):
            raise AssertionError()
        if not (_last_mid(session.ticks) == 100.0):
            raise AssertionError()
        if not (_last_mid([{"mid": 99.0}, {"error": "book_fetch"}]) == 99.0):
            raise AssertionError()
        if not (_last_mid([{"error": "book_fetch"}]) is None):
            raise AssertionError()

        report = analyze_audit_log(Path(tmp) / "audit.jsonl")
        s_struct_decisions = sum(
            1
            for tick in session.ticks
            if isinstance(tick.get("action", {}).get("s_struct"), (int, float))
        )
        if not (s_struct_decisions == report.total_evaluations == 1):
            raise AssertionError()


def test_paper_end_of_run_retries_thin_book_partial() -> None:
    class ThinThenDeepClient:
        def __init__(self, clock: _FakeClock) -> None:
            self.clock = clock
            self.calls = 0

        def fetch_book(self, coin: str) -> BookSnapshot:
            asks = ((100.05, 3.0),) if self.calls == 0 else ((100.05, 100.0),)
            self.calls += 1
            return _paper_book(
                self.clock(), 100.0, 100.1, ((100.0, 100.0),), asks
            )

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(1000.0)
        client = ThinThenDeepClient(clock)
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle(
            "/snapshot",
            {"total_equity": 10000.0, "positions": [], "asset_daily_returns": {"BTC": 0.04}},
            now=1000.0,
        )
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp, duration=0.0, poll_sec=1.0),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        session.broker.apply_entry(
            PaperPosition(
                side="short",
                qty=10.0,
                initial_qty=10.0,
                entry_price=100.0,
                initial_notional=1000.0,
                initial_fee=0.0,
                entry_mid=100.0,
                entry_ts=1000.0,
                entry_slippage_bps=0.0,
                size_decimals=5,
            ),
            0.0,
        )
        session.run()
        if not (session.error is None):
            raise AssertionError()
        if not (session.broker.position is None):
            raise AssertionError()
        if not (len(session.trades) == 1):
            raise AssertionError()
        if not (session.trades[0]["exit_fill_count"] == 2):
            raise AssertionError()
        if not (session.trades[0]["partial_exit_fill_count"] == 1):
            raise AssertionError()
        if not ([tick.get("end_of_run") for tick in session.ticks] == [True, True]):
            raise AssertionError()

        report = analyze_audit_log(Path(tmp) / "audit.jsonl")
        s_struct_decisions = sum(
            1
            for tick in session.ticks
            if isinstance(tick.get("action", {}).get("s_struct"), (int, float))
        )
        if not (s_struct_decisions == report.total_evaluations == 2):
            raise AssertionError()


class _FlakyInfoHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 0:
            self.rfile.read(length)
        self.server.request_count += 1
        if self.server.fail_first and self.server.request_count == 1:
            self.send_response(429)
            self.send_header("Retry-After", "0")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps({"status": "ok"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args: object) -> None:
        return


class _FlakyInfoServer(ThreadingHTTPServer):
    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self.request_count = 0
        self.connection_count = 0
        self.fail_first = True

    def process_request(self, request: object, client_address: object) -> None:
        self.connection_count += 1
        super().process_request(request, client_address)


def test_paper_http_client_retries_429_and_reuses_connection() -> None:
    server = _FlakyInfoServer(("127.0.0.1", 0), _FlakyInfoHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = None
    try:
        client = HyperliquidPublicClient(
            host="127.0.0.1",
            port=server.server_address[1],
            path="/info",
            use_tls=False,
            timeout_sec=2.0,
            max_retries=2,
            base_backoff_sec=0.01,
            max_backoff_sec=0.05,
        )
        status = client.fetch_status()
        if not (status["status"] == "ok"):
            raise AssertionError()
        if not (client.retry_count == 1):
            raise AssertionError()
        if not (client.request_count == 1):
            raise AssertionError()
        if not (client.reconnect_count == 1):
            raise AssertionError()
        if not (server.connection_count == 2):
            raise AssertionError()

        client.fetch_status()
        if not (client.request_count == 2):
            raise AssertionError()
        if not (server.connection_count == 2):
            raise AssertionError("second request should reuse the connection")
    finally:
        if client is not None:
            client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_canary_stale_snapshot_does_not_unlock_early() -> None:
    # Slippage shock: an old heartbeat must not backdate canary_entered_at.
    core = _fresh_core()
    sleeve = core.sleeves["A"]
    decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 1001.0)
    if not (decision.order_id is not None):
        raise AssertionError()
    core.on_fill(
        decision.order_id,
        "A",
        0.0,
        0.0,
        100_000.0,
        expected_price=100.0,
        actual_price=103.0,
        asset="BTC",
        side="long",
        is_close=False,
        counts_for_canary=False,
        filled_notional=103.0,
    )
    if not (sleeve.in_canary is True):
        raise AssertionError()
    if not (sleeve.canary_entered_at == 100_000.0):
        raise AssertionError()
    sleeve.canary_cum_ret = 0.20
    sleeve.canary_trades = 20
    core.on_snapshot(100_001.0, 10_000.0, core.positions, sleeve_unrealized_pnl={"A": 0.0})
    _test_close(core, None, "A", 1.0, 0.01, 100_002.0)
    if not (sleeve.in_canary is True):
        raise AssertionError("stale snapshot backdated the Canary wall-time gate")

    # Floor breach: same rule via the heartbeat path.
    core = _fresh_core()
    position = Position("A", "BTC", "venue", "USDC", "long", 100.0)
    core.on_snapshot(1000.0, 10000.0, [position], sleeve_unrealized_pnl={"A": 0.0})
    sleeve = core.sleeves["A"]
    sleeve.equity = 8100.0
    sleeve.floor = 8000.0
    _test_close(core,
        None,
        "A",
        realized_pnl=-50.0,
        raw_return=-0.01,
        timestamp=100_000.0,
        is_close=True,
        counts_for_canary=False,
        released_unrealized_pnl=0.0,
    )
    if not (sleeve.in_canary is True):
        raise AssertionError()
    if not (sleeve.canary_entered_at == 100_000.0):
        raise AssertionError()
    sleeve.canary_cum_ret = 0.20
    sleeve.canary_trades = 20
    core.on_snapshot(100_001.0, 8050.0, [position], sleeve_unrealized_pnl={"A": 0.0})
    _test_close(core, None, "A", 1.0, 0.01, 100_002.0)
    if not (sleeve.in_canary is True):
        raise AssertionError("floor-breach Canary was backdated by a stale snapshot")


def test_conservative_total_equity_blocks_unconfirmed_gain_inflation() -> None:
    core = _fresh_core()
    position = Position("A", "BTC", "venue", "USDC", "long", 100.0)
    core.on_snapshot(1000.0, 10000.0, [position], sleeve_unrealized_pnl={"A": 0.0})
    try:
        _test_close(core,
            None,
            "A",
            0.0,
            0.0,
            1001.0,
            is_close=True,
            counts_for_canary=False,
            released_unrealized_pnl=-50_000.0,
        )
    except ValueError:
        pass
    else:
        raise AssertionError("Impossible negative release created an unconfirmed gain")
    if not (core.recon_mismatch is True):
        raise AssertionError()

    core = _fresh_core()
    core.on_snapshot(
        1001.0,
        60_000.0,
        [Position("A", "BTC", "venue", "USDC", "long", 1000.0)],
        {"BTC": 0.04},
        sleeve_unrealized_pnl={"A": 50_000.0},
    )
    if not (core.total_equity == 10_000.0):
        raise AssertionError("unconfirmed unrealized gain inflated risk capacity")
    decision = core.evaluate(
        TradeIntent("A", "BTC", "venue", "USDC", "long", 100_000.0, 1.0), now=1002.0
    )
    if not (decision.action in ("RESIZE", "REJECT")):
        raise AssertionError()
    if not (decision.approved_notional <= 0.30 * 10_000.0 + 1e-9):
        raise AssertionError()


def test_suggest_vault_sweep_rejects_invalid_bounds() -> None:
    core = _fresh_core()
    for sweep_ratio, trigger_pct in (
        (float("nan"), 0.10),
        (2.0, 0.10),
        (0.0, 0.10),
        (0.4, -0.5),
        (0.4, float("inf")),
    ):
        try:
            core.suggest_vault_sweep("A", sweep_ratio=sweep_ratio, trigger_pct=trigger_pct)
        except ValueError:
            continue
        raise AssertionError(f"accepted invalid sweep bounds {sweep_ratio}, {trigger_pct}")


def test_reduce_only_preserves_sub_cent_dust() -> None:
    core = _fresh_core()
    core.on_snapshot(
        1000.5, 10000.0,
        [Position("A", "BTC", "venue", "USDC", "short", 100.0)],
        {"BTC": 0.04},
        sleeve_unrealized_pnl={"A": 0.0},
    )
    dust = core.evaluate(
        TradeIntent("A", "BTC", "venue", "USDC", "long", 0.001, 1.0, reduce_only=True),
        now=1001.0,
    )
    if not (dust.action == "ALLOW" and dust.approved_notional == 0.001):
        raise AssertionError()
    rounded = core.evaluate(
        TradeIntent("A", "BTC", "venue", "USDC", "long", 12.345, 1.0, reduce_only=True),
        now=1001.0,
    )
    if not (rounded.action == "ALLOW"):
        raise AssertionError()
    if not (0.0 < rounded.approved_notional <= 12.345):
        raise AssertionError()
    if not (core.in_flight == {}):
        raise AssertionError()


def test_load_state_rejects_malformed_shapes() -> None:
    good = json.loads(_fresh_core().dump_state())
    cases = ["[]", "{}", json.dumps({**good, "cfg": []}), json.dumps({**good, "sleeves": []})]
    cases.append(json.dumps({**good, "vols": "BTC"}))
    cases.append(json.dumps({**good, "sleeves": {"A": []}}))
    cases.append(json.dumps({**good, "pending_cfg": "loose"}))
    missing_activation = {**good, "pending_cfg": good["cfg"]}
    missing_activation.pop("pending_cfg_activates_at", None)
    cases.append(json.dumps(missing_activation))
    cases.append("{not json")
    for raw in cases:
        try:
            RiskCore.load_state(raw)
        except ValueError:
            continue
        raise AssertionError(f"load_state accepted malformed state: {raw[:60]}")
    restored = RiskCore.load_state(json.dumps(good))
    if not (restored.total_equity == 10_000.0):
        raise AssertionError()


def test_public_validate_intent_api() -> None:
    core = _fresh_core()
    if not (callable(core.validate_intent)):
        raise AssertionError()
    core.validate_intent(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0, 1.0))
    try:
        core.validate_intent(TradeIntent("A", "BTC", "venue", "USDC", "long", float("nan"), 1.0))
    except ValueError:
        pass
    else:
        raise AssertionError("public validate_intent accepted NaN notional")


def test_cli_xray_negative_edge_writes_strict_json() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / "negative_edge.csv"
        out_path = Path(tmp) / "plan.json"
        csv_path.write_text(
            "return\n-0.01\n-0.02\n0.005\n-0.03\n0.001\n-0.02\n", encoding="utf-8"
        )
        completed = subprocess.run(
            [
                sys.executable,
                "-m", "inverse_fragility.cli",
                "xray",
                str(csv_path),
                "--trials",
                "5",
                "--out",
                str(out_path),
            ],
            capture_output=True,
            text=True,
        )
        if not (completed.returncode == 0):
            raise AssertionError(completed.stderr)

        def reject_constant(token: str) -> None:
            raise AssertionError(f"non-strict JSON constant: {token}")

        payload = json.loads(out_path.read_text(encoding="utf-8"), parse_constant=reject_constant)
        if not (payload["report"]["trades_for_95pct_proof"] == "Infinity"):
            raise AssertionError()
        if not (payload["deploy"] is False):
            raise AssertionError()


def test_sidecar_creates_nested_audit_parent() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        state_path = Path(tmp) / "state" / "nested" / "state.json"
        audit_path = Path(tmp) / "audit" / "nested" / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(state_path, audit_path))
        code, _ = engine.handle(
            "/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0
        )
        if not (code == 200):
            raise AssertionError()
        if not (audit_path.exists()):
            raise AssertionError()
        if not (analyze_audit_log(audit_path).chain_valid is True):
            raise AssertionError()


def test_reference_bot_carry_exit_does_not_double_step_canary() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        audit_path = Path(tmp) / "audit.jsonl"
        run_reference_bot(audit_out=audit_path)
        records = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        carry = [
            rec for rec in records
            if rec["event"] == "fill" and rec.get("strategy_id") == "carry_concave"
        ]
        daily = [rec for rec in carry if not rec.get("is_close") and rec.get("realized_pnl") != 0.0]
        closes = [rec for rec in carry if rec.get("is_close")]
        if not (daily):
            raise AssertionError("scenario never realized daily carry")
        if not (closes):
            raise AssertionError("scenario never exercised the carry exit path")
        if not (all(rec["counts_for_canary"] is False for rec in daily)):
            raise AssertionError()
        if not (all(rec["raw_return"] == 0.0 for rec in daily)):
            raise AssertionError()
        if not (all(rec["counts_for_canary"] is True for rec in closes)):
            raise AssertionError()
        # Closing fills now pay the exit half of the round-trip taker fee.
        if not (all(rec["realized_pnl"] <= 0.0 for rec in closes)):
            raise AssertionError()
        if not (any(rec["realized_pnl"] < 0.0 for rec in closes)):
            raise AssertionError()
        if not (all(rec["raw_return"] * rec["trade_realized_pnl"] >= 0.0 for rec in closes)):
            raise AssertionError()
        if not (any(rec["raw_return"] != 0.0 for rec in closes)):
            raise AssertionError()
        if not (any(rec["raw_return"] > 0.0 for rec in closes)):
            raise AssertionError()


def test_paper_quantity_weighted_exit_slippage() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        engine, broker = _paper_engine(tmp, resources)
        entry_book = _paper_book(1001.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        _open_short(engine, broker, entry_book)
        decision_mid = 101.05
        thin_book = _paper_book(1002.0, 101.0, 101.1, ((101.0, 10.0),), ((101.0, 3.0),))
        remaining, trade, fill_info = _apply_test_exit(
            engine, broker, thin_book, decision_mid, "BTC", "A", 0.0005, "TEST", 1.0
        )
        if not (remaining is not None and trade is None):
            raise AssertionError()
        deep_book = _paper_book(1003.0, 103.0, 103.1, ((103.0, 10.0),), ((103.0, 10.0),))
        remaining, trade, _ = _apply_test_exit(
            engine, broker, deep_book, decision_mid, "BTC", "A", 0.0005, "TEST", 1.0
        )
        if not (remaining is None and trade is not None):
            raise AssertionError()
        slips = [fill["exit_slippage_bps"] for fill in trade["exit_fills"]]
        qtys = [fill["filled_qty"] for fill in trade["exit_fills"]]
        if not (len(slips) == 2 and abs(sum(qtys) - 10.0) < 1e-9):
            raise AssertionError()
        weighted = sum(s * q for s, q in zip(slips, qtys)) / 10.0
        unweighted = sum(slips) / 2.0
        if not (abs(trade["exit_slippage_bps"] - weighted) < 1e-3):
            raise AssertionError()
        if not (abs(trade["exit_slippage_bps"] - unweighted) > 10.0):
            raise AssertionError()


def test_paper_local_clock_survives_wall_clock_step_back() -> None:
    wall = [1_000_000.0]
    mono = [500.0]
    clock = LocalMonotonicClock(wall=lambda: wall[0], monotonic=lambda: mono[0])
    first = clock()
    wall[0] -= 5.0  # NTP steps the wall clock backwards
    mono[0] += 2.0
    second = clock()
    if not (second > first):
        raise AssertionError()
    if not (abs(second - (first + 2.0)) < 1e-9):
        raise AssertionError()


def test_paper_seed_volatility_rejects_non_finite() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"))
        for candles in (
            [{"c": "100"}, {"c": "nan"}],
            [{"c": "inf"}, {"c": "100"}],
            [{"c": "100"}, {"c": "-1"}],
        ):
            try:
                _seed_volatility(engine, candles, "BTC", 1000.0)
            except ValueError:
                continue
            raise AssertionError(f"seeded volatility from non-finite candles: {candles}")


def test_canary_capacity_is_total_sleeve_exposure() -> None:
    core = RiskCore(
        RiskConfig(
            min_s_price=10.0,
            max_s_struct=1.0,
            vol_floor=0.04,
            canary_ratio=0.05,
        )
    )
    core.register_sleeve("A", 10000.0)
    core.on_snapshot(1000.0, 10000.0, [], {"BTC": 0.04})
    core.sleeves["A"].in_canary = True
    core.sleeves["A"].canary_entered_at = 1000.0

    first = core.evaluate(
        TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0), now=1001.0
    )
    if not (first.action == "CANARY" and first.approved_notional == 500.0):
        raise AssertionError()
    second_same_asset = core.evaluate(
        TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0), now=1002.0
    )
    if not (second_same_asset.action == "REJECT"):
        raise AssertionError()
    if not (second_same_asset.reason == "CANARY_PROBATION_EXHAUSTED"):
        raise AssertionError()
    if not (second_same_asset.order_id is None):
        raise AssertionError()
    second_distinct = core.evaluate(
        TradeIntent("A", "ETH", "other", "DAI", "short", 1000.0), now=1003.0
    )
    if not (second_distinct.action == "REJECT"):
        raise AssertionError()
    if not (second_distinct.order_id is None):
        raise AssertionError()
    if not (sum(position.notional for position in core.in_flight.values()) == 500.0):
        raise AssertionError()


def test_entry_fill_is_counted_before_next_snapshot() -> None:
    """A filled entry is real exposure and must gate the next order even when
    no authoritative snapshot has landed yet.  Otherwise a burst of entries
    each sees an empty book and breaches S_price / S_struct."""
    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=1.0, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    core.on_snapshot(1000.0, 10000.0, [], {"BTC": 0.04})
    first = core.evaluate(TradeIntent("A", "BTC", "binance", "USDC", "long", 3000.0), now=1001.0)
    if not (first.action == "ALLOW" and first.approved_notional == 3000.0):
        raise AssertionError()
    core.on_fill(
        first.order_id, "A", 0.0, 0.0, 1002.0,
        filled_notional=3000.0,
        expected_price=100.0, actual_price=100.0, asset="BTC", side="long",
        is_close=False, counts_for_canary=False,
    )
    if not ([p.notional for p in core.positions] == [3000.0]):
        raise AssertionError("filled entry was dropped")
    # Without tracking the first fill this second 3000 order would also pass,
    # leaving cushion/(6000*0.04)=8.33 sigmas < min_s_price=10.
    second = core.evaluate(TradeIntent("A", "BTC", "binance", "USDC", "long", 3000.0), now=1003.0)
    if not (second.action == "RESIZE" and abs(second.approved_notional - 2000.0) < 1e-6):
        raise AssertionError(second)
    book = core.positions + list(core.in_flight.values())
    cushion = core.sleeves["A"].equity - core.sleeves["A"].floor
    if not (cushion / core._portfolio_dollar_vol(book) >= core.cfg.min_s_price - 1e-9):
        raise AssertionError()

    # The shared structural bulkhead must also see the filled entry: a 30% cap
    # on 10000 is 3000, so a second same-bucket order is rejected outright.
    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    core.on_snapshot(2000.0, 10000.0, [], {"BTC": 0.04})
    a = core.evaluate(TradeIntent("A", "BTC", "binance", "USDC", "long", 3000.0), now=2001.0)
    if not (a.action == "ALLOW" and a.approved_notional == 3000.0):
        raise AssertionError()
    core.on_fill(
        a.order_id, "A", 0.0, 0.0, 2002.0,
        filled_notional=3000.0,
        expected_price=100.0, actual_price=100.0, asset="BTC", side="long",
        is_close=False, counts_for_canary=False,
    )
    b = core.evaluate(TradeIntent("A", "BTC", "binance", "USDC", "long", 3000.0), now=2003.0)
    if not (b.action == "REJECT" and b.reason == "STRUCTURAL_BULKHEAD_FULL"):
        raise AssertionError(b)


def test_sidecar_monotonic_clock_and_audit_hash_order() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        wall = [1_000_000.0]
        mono = [500.0]
        clock = LocalMonotonicClock(wall=lambda: wall[0], monotonic=lambda: mono[0])
        state_path = Path(tmp) / "state.json"
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(state_path, audit_path, clock=clock))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0})
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []})
        first_snapshot = engine.core.last_snapshot_ts

        wall[0] -= 5.0
        mono[0] += 2.0
        code, _ = engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []})
        if not (code == 200):
            raise AssertionError()
        if not (engine.core.last_snapshot_ts == first_snapshot + 2.0):
            raise AssertionError()
        if not (engine.core.recon_mismatch is False):
            raise AssertionError()

        before_hash = engine.last_audit_hash
        with patch("builtins.open", side_effect=OSError("disk full")):
            try:
                engine._audit("write_failure", {"value": 1})
            except OSError:
                pass
            else:
                raise AssertionError("simulated audit write failure was ignored")
        if not (engine.last_audit_hash == before_hash):
            raise AssertionError()


def test_sidecar_http_clock_survives_wall_step_back() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        wall = [1_000_000.0]
        mono = [500.0]
        clock = LocalMonotonicClock(wall=lambda: wall[0], monotonic=lambda: mono[0])
        engine = resources.enter_context(SidecarEngine(
            Path(tmp) / "state.json", Path(tmp) / "audit.jsonl", clock=clock
        ))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0})
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(engine))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address

        def snapshot() -> tuple[int, dict]:
            body = json.dumps({"total_equity": 10000.0, "positions": []}).encode("utf-8")
            connection = http.client.HTTPConnection(host, port, timeout=3.0)
            connection.request(
                "POST",
                "/snapshot",
                body=body,
                headers={"Content-Type": "application/json", "Content-Length": str(len(body))},
            )
            response = connection.getresponse()
            payload = json.loads(response.read() or b"{}")
            status = response.status
            connection.close()
            return status, payload

        try:
            if not (snapshot()[0] == 200):
                raise AssertionError()
            first = engine.core.last_snapshot_ts
            wall[0] -= 5.0
            mono[0] += 2.0
            if not (snapshot()[0] == 200):
                raise AssertionError()
            if not (engine.core.last_snapshot_ts == first + 2.0):
                raise AssertionError()
            if not (engine.core.recon_mismatch is False):
                raise AssertionError()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)


def test_forensics_reports_clock_skew_rejects() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1000.0)
        code, decision = engine.handle(
            "/evaluate",
            {
                "intent": {
                    "strategy_id": "A",
                    "asset": "BTC",
                    "venue": "venue",
                    "collateral": "USDC",
                    "side": "long",
                    "desired_notional": 100.0,
                }
            },
            now=999.0,
        )
        if not (code == 200 and decision["reason"] == "CLOCK_SKEW_DETECTED"):
            raise AssertionError()
        report = analyze_audit_log(audit_path)
        if not (report.clock_skew_rejects == 1):
            raise AssertionError()


def test_adapter_multistrategy_upnl_and_reduce_only_release() -> None:
    class MultiStrategyExchange:
        def __init__(self) -> None:
            self.positions = [
                {
                    "strategy_id": "A",
                    "asset": "BTC",
                    "side": "long",
                    "notional": 1000.0,
                    "unrealized_pnl": -100.0,
                },
                {
                    "strategy_id": "B",
                    "asset": "ETH",
                    "side": "short",
                    "notional": 500.0,
                    "unrealized_pnl": 40.0,
                },
            ]

        def fetch_total_equity(self) -> float:
            return 10000.0

        def fetch_positions(self) -> list[dict[str, object]]:
            return list(self.positions)

        def create_order(
            self,
            asset: str,
            side: str,
            qty: float,
            expected_price: float,
            reduce_only: bool,
        ) -> dict[str, object]:
            return {
                "status": "filled",
                "asset": asset,
                "side": side,
                "filled_qty": qty,
                "fill_price": expected_price,
                "realized_pnl": 0.0,
                "raw_return": 0.0,
                "released_unrealized_pnl": -100.0,
                "execution_id": "synthetic-1",
            }

    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=1.0, vol_floor=0.04))
    core.register_sleeve("A", 6000.0)
    core.register_sleeve("B", 4000.0)
    core.register_close_producer("test-exchange", "synthetic test")
    exchange = MultiStrategyExchange()
    guarded = GuardedExchange(exchange, core, strategy_id="A", venue="venue", collateral="USDC",
                              close_producer="test-exchange", close_sequence_for_execution=lambda execution_id: 1)
    guarded.sync_snapshot({"BTC": 0.04, "ETH": 0.04}, now=1000.0)
    if not (core.sleeves["A"].unrealized_pnl == -100.0):
        raise AssertionError()
    if not (core.sleeves["B"].unrealized_pnl == 40.0):
        raise AssertionError()

    guarded.create_order(
        "BTC",
        "short",
        desired_notional=1000.0,
        expected_price=100.0,
        reduce_only=True,
        now=1001.0,
    )
    if not (core.sleeves["A"].unrealized_pnl == 0.0):
        raise AssertionError()


def test_reference_bot_linear_short_pnl() -> None:
    if not (abs(_position_return("short", 100.0, 50.0) - 0.5) < 1e-12):
        raise AssertionError()
    if not (abs(_position_return("short", 100.0, 200.0) + 1.0) < 1e-12):
        raise AssertionError()
    if not (abs(_position_return("long", 100.0, 150.0) - 0.5) < 1e-12):
        raise AssertionError()


def test_cli_init_now_is_deterministic() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        plan_path = Path(tmp) / "plan.json"
        state_path = Path(tmp) / "state.json"
        plan_path.write_text(
            json.dumps(
                {
                    "deploy": True,
                    "start_in_canary": True,
                    "config": asdict(RiskConfig()),
                }
            ),
            encoding="utf-8",
        )
        completed = subprocess.run(
            [
                sys.executable,
                "-m", "inverse_fragility.cli",
                "init",
                "--state",
                str(state_path),
                "--sleeve",
                "A:10000",
                "--plan",
                str(plan_path),
                "--now",
                "1234.5",
            ],
            capture_output=True,
            text=True,
        )
        if not (completed.returncode == 0):
            raise AssertionError(completed.stderr)
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if not (state["sleeves"]["A"]["canary_entered_at"] == 1234.5):
            raise AssertionError()


def test_paper_context_refresh_precedes_book() -> None:
    class ContextFirstClient:
        def __init__(self, clock: _FakeClock) -> None:
            self.clock = clock
            self.calls: list[str] = []

        def fetch_context(self, coin: str) -> MarketContext:
            self.calls.append("context")
            self.clock.now += 30.0
            return MarketContext(
                coin=coin,
                received_at=self.clock(),
                mark_px=100.0,
                mid_px=100.0,
                funding_hourly=0.0,
                abs_funding_annual=0.0,
                open_interest=1.0,
                day_notional_volume=1.0,
                oi_to_volume=1.0,
                stress_mult=1.0,
                latency_ms=1.0,
                size_decimals=5,
            )

        def fetch_book(self, coin: str) -> BookSnapshot:
            self.calls.append("book")
            self.clock.now += 1.0
            return _paper_book(
                self.clock(), 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),)
            )

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(1000.0)
        client = ContextFirstClient(clock)
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1000.0)
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp, context_sec=10.0),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        with open(Path(tmp) / "ticks.jsonl", "w", encoding="utf-8") as ticks_file:
            session._tick(ticks_file)
        if not (client.calls == ["context", "book"]):
            raise AssertionError()
        if not (session.last_context_at == 1030.0):
            raise AssertionError()
        if not (session.ticks[-1]["context_age_sec"] == 1.0):
            raise AssertionError()


def test_paper_end_of_run_preserves_pending_decision_mid_and_outage_gap() -> None:
    def run_case(decision_ts: float, final_mid: float, stale_action_sec: float) -> dict:
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
            clock = _FakeClock(1000.0)
            client = _ScriptedBookClient(clock, [final_mid])
            engine, broker = _paper_engine(tmp, resources)
            entry_book = _paper_book(1000.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
            session = PaperSession(
                engine,
                client,
                _paper_config(tmp, stale_action_sec=stale_action_sec),
                Path(tmp) / "ticks.jsonl",
                clock=clock,
                sleep=clock.sleep,
            )
            _open_short(engine, broker, entry_book)
            session.broker = broker
            session.pending_action = {
                "kind": "exit",
                "exit_reason": "PENDING",
                "decision_mid": 100.0,
                "decision_ts": decision_ts,
            }
            clock.now = 1001.0
            with open(Path(tmp) / "ticks.jsonl", "w", encoding="utf-8") as ticks_file:
                session._close_at_end(ticks_file)
            if not (session.error is None):
                raise AssertionError()
            return session.ticks[-1]["action"]

    normal = run_case(1000.0, 110.0, 5.0)
    if not (normal["decision_mid"] == 100.0):
        raise AssertionError()
    if not (normal["stale_delay_sec"] == 0.0):
        raise AssertionError()
    if not ("outage_gap_bps" not in normal):
        raise AssertionError()

    stale = run_case(900.0, 110.0, 5.0)
    # A stale end-of-run exit preserves the original pending decision mid so the
    # outage price gap stays visible to the Reality-Gap brake.
    if not (stale["decision_mid"] == 100.0):
        raise AssertionError()
    if not (stale["stale_delay_sec"] > 5.0):
        raise AssertionError()
    if not (stale["outage_gap_bps"] > 900.0):
        raise AssertionError()



def test_paper_stale_context_blocks_entries_but_allows_exits() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(1000.0)
        client = _ScriptedBookClient(clock, [100.0, 100.0, 100.0, 100.0])
        engine, broker = _paper_engine(tmp, resources)
        entry_book = _paper_book(1001.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp, context_sec=10000.0, context_stale_sec=10.0),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        _open_short(engine, broker, entry_book)
        session.broker = broker
        session.last_context = client.fetch_context("BTC")
        session.last_context_at = 900.0  # > context_stale_sec behind the book
        session.pending_action = {
            "kind": "exit",
            "exit_reason": "TEST_EXIT",
            "decision_mid": 100.0,
            "decision_ts": 1001.0,
        }
        clock.now = 1002.0
        with open(Path(tmp) / "ticks.jsonl", "w", encoding="utf-8") as ticks_file:
            session._tick(ticks_file)
        if not (broker.position is None):
            raise AssertionError("stale context must still allow reduce-only exits")
        if not (session.ticks[-1]["context_stale"] is True):
            raise AssertionError()

        clock.now = 1003.0
        later_book = _paper_book(1003.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        _open_short(engine, broker, later_book)
        session.pending_action = {
            "kind": "entry",
            "side": "long",
            "decision_mid": 100.0,
            "decision_ts": 1003.0,
        }
        clock.now = 1004.0
        with open(Path(tmp) / "ticks.jsonl", "a", encoding="utf-8") as ticks_file:
            session._tick(ticks_file)
        action = session.ticks[-1]["action"]
        if not (action["action"] == "EXPIRED"):
            raise AssertionError()
        if not (action["reason"] == "CONTEXT_STALE"):
            raise AssertionError()
        if not (broker.position is not None and broker.position.side == "short"):
            raise AssertionError()


def test_paper_end_of_run_retries_transient_fetch_errors() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(1000.0)
        client = _ScriptedBookClient(
            clock, [100.0, 100.0, 100.0], fail_at=(1000.0, 1001.0)
        )
        engine, broker = _paper_engine(tmp, resources)
        entry_book = _paper_book(1001.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp, poll_sec=1.0),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        _open_short(engine, broker, entry_book)
        session.broker = broker
        clock.now = 1000.0
        with open(Path(tmp) / "ticks.jsonl", "w", encoding="utf-8") as ticks_file:
            session._close_at_end(ticks_file)
        if not (session.error is None):
            raise AssertionError()
        if not (broker.position is None):
            raise AssertionError()
        retries = [tick for tick in session.ticks if "error" in tick]
        if not (len(retries) == 2):
            raise AssertionError()
        if not (session.ticks[-1]["action"]["attempt"] == 3):
            raise AssertionError()

def test_partial_close_requires_explicit_released_upnl() -> None:
    core = _fresh_core()
    position = Position("A", "BTC", "venue", "USDC", "long", 100.0)
    core.on_snapshot(1000.0, 10000.0, [position], sleeve_unrealized_pnl={"A": 0.0})
    try:
        _test_close(core,
            None,
            "A",
            realized_pnl=-10.0,
            raw_return=-0.01,
            timestamp=1001.0,
            is_close=True,
            counts_for_canary=False,
        )
    except ValueError:
        pass
    else:
        raise AssertionError("partial/non-Canary close omitted released_unrealized_pnl")
    if not (core.recon_mismatch is True):
        raise AssertionError()


def test_order_ids_are_full_uuid_hex_and_never_overwrite() -> None:
    core = _fresh_core()
    shared_prefix = "12345678"
    ids = [
        uuid.UUID(f"{shared_prefix}-0000-4000-8000-000000000001"),
        uuid.UUID(f"{shared_prefix}-0000-4000-8000-000000000002"),
    ]
    with patch("inverse_fragility.risk_core.uuid.uuid4", side_effect=ids):
        first = core.evaluate(
            TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), now=1001.0
        )
        second = core.evaluate(
            TradeIntent("A", "ETH", "venue", "USDC", "long", 100.0), now=1001.0
        )
    if not (first.order_id == ids[0].hex):
        raise AssertionError()
    if not (second.order_id == ids[1].hex):
        raise AssertionError()
    if not (first.order_id != second.order_id):
        raise AssertionError()
    if not (len(core.in_flight) == 2):
        raise AssertionError()


def test_sidecar_audit_failure_rolls_back_mutation() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        state_path = Path(tmp) / "state.json"
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(state_path, audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        before = engine.core.sleeves["A"].equity
        with patch.object(engine, "_audit", side_effect=OSError("disk full")):
            code, payload = engine.handle(
                "/capital_flow",
                {"strategy_id": "A", "delta_amount": -100.0, "is_vault_sweep": True,
                 "capital_flow_producer": "test", "capital_flow_sequence": 1},
                now=1001.0,
            )
        if not (code == 500):
            raise AssertionError(payload)
        if not (engine.core.sleeves["A"].equity == before):
            raise AssertionError()
        if not (engine.core.recon_mismatch is True):
            raise AssertionError()


def test_sidecar_rejects_conflicting_config_on_load() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        state_path = Path(tmp) / "state.json"
        engine = resources.enter_context(SidecarEngine(state_path, config=RiskConfig(min_s_price=10.0)))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 1000.0}, now=1000.0)
        engine.close()
        try:
            SidecarEngine(state_path, config=RiskConfig(min_s_price=12.0))
        except ValueError:
            pass
        else:
            raise AssertionError("conflicting persisted config was silently ignored")
        with SidecarEngine(state_path, config=RiskConfig(min_s_price=10.0)):
            pass


def test_forensics_blank_lines_canary_entries_and_sizing_shave() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": [{
            "strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC",
            "side": "long", "notional": 100.0}], "sleeve_unrealized_pnl": {"A": 0.0}}, now=1001.0)
        engine.handle(
            "/fill",
            {
                "strategy_id": "A",
                "realized_pnl": 0.0,
                "raw_return": 0.0,
                "is_close": False,
                "counts_for_canary": False,
                "cashflow_producer": "test-funding",
                "cashflow_sequence": 1,
            },
            now=1001.5,
        )
        engine.core.sleeves["A"].in_canary = True
        code, payload = engine.handle(
            "/register_close_producer", {"producer": "test-close", "reason": "synthetic test"}, now=1001.5
        )
        if not (code == 200):
            raise AssertionError(payload)
        engine.handle(
            "/fill",
            {
                "strategy_id": "A",
                "realized_pnl": 1.0,
                "raw_return": 0.01,
                "is_close": True,
                "close_producer": "test-close", "close_sequence": 1, "execution_id": "test-1",
                "counts_for_canary": True,
                "released_unrealized_pnl": 0.0,
            },
            now=1002.0,
        )
        report = analyze_audit_log(audit_path)
        if not (report.canary_fill_entries == 1):
            raise AssertionError()
        if not (report.blank_lines == 0):
            raise AssertionError()
        with open(audit_path, "a", encoding="utf-8") as handle:
            handle.write("\n")
        tampered = analyze_audit_log(audit_path)
        if not (tampered.chain_valid is False):
            raise AssertionError()
        if not (tampered.blank_lines == 1):
            raise AssertionError()
        if not (tampered.tamper_line is not None):
            raise AssertionError()

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(
            Path(tmp) / "state.json",
            audit_path,
            config=RiskConfig(lease_ttl_sec=1.0),
        ))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1001.0)
        engine.handle(
            "/evaluate",
            {
                "intent": {
                    "strategy_id": "A",
                    "asset": "BTC",
                    "venue": "venue",
                    "collateral": "USDC",
                    "side": "long",
                    "desired_notional": 100.0,
                }
            },
            now=2000.0,
        )
        report = analyze_audit_log(audit_path)
        if not (report.sizing_shaved_pct == 0.0):
            raise AssertionError()
        if not (report.total_rejected_notional == 100.0):
            raise AssertionError()


def test_xray_top3_trim_and_no_losing_trades_flag() -> None:
    report = run_xray("all-positive", [0.01, 0.02, 0.03, 0.04, 0.05, 0.06], num_trials=1)
    if not ("NO_LOSING_TRADES_OBSERVED" in report.flags):
        raise AssertionError()
    if not (report.mean_without_top3 == (0.01 + 0.02 + 0.03) / 3.0):
        raise AssertionError()


def test_paper_stats_quantiles_are_ordered_for_small_samples() -> None:
    for size in (1, 2, 3, 20, 100):
        values = [float(index) for index in range(size)]
        stats = _stats(values)
        if not (stats["n"] == size):
            raise AssertionError()
        if not (stats["min"] <= stats["median"] <= stats["p95"] <= stats["max"]):
            raise AssertionError()
    two = _stats([1.0, 5.0])
    if not (two["p95"] == 4.8):
        raise AssertionError()
    if not (_stats([]) == {"n": 0}):
        raise AssertionError()


def test_paper_hourly_funding_keeps_ledger_gap_zero() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(3500.0)
        client = _ScriptedBookClient(clock, [100.0, 100.0, 100.0])
        engine, broker = _paper_engine(tmp, resources)
        entry_book = _paper_book(1001.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        _open_short(engine, broker, entry_book)
        session.broker = broker
        session.last_context = MarketContext(
            coin="BTC",
            received_at=3500.0,
            mark_px=100.0,
            mid_px=100.0,
            funding_hourly=0.0001,
            abs_funding_annual=0.0,
            open_interest=1.0,
            day_notional_volume=1.0,
            oi_to_volume=1.0,
            stress_mult=1.0,
            latency_ms=1.0,
            size_decimals=5,
        )
        session.last_context_at = 3500.0
        first_book = _paper_book(3500.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        if not (session._apply_hourly_funding(first_book) == 0.0):
            raise AssertionError()
        session.last_context = replace(session.last_context, received_at=3699.0)
        session.last_context_at = 3699.0
        second_book = _paper_book(3700.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        applied = session._apply_hourly_funding(second_book)
        expected_funding = 10.0 * 100.0 * 0.0001
        if not (abs(applied - expected_funding) < 1e-12):
            raise AssertionError()
        if not (abs(broker.funding_total - expected_funding) < 1e-12):
            raise AssertionError()
        if not (session.funding_fills == 1):
            raise AssertionError()
        _snapshot(
            engine,
            broker,
            second_book,
            "BTC",
            "A",
            1.0,
            1.0,
            3700.0,
        )
        sleeve = engine.core.sleeves["A"]
        if not (abs(broker.cash - sleeve.equity) < 1e-9):
            raise AssertionError()


def test_paper_volatility_refreshes_on_day_rollover() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(86_400.0)
        client = _ScriptedBookClient(clock, [100.0, 100.0])
        engine, broker = _paper_engine(tmp, resources)
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        before = engine.core.vols["BTC"].sigma_fast
        if not (session._observe_market_volatility(
            _paper_book(86_400.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        ) is None):
            raise AssertionError()
        observed = session._observe_market_volatility(
            _paper_book(172_800.0, 120.0, 120.1, ((120.0, 10.0),), ((120.1, 10.0),))
        )
        expected_return = 120.05 / 100.05 - 1.0
        if not (observed is not None and abs(observed - expected_return) < 1e-12):
            raise AssertionError()
        _snapshot(
            engine,
            broker,
            _paper_book(172_800.0, 120.0, 120.1, ((120.0, 10.0),), ((120.1, 10.0),)),
            "BTC",
            "A",
            1.0,
            1.0,
            172_800.0,
            asset_daily_return=observed,
        )
        if not (engine.core.vols["BTC"].sigma_fast != before):
            raise AssertionError()


def test_paper_end_of_run_rejects_backwards_exchange_time() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(1000.0)
        client = _ScriptedBookClient(clock, [100.0])
        engine, broker = _paper_engine(tmp, resources)
        entry_book = _paper_book(1001.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        _open_short(engine, broker, entry_book)
        session.broker = broker
        session.last_exchange_time_ms = int(1_000_000_000.0)
        clock.now = 1002.0
        with open(Path(tmp) / "ticks.jsonl", "w", encoding="utf-8") as ticks_file:
            session._close_at_end(ticks_file)
        if not (session.error is not None):
            raise AssertionError()
        if not ("backwards" in session.error):
            raise AssertionError()
        if not (session.broker.position is not None):
            raise AssertionError()


def test_paper_fetch_book_rejects_unsorted_levels() -> None:
    client = HyperliquidPublicClient(timeout_sec=1.0)
    bad_bids = {
        "coin": "BTC",
        "levels": [
            [{"px": "100.0", "sz": "1.0"}, {"px": "100.5", "sz": "1.0"}],
            [{"px": "101.0", "sz": "1.0"}],
        ],
        "time": 1_000_000,
    }
    with patch.object(HyperliquidPublicClient, "_post", return_value=(bad_bids, 1.0)):
        try:
            client.fetch_book("BTC")
        except ValueError as exc:
            if not ("descending" in str(exc)):
                raise AssertionError()
        else:
            raise AssertionError("unsorted bids must be rejected")
    bad_asks = {
        "coin": "BTC",
        "levels": [
            [{"px": "99.0", "sz": "1.0"}],
            [{"px": "101.0", "sz": "1.0"}, {"px": "100.5", "sz": "1.0"}],
        ],
        "time": 1_000_000,
    }
    with patch.object(HyperliquidPublicClient, "_post", return_value=(bad_asks, 1.0)):
        try:
            client.fetch_book("BTC")
        except ValueError as exc:
            if not ("ascending" in str(exc)):
                raise AssertionError()
        else:
            raise AssertionError("unsorted asks must be rejected")


def test_paper_session_rejects_non_finite_parameters() -> None:
    import argparse

    base = dict(
        coin="BTC",
        strategy_id="A",
        equity=10000.0,
        duration=900.0,
        poll_sec=2.0,
        context_sec=10.0,
        lookback_sec=300.0,
        max_hold_sec=120.0,
        fee_bps=5.0,
        horizon_days=1.0,
        seed_days=130,
        timeout_sec=10.0,
        stale_action_sec=10.0,
        book_freshness_sec=5.0,
        context_stale_sec=60.0,
        max_retries=3,
        backoff_base_sec=1.0,
        backoff_max_sec=8.0,
        out_dir="/tmp/does-not-matter",
        clean=False,
    )
    for field in ("duration", "poll_sec", "context_sec", "lookback_sec", "max_hold_sec"):
        args = argparse.Namespace(**{**base, field: float("nan")})
        try:
            run_paper_session(args)
        except ValueError as exc:
            if not (field in str(exc)):
                raise AssertionError()
        else:
            raise AssertionError(f"{field}=NaN must be rejected")


def test_adapter_consecutive_orders_and_adverse_short_slippage() -> None:
    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=1.0, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    exchange = _MockExchange(equity=10000.0, slippage_pct=0.001)
    guarded = GuardedExchange(
        exchange, core, strategy_id="A", venue="venue", collateral="USDC"
    )
    guarded.sync_snapshot({"BTC": 0.04}, now=1000.0)
    first = guarded.create_order("BTC", "long", 100.0, 100.0, now=1001.0)
    second = guarded.create_order("BTC", "long", 100.0, 100.0, now=1001.01)
    if not (first["fill"]["fill_price"] == 100.1):
        raise AssertionError()
    if not (second["fill"]["fill_price"] == 100.1):
        raise AssertionError()
    if not (core.clock_high_water == 1001.01):
        raise AssertionError()
    short = guarded.create_order("BTC", "short", 100.0, 100.0, now=1001.02)
    if not (short["fill"]["fill_price"] == 99.9):
        raise AssertionError()


def test_adapter_partial_close_does_not_count_for_canary() -> None:
    class PartialExchange:
        def fetch_total_equity(self) -> float:
            return 10000.0

        def fetch_positions(self) -> list[dict[str, object]]:
            return []

        def create_order(
            self,
            asset: str,
            side: str,
            qty: float,
            expected_price: float,
            reduce_only: bool,
        ) -> dict[str, object]:
            return {
                "status": "filled",
                "asset": asset,
                "side": side,
                "filled_qty": qty,
                "fill_price": expected_price,
                "realized_pnl": 0.0,
                "raw_return": 0.0,
                "released_unrealized_pnl": 0.0,
                "execution_id": "synthetic-1",
            }

    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=1.0, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    core.register_close_producer("test-exchange", "synthetic test")
    guarded = GuardedExchange(
        PartialExchange(), core, strategy_id="A", venue="venue", collateral="USDC",
        close_producer="test-exchange", close_sequence_for_execution=lambda execution_id: 1,
    )
    guarded.sync_snapshot({"BTC": 0.04}, now=1000.0)
    guarded.create_order("BTC", "long", 100.0, 100.0, now=1001.0)
    guarded.create_order(
        "BTC", "short", 50.0, 100.0, reduce_only=True, is_final_close=False, now=1001.01
    )
    if not (core.sleeves["A"].canary_trades == 0):
        raise AssertionError()
    try:
        guarded.create_order(
            "BTC", "long", 50.0, 100.0, is_final_close=True, now=1001.02
        )
    except ValueError:
        pass
    else:
        raise AssertionError("is_final_close without reduce_only must be rejected")


def test_cli_eval_rejects_non_finite_now_and_json() -> None:
    cli = ["-m", "inverse_fragility.cli"]
    with tempfile.TemporaryDirectory() as tmp:
        state_path = Path(tmp) / "state.json"
        init = subprocess.run(
            [sys.executable, *cli, "init", "--state", str(state_path), "--sleeve", "A:10000"],
            capture_output=True,
            text=True,
        )
        if not (init.returncode == 0):
            raise AssertionError(init.stderr)
        intent = json.dumps(
            {
                "strategy_id": "A",
                "asset": "BTC",
                "venue": "v",
                "collateral": "USDC",
                "side": "long",
                "desired_notional": 100.0,
            }
        )
        bad_now = subprocess.run(
            [
                sys.executable,
                *cli,
                "eval",
                "--state",
                str(state_path),
                "--intent",
                intent,
                "--now",
                "nan",
            ],
            capture_output=True,
            text=True,
        )
        if not (bad_now.returncode != 0):
            raise AssertionError()
        if not ("finite" in bad_now.stderr):
            raise AssertionError()
        raw_nan = intent.replace('"desired_notional": 100.0', '"desired_notional": NaN')
        bad_json = subprocess.run(
            [
                sys.executable,
                *cli,
                "eval",
                "--state",
                str(state_path),
                "--intent",
                raw_nan,
                "--now",
                "1234.0",
            ],
            capture_output=True,
            text=True,
        )
        if not (bad_json.returncode != 0):
            raise AssertionError()
        if not ("non-finite" in bad_json.stderr):
            raise AssertionError()


def test_cli_init_rejects_malformed_plan_and_sleeve() -> None:
    cli = ["-m", "inverse_fragility.cli"]
    with tempfile.TemporaryDirectory() as tmp:
        state_path = Path(tmp) / "state.json"
        plan_path = Path(tmp) / "plan.json"
        plan_path.write_text("[]", encoding="utf-8")
        bad_plan = subprocess.run(
            [
                sys.executable,
                *cli,
                "init",
                "--state",
                str(state_path),
                "--sleeve",
                "A:10000",
                "--plan",
                str(plan_path),
            ],
            capture_output=True,
            text=True,
        )
        if not (bad_plan.returncode != 0):
            raise AssertionError()
        if not ("plan must be a JSON object" in bad_plan.stderr):
            raise AssertionError()
        plan_path.write_text(json.dumps({"deploy": True, "config": []}), encoding="utf-8")
        bad_config = subprocess.run(
            [
                sys.executable,
                *cli,
                "init",
                "--state",
                str(state_path),
                "--sleeve",
                "A:10000",
                "--plan",
                str(plan_path),
            ],
            capture_output=True,
            text=True,
        )
        if not (bad_config.returncode != 0):
            raise AssertionError()
        if not ("plan.config" in bad_config.stderr):
            raise AssertionError()
        bad_sleeve = subprocess.run(
            [sys.executable, *cli, "init", "--state", str(state_path), "--sleeve", "A10000"],
            capture_output=True,
            text=True,
        )
        if not (bad_sleeve.returncode != 0):
            raise AssertionError()
        if not ("id:equity" in bad_sleeve.stderr):
            raise AssertionError()


def test_seed_returns_is_atomic_and_sidecar_restores_pre_state() -> None:
    core = _fresh_core()
    core.observe_returns("BTC", [0.05, 0.08])
    before = asdict(core.vols["BTC"])
    for bad in ([0.05, 0.08, float("nan")], [0.05, True], [0.05, "bad"]):
        try:
            core.observe_returns("BTC", bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"observe_returns accepted {bad!r}")
        if not (asdict(core.vols["BTC"]) == before):
            raise AssertionError()

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        state_path = Path(tmp) / "state.json"
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(state_path, audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        code, _ = engine.handle(
            "/seed_returns", {"asset": "BTC", "returns": [0.05, 0.08]}, now=1000.5
        )
        if not (code == 200):
            raise AssertionError()
        before_state = engine.core.dump_state()
        for bad in ([0.05, 0.08, float("nan")], [0.05, True]):
            code, payload = engine.handle(
                "/seed_returns", {"asset": "BTC", "returns": bad}, now=1001.0
            )
            if not (code == 400):
                raise AssertionError(payload)
            if not (engine.core.dump_state() == before_state):
                raise AssertionError()
        with open(audit_path, "r", encoding="utf-8") as handle:
            events = [json.loads(line)["event"] for line in handle if line.strip()]
        if not (events.count("seed_returns_rejected") == 2):
            raise AssertionError()
        if not (analyze_audit_log(audit_path).chain_valid is True):
            raise AssertionError()


def test_recon_mismatch_roundtrip_legacy_and_strict_state_json() -> None:
    core = _fresh_core()
    core.recon_mismatch = True
    core.fault_halted = True
    core.fault_reason = "TEST_FAULT"
    raw = core.dump_state()
    if not (json.loads(raw)["recon_mismatch"] is True):
        raise AssertionError()
    loaded = RiskCore.load_state(raw)
    if not (loaded.recon_mismatch is True):
        raise AssertionError()
    if not (loaded.fault_halted is True):
        raise AssertionError()
    if not (loaded.fault_reason == "TEST_FAULT"):
        raise AssertionError()

    legacy = json.loads(raw)
    legacy.pop("recon_mismatch")
    legacy.pop("fault_halted")
    legacy.pop("fault_reason")
    legacy["schema_version"] = 7
    legacy_loaded = RiskCore.load_state(json.dumps(legacy))
    if not (legacy_loaded.recon_mismatch is True):
        raise AssertionError()
    if not (legacy_loaded.fault_halted is True):
        raise AssertionError()
    if not (legacy_loaded.unverified_capital_history is True):
        raise AssertionError()

    for bad_value in (1, "true", None):
        bad = {**json.loads(raw), "recon_mismatch": bad_value}
        try:
            RiskCore.load_state(json.dumps(bad))
        except ValueError:
            pass
        else:
            raise AssertionError(f"load_state accepted recon_mismatch={bad_value!r}")

    with_nan = raw[:-1] + ', "extra": NaN}'
    try:
        RiskCore.load_state(with_nan)
    except ValueError:
        pass
    else:
        raise AssertionError("load_state accepted a bare NaN JSON constant")


def test_malformed_snapshot_fill_persists_halt_across_restart() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        state_path = Path(tmp) / "state.json"
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(state_path, audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1001.0)
        code, payload = engine.handle(
            "/snapshot", {"total_equity": -5.0, "positions": []}, now=1002.0
        )
        if not (code == 400):
            raise AssertionError(payload)
        if not (engine.core.recon_mismatch is True):
            raise AssertionError()

        engine.close()
        restarted = resources.enter_context(SidecarEngine(state_path, audit_path))
        if not (restarted.core.recon_mismatch is True):
            raise AssertionError()
        if not (restarted.core.fault_halted is True):
            raise AssertionError()
        code, payload = restarted.handle(
            "/snapshot", {"total_equity": 10000.0, "positions": []}, now=1003.0
        )
        if not (code == 200):
            raise AssertionError(payload)
        if not (restarted.core.recon_mismatch is False):
            raise AssertionError()
        restarted.close()
        with SidecarEngine(state_path, audit_path) as checked:
            if not (checked.core.recon_mismatch is False):
                raise AssertionError()

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        state_path = Path(tmp) / "state.json"
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(state_path, audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1001.0)
        code, _ = engine.handle(
            "/fill",
            {"strategy_id": "A", "realized_pnl": float("nan"), "raw_return": 0.0},
            now=1002.0,
        )
        if not (code == 400):
            raise AssertionError()
        engine.close()
        with SidecarEngine(state_path, audit_path) as checked:
            if not (checked.core.recon_mismatch is True):
                raise AssertionError()


def test_reject_malformed_audit_io_failure_returns_500() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        state_path = Path(tmp) / "state.json"
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(state_path, audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1001.0)
        with patch.object(engine, "_audit", side_effect=OSError("disk full")):
            code, payload = engine.reject_malformed("/snapshot", "bad json")
        if not (code == 500):
            raise AssertionError(payload)
        if not ("error" in payload):
            raise AssertionError()
        if not (engine.core.recon_mismatch is True):
            raise AssertionError()
        if not (analyze_audit_log(audit_path).chain_valid is True):
            raise AssertionError()
        if not (engine.startup_integrity_halt == "RUNTIME_IO_FAILURE"):
            raise AssertionError()
        engine.close()
        engine = resources.enter_context(SidecarEngine(state_path, audit_path))

        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(engine))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            with patch.object(engine, "_audit", side_effect=OSError("disk full")):
                connection = http.client.HTTPConnection(host, port, timeout=3.0)
                raw = b"{not json"
                connection.putrequest("POST", "/snapshot", skip_accept_encoding=True)
                connection.putheader("Content-Length", str(len(raw)))
                connection.endheaders()
                connection.send(raw)
                response = connection.getresponse()
                body = json.loads(response.read() or b"{}")
                status = response.status
                connection.close()
            if not (status == 503):
                raise AssertionError(body)
            if not ("error" in body):
                raise AssertionError()
            connection = http.client.HTTPConnection(host, port, timeout=3.0)
            connection.request("POST", "/snapshot", body=b"{not json")
            response = connection.getresponse()
            if not (response.status == 503):
                raise AssertionError()
            if not (json.loads(response.read())["reason"] == "AUDIT_STATE_COMMIT_INCOMPLETE"):
                raise AssertionError()
            connection.close()
            connection = http.client.HTTPConnection(host, port, timeout=3.0)
            connection.request("GET", "/health")
            response = connection.getresponse()
            if not (response.status == 200):
                raise AssertionError()
            response.read()
            connection.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)


def _canary_engine(tmp: str, resources: ExitStack) -> tuple[SidecarEngine, Path]:
    audit_path = Path(tmp) / "audit.jsonl"
    engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
    engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
    engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1001.0)
    return engine, audit_path


def test_forensics_counts_first_fill_canary_entry() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        engine, audit_path = _canary_engine(tmp, resources)
        code, decision = engine.handle("/evaluate", {"intent": {
            "strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC",
            "side": "long", "desired_notional": 100.0,
        }}, now=1001.5)
        if not (code == 200 and decision["order_id"]):
            raise AssertionError()
        code, payload = engine.handle(
            "/fill",
            {
                "strategy_id": "A",
                "order_id": decision["order_id"],
                "filled_notional": decision["approved_notional"] * 1.4,
                "realized_pnl": 0.0,
                "raw_return": 0.0,
                "is_close": False,
                "counts_for_canary": False,
                "expected_price": 100.0,
                "actual_price": 140.0,
                "asset": "BTC",
                "side": "long",
            },
            now=1002.0,
        )
        if not (code == 200):
            raise AssertionError(payload)
        if not (engine.core.sleeves["A"].in_canary is True):
            raise AssertionError()
        if not (analyze_audit_log(audit_path).canary_fill_entries == 1):
            raise AssertionError()

        # A second fill while already in Canary is not a new entry.
        engine.handle(
            "/fill",
            {
                "strategy_id": "A",
                "realized_pnl": 0.0,
                "raw_return": 0.0,
                "is_close": False,
                "counts_for_canary": False,
                "cashflow_producer": "test-funding",
                "cashflow_sequence": 1,
            },
            now=1003.0,
        )
        if not (analyze_audit_log(audit_path).canary_fill_entries == 1):
            raise AssertionError()


def test_forensics_does_not_count_preexisting_canary_fill() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        engine, audit_path = _canary_engine(tmp, resources)
        engine.core.sleeves["A"].in_canary = True
        code, payload = engine.handle(
            "/evaluate",
            {
                "intent": {
                    "strategy_id": "A",
                    "asset": "BTC",
                    "venue": "venue",
                    "collateral": "USDC",
                    "side": "long",
                    "desired_notional": 10.0,
                }
            },
            now=1002.0,
        )
        if not (code == 200):
            raise AssertionError(payload)
        if not (payload["action"] == "CANARY"):
            raise AssertionError()
        engine.handle(
            "/fill",
            {
                "order_id": payload["order_id"],
                "filled_notional": payload["approved_notional"],
                "strategy_id": "A",
                "realized_pnl": 0.0,
                "raw_return": 0.0,
                "is_close": False,
                "counts_for_canary": False,
            },
            now=1003.0,
        )
        report = analyze_audit_log(audit_path)
        if not (report.canary_triggers == 1):
            raise AssertionError()
        if not (report.canary_fill_entries == 0):
            raise AssertionError()


def test_paper_volatility_returns_only_new_observation() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(86_400.0)
        client = _ScriptedBookClient(clock, [100.0, 100.0])
        engine, broker = _paper_engine(tmp, resources)
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        if not (session._observe_market_volatility(
                _paper_book(86_400.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
            )
            is None):
            raise AssertionError()
        rollover_book = _paper_book(
            172_800.0, 120.0, 120.1, ((120.0, 10.0),), ((120.1, 10.0),)
        )
        observed = session._observe_market_volatility(rollover_book)
        if not (observed is not None):
            raise AssertionError()
        _snapshot(engine, broker, rollover_book, "BTC", "A", 1.0, 1.0, 172_800.0, observed)
        sigma_fast = engine.core.vols["BTC"].sigma_fast
        sigma_slow = engine.core.vols["BTC"].sigma_slow
        for step in range(1, 11):
            calm = _paper_book(
                172_800.0 + 2.0 * step, 120.0, 120.1, ((120.0, 10.0),), ((120.1, 10.0),)
            )
            if not (session._observe_market_volatility(calm) is None):
                raise AssertionError()
            _snapshot(
                engine, broker, calm, "BTC", "A", 1.0, 1.0, calm.received_at, None
            )
        if not (engine.core.vols["BTC"].sigma_fast == sigma_fast):
            raise AssertionError()
        if not (engine.core.vols["BTC"].sigma_slow == sigma_slow):
            raise AssertionError()
        if not (session.latest_daily_return == observed):
            raise AssertionError()


def test_paper_volatility_detects_upside_shock_under_stress() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(86_400.0)
        client = _ScriptedBookClient(clock, [100.0, 100.0])
        engine, broker = _paper_engine(tmp, resources)
        engine.core.market_stress_mult = 2.5
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        base = _paper_book(86_400.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        if not (session._observe_market_volatility(base) is None):
            raise AssertionError()
        rally = _paper_book(86_410.0, 110.0, 110.1, ((110.0, 10.0),), ((110.1, 10.0),))
        up_shock = session._observe_market_volatility(rally)
        if not (up_shock is not None):
            raise AssertionError()
        if not (abs(up_shock - (rally.mid / base.mid - 1.0)) < 1e-12):
            raise AssertionError()

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(86_400.0)
        client = _ScriptedBookClient(clock, [100.0, 100.0])
        engine, broker = _paper_engine(tmp, resources)
        engine.core.market_stress_mult = 2.5
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        base = _paper_book(86_400.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        if not (session._observe_market_volatility(base) is None):
            raise AssertionError()
        crash = _paper_book(86_410.0, 90.0, 90.1, ((90.0, 10.0),), ((90.1, 10.0),))
        down_shock = session._observe_market_volatility(crash)
        if not (down_shock is not None):
            raise AssertionError()
        if not (abs(down_shock - (1.0 - crash.mid / base.mid)) < 1e-12):
            raise AssertionError()


def test_paper_partial_exit_final_fill_reports_full_trade_raw_return() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        engine, broker = _paper_engine(tmp, resources)
        entry_book = _paper_book(1001.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        _open_short(engine, broker, entry_book)
        code, _ = engine.handle(
            "/fill",
            {
                "strategy_id": "A",
                "realized_pnl": 0.25,
                "raw_return": 0.0,
                "is_close": False,
                "counts_for_canary": False,
                "cashflow_producer": "test-funding",
                "cashflow_sequence": 1,
            },
            now=1001.5,
        )
        if not (code == 200):
            raise AssertionError()
        broker.apply_funding(0.25)
        position = broker.position
        if not (position is not None):
            raise AssertionError()
        initial_notional = position.initial_notional

        thin_book = _paper_book(1002.0, 101.0, 101.1, ((101.0, 10.0),), ((101.0, 3.0),))
        remaining, trade, fill_info = _apply_test_exit(
            engine, broker, thin_book, thin_book.mid, "BTC", "A", 0.0005, "TEST", 1.0
        )
        if not (remaining is not None and trade is None and fill_info["partial"] is True):
            raise AssertionError()
        deep_book = _paper_book(1003.0, 99.0, 99.1, ((99.0, 10.0),), ((99.0, 10.0),))
        remaining, trade, fill_info = _apply_test_exit(
            engine, broker, deep_book, deep_book.mid, "BTC", "A", 0.0005, "TEST", 1.0
        )
        if not (remaining is None and trade is not None):
            raise AssertionError()
        if not (trade["exit_fill_count"] == 2):
            raise AssertionError()
        if not (trade["partial_exit_fill_count"] == 1):
            raise AssertionError()

        with open(Path(tmp) / "audit.jsonl", "r", encoding="utf-8") as handle:
            fills = [json.loads(line) for line in handle if line.strip()]
        fills = [rec for rec in fills if rec["event"] == "fill" and rec["is_close"]]
        if not (len(fills) == 2):
            raise AssertionError()
        if not (fills[0]["raw_return"] == 0.0):
            raise AssertionError()
        expected = trade["net_pnl"] / initial_notional
        if not (abs(fills[-1]["raw_return"] - expected) < 1e-6):
            raise AssertionError()
        if not (abs(broker.cash - engine.core.sleeves["A"].equity) < 1e-9):
            raise AssertionError()


def test_paper_funding_fill_failure_leaves_broker_ledger_untouched() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        clock = _FakeClock(3500.0)
        client = _ScriptedBookClient(clock, [100.0, 100.0, 100.0])
        engine, broker = _paper_engine(tmp, resources)
        entry_book = _paper_book(1001.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        session = PaperSession(
            engine,
            client,
            _paper_config(tmp),
            Path(tmp) / "ticks.jsonl",
            clock=clock,
            sleep=clock.sleep,
        )
        _open_short(engine, broker, entry_book)
        session.broker = broker
        session.last_context = MarketContext(
            coin="BTC",
            received_at=3500.0,
            mark_px=100.0,
            mid_px=100.0,
            funding_hourly=0.0001,
            abs_funding_annual=0.0,
            open_interest=1.0,
            day_notional_volume=1.0,
            oi_to_volume=1.0,
            stress_mult=1.0,
            latency_ms=1.0,
            size_decimals=5,
        )
        session.last_context_at = 3500.0
        first_book = _paper_book(3500.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        if not (session._apply_hourly_funding(first_book) == 0.0):
            raise AssertionError()
        session.last_context = replace(session.last_context, received_at=3699.0)
        session.last_context_at = 3699.0
        cash_before = broker.cash
        funding_before = broker.funding_total
        position_funding_before = broker.position.funding_cashflow
        second_book = _paper_book(3700.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
        real_handle = engine.handle

        def failing_handle(route: str, body: dict, *, now: float | None = None):
            if route == "/fill":
                return 500, {"error": "simulated fill failure"}
            return real_handle(route, body, now=now)

        with patch.object(engine, "handle", side_effect=failing_handle):
            try:
                session._apply_hourly_funding(second_book)
            except RuntimeError as exc:
                if not ("funding fill rejected" in str(exc)):
                    raise AssertionError()
            else:
                raise AssertionError("funding fill failure was not surfaced")
        if not (broker.cash == cash_before):
            raise AssertionError()
        if not (broker.funding_total == funding_before):
            raise AssertionError()
        if not (broker.position.funding_cashflow == position_funding_before):
            raise AssertionError()
        if not (session.funding_fills == 0):
            raise AssertionError()


def test_paper_public_client_rejects_nonfinite_json() -> None:
    class _Response:
        status = 200

        def read(self, amt: int = -1) -> bytes:
            return b'{"status": NaN}'

        def getheader(self, name: str) -> None:
            return None

    class _Connection:
        def request(self, *args: object, **kwargs: object) -> None:
            return None

        def getresponse(self) -> _Response:
            return _Response()

        def close(self) -> None:
            return None

    client = HyperliquidPublicClient(timeout_sec=1.0, max_retries=0)
    with patch.object(client, "_connection", return_value=_Connection()):
        try:
            client._post({"type": "status"})
        except RuntimeError as exc:
            if not ("invalid JSON" in str(exc)):
                raise AssertionError()
        else:
            raise AssertionError("client accepted a bare NaN JSON response")


class _SummaryClient:
    """Offline stand-in for the public client used by run_paper_session."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.request_count = 3
        self.request_attempt_count = 3
        self.retry_count = 0
        self.reconnect_count = 0
        self.last_latency_ms = 1.0

    def close(self) -> None:
        return None

    def fetch_status(self) -> dict:
        return {"status": "ok", "specialStatuses": []}

    def fetch_daily_candles(self, coin: str, days: int = 130):
        candles = []
        for index in range(days + 2):
            candles.append(
                {
                    "t": index * 86_400_000,
                    "T": (index + 1) * 86_400_000,
                    "o": "100.0",
                    "c": "101.0",
                    "h": "102.0",
                    "l": "99.0",
                    "v": "1.0",
                    "n": 10,
                }
            )
        return candles, 1.0

    def fetch_context(self, coin: str) -> MarketContext:
        now = time.time()
        return MarketContext(
            coin=coin,
            received_at=now,
            mark_px=100.0,
            mid_px=100.0,
            funding_hourly=0.0,
            abs_funding_annual=0.0,
            open_interest=1.0,
            day_notional_volume=1.0,
            oi_to_volume=1.0,
            stress_mult=1.0,
            latency_ms=1.0,
            size_decimals=5,
        )

    def fetch_book(self, coin: str) -> BookSnapshot:
        now = time.time()
        return BookSnapshot(
            coin=coin,
            exchange_time_ms=int(now * 1000),
            received_at=now,
            bid=99.95,
            ask=100.05,
            mid=100.0,
            spread_bps=10.0,
            bids=((99.95, 10.0),),
            asks=((100.05, 10.0),),
            latency_ms=1.0,
        )


def test_paper_summary_includes_canary_fill_entries() -> None:
    import argparse
    from inverse_fragility import hyperliquid_paper

    with tempfile.TemporaryDirectory() as tmp:
        args = argparse.Namespace(
            coin="BTC",
            strategy_id="A",
            equity=10000.0,
            duration=0.3,
            poll_sec=0.05,
            context_sec=100.0,
            lookback_sec=1.0,
            max_hold_sec=100.0,
            fee_bps=5.0,
            horizon_days=1.0,
            seed_days=30,
            timeout_sec=1.0,
            stale_action_sec=10.0,
            book_freshness_sec=5.0,
            context_stale_sec=60.0,
            max_retries=0,
            backoff_base_sec=0.01,
            backoff_max_sec=0.02,
            out_dir=str(Path(tmp) / "run"),
            clean=True,
        )
        with patch.object(hyperliquid_paper, "HyperliquidPublicClient", _SummaryClient):
            summary = hyperliquid_paper.run_paper_session(args)
        if not ("canary_fill_entries" in summary["risk"]):
            raise AssertionError()
        if not (summary["risk"]["canary_fill_entries"] == summary["forensics"]["canary_fill_entries"]):
            raise AssertionError()


def test_reference_bot_short_exit_fee_uses_exit_notional() -> None:
    # A profitable short exits with less notional than it entered.
    gross_r, exit_notional, entry_fee, exit_fee, net_r = _trend_exit_accounting(
        "short", 1000.0, 100.0, 50.0, 0.001
    )
    if not (abs(gross_r - 0.5) < 1e-12):
        raise AssertionError()
    if not (abs(exit_notional - 500.0) < 1e-12):
        raise AssertionError()
    if not (abs(entry_fee - 0.5) < 1e-12):
        raise AssertionError()
    if not (abs(exit_fee - 0.25) < 1e-12):
        raise AssertionError()
    if not (abs(net_r - (500.0 - 0.5 - 0.25) / 1000.0) < 1e-12):
        raise AssertionError()

    # A losing short that doubles in price must still pay a positive exit fee.
    gross_r, exit_notional, entry_fee, exit_fee, net_r = _trend_exit_accounting(
        "short", 1000.0, 100.0, 200.0, 0.001
    )
    if not (abs(gross_r + 1.0) < 1e-12):
        raise AssertionError()
    if not (abs(exit_notional - 2000.0) < 1e-12):
        raise AssertionError()
    if not (abs(exit_fee - 1.0) < 1e-12):
        raise AssertionError()
    if not (abs(net_r - (-1000.0 - 0.5 - 1.0) / 1000.0) < 1e-12):
        raise AssertionError()

    # Longs keep the same formula: exit notional equals qty * exit price.
    gross_r, exit_notional, entry_fee, exit_fee, net_r = _trend_exit_accounting(
        "long", 1000.0, 100.0, 150.0, 0.001
    )
    if not (abs(gross_r - 0.5) < 1e-12):
        raise AssertionError()
    if not (abs(exit_notional - 1500.0) < 1e-12):
        raise AssertionError()
    if not (abs(exit_fee - 0.75) < 1e-12):
        raise AssertionError()


def test_cli_init_rejects_non_boolean_plan_flags() -> None:
    cli = ["-m", "inverse_fragility.cli"]
    config = asdict(RiskConfig())
    with tempfile.TemporaryDirectory() as tmp:
        state_path = Path(tmp) / "state.json"
        plan_path = Path(tmp) / "plan.json"
        for plan in (
            {"deploy": "false", "config": config},
            {"deploy": 1, "config": config},
            {"deploy": True, "start_in_canary": "false", "config": config},
            {"deploy": True, "start_in_canary": 1, "config": config},
        ):
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            result = subprocess.run(
                [
                    sys.executable,
                    *cli,
                    "init",
                    "--state",
                    str(state_path),
                    "--sleeve",
                    "A:10000",
                    "--plan",
                    str(plan_path),
                ],
                capture_output=True,
                text=True,
            )
            if not (result.returncode != 0):
                raise AssertionError(plan)
            if not ("must be a boolean" in result.stderr):
                raise AssertionError((plan, result.stderr))
        if not (not state_path.exists()):
            raise AssertionError()


def test_sidecar_rejected_routes_preserve_runtime_state() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle(
            "/snapshot",
            {
                "total_equity": 10000.0,
                "positions": [
                    {
                        "strategy_id": "A",
                        "asset": "BTC",
                        "venue": "venue",
                        "collateral": "USDC",
                        "side": "long",
                        "notional": 100.0,
                    }
                ],
                "sleeve_unrealized_pnl": {"A": 0.0},
                "market_stress_mult": 1.5,
            },
            now=1001.0,
        )
        code, decision = engine.handle(
            "/evaluate",
            {
                "intent": {
                    "strategy_id": "A",
                    "asset": "BTC",
                    "venue": "venue",
                    "collateral": "USDC",
                    "side": "long",
                    "desired_notional": 100.0,
                }
            },
            now=1002.0,
        )
        if not (code == 200 and decision["order_id"]):
            raise AssertionError()
        before = engine.core.snapshot_runtime_state()
        rejected = [
            ("/cancel", {"order_id": 123}),
            ("/config", {"updates": {"min_s_price": "bad"}}),
            ("/capital_flow", {"strategy_id": "missing", "delta_amount": -1.0,
                               "capital_flow_producer": "test", "capital_flow_sequence": 1}),
            ("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}),
            ("/seed_returns", {"asset": "BTC", "returns": [0.1, float("nan")]}),
        ]
        fault_expected = False
        for route, body in rejected:
            code, payload = engine.handle(route, body, now=1003.0)
            if not (code == 400):
                raise AssertionError((route, payload))
            after = engine.core.snapshot_runtime_state()
            for key in (
                "positions",
                "in_flight",
                "last_snapshot_ts",
                "market_stress_mult",
                "sleeves",
                "vols",
                "cfg",
                "clock_high_water",
            ):
                if not (after[key] == before[key]):
                    raise AssertionError((route, key))
            fault_expected = fault_expected or route == "/capital_flow"
            if not (after["fault_halted"] is fault_expected):
                raise AssertionError()


def test_sidecar_concurrent_http_clock_is_lock_ordered() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1001.0)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(engine))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        errors: list[BaseException] = []

        def worker(worker_id: int) -> None:
            try:
                for _ in range(8):
                    connection = http.client.HTTPConnection(host, port, timeout=3.0)
                    connection.request("GET", "/health")
                    response = connection.getresponse()
                    if not (response.status == 200):
                        raise AssertionError()
                    response.read()
                    connection.close()
                    connection = http.client.HTTPConnection(host, port, timeout=3.0)
                    body = json.dumps({"total_equity": 10000.0, "positions": []})
                    connection.request(
                        "POST",
                        "/snapshot",
                        body=body,
                        headers={"Content-Type": "application/json"},
                    )
                    response = connection.getresponse()
                    if not (response.status == 200):
                        raise AssertionError()
                    response.read()
                    connection.close()
                    connection = http.client.HTTPConnection(host, port, timeout=3.0)
                    intent = {
                        "intent": {
                            "strategy_id": "A",
                            "asset": "BTC",
                            "venue": "venue",
                            "collateral": "USDC",
                            "side": "long",
                            "desired_notional": 10.0,
                        }
                    }
                    connection.request(
                        "POST",
                        "/evaluate",
                        body=json.dumps(intent),
                        headers={"Content-Type": "application/json"},
                    )
                    response = connection.getresponse()
                    decision = json.loads(response.read())
                    if not (response.status == 200):
                        raise AssertionError(decision)
                    connection.close()
                    oid = decision.get("order_id")
                    if oid and worker_id % 2:
                        connection = http.client.HTTPConnection(host, port, timeout=3.0)
                        connection.request(
                            "POST",
                            "/fill",
                            body=json.dumps(
                                {
                                    "order_id": oid,
                                    "filled_notional": decision["approved_notional"],
                                    "strategy_id": "A",
                                    "realized_pnl": 0.0,
                                    "raw_return": 0.0,
                                    "is_close": False,
                                    "counts_for_canary": False,
                                    "asset": "BTC",
                                    "side": "long",
                                }
                            ),
                            headers={"Content-Type": "application/json"},
                        )
                        response = connection.getresponse()
                        if not (response.status == 200):
                            raise AssertionError()
                        response.read()
                        connection.close()
                    elif oid:
                        connection = http.client.HTTPConnection(host, port, timeout=3.0)
                        connection.request(
                            "POST",
                            "/cancel",
                            body=json.dumps({"order_id": oid}),
                            headers={"Content-Type": "application/json"},
                        )
                        response = connection.getresponse()
                        if not (response.status == 200):
                            raise AssertionError()
                        response.read()
                        connection.close()
            except BaseException as exc:
                errors.append(exc)

        workers = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for worker_thread in workers:
            worker_thread.start()
        for worker_thread in workers:
            worker_thread.join(timeout=20.0)
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
        if not (not errors):
            raise AssertionError(errors)
        report = analyze_audit_log(Path(tmp) / "audit.jsonl")
        if not (report.chain_valid is True):
            raise AssertionError()
        if not (report.clock_skew_rejects == 0):
            raise AssertionError()
        if not (engine.core.recon_mismatch is False):
            raise AssertionError()
        if not (engine.core.fault_halted is False):
            raise AssertionError()


def test_sticky_fault_halt_survives_snapshot_and_requires_ack() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1001.0)
        code, _ = engine.handle(
            "/fill",
            {"strategy_id": "A", "realized_pnl": float("nan"), "raw_return": 0.0},
            now=1002.0,
        )
        if not (code == 400):
            raise AssertionError()
        if not (engine.core.fault_halted is True):
            raise AssertionError()
        code, _ = engine.handle(
            "/snapshot", {"total_equity": 10000.0, "positions": []}, now=1003.0
        )
        if not (code == 200):
            raise AssertionError()
        if not (engine.core.fault_halted is True):
            raise AssertionError()
        intent = {
            "strategy_id": "A",
            "asset": "BTC",
            "venue": "venue",
            "collateral": "USDC",
            "side": "long",
            "desired_notional": 10.0,
        }
        code, decision = engine.handle("/evaluate", {"intent": intent}, now=1004.0)
        if not (code == 200):
            raise AssertionError()
        if not (decision["reason"] == "FAULT_HALT_OPERATOR_RESET_REQUIRED"):
            raise AssertionError()
        code, decision = engine.handle(
            "/evaluate", {"intent": {**intent, "reduce_only": True}}, now=1005.0
        )
        if not (code == 200 and decision["reason"] == "REDUCE_ONLY_NO_MATCHING_POSITION"):
            raise AssertionError()
        code, _ = engine.handle("/acknowledge_fault", {"reason": ""}, now=1006.0)
        if not (code == 400):
            raise AssertionError()
        code, payload = engine.handle(
            "/acknowledge_fault", {"reason": "operator reviewed ledger"}, now=1007.0
        )
        if not (code == 200):
            raise AssertionError(payload)
        if not (engine.core.fault_halted is False):
            raise AssertionError()
        code, decision = engine.handle("/evaluate", {"intent": intent}, now=1008.0)
        if not (code == 200):
            raise AssertionError()
        if not (decision["reason"] != "FAULT_HALT_OPERATOR_RESET_REQUIRED"):
            raise AssertionError()


def test_risk_root_normalization_and_high_floor_ratio() -> None:
    core = RiskCore(RiskConfig(initial_floor_ratio=0.99, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    core.on_snapshot(1000.0, 10000.0, [], {"BTC": 0.04})
    if not (core.sleeves["A"].in_canary is False):
        raise AssertionError()
    if not (core._fault_keys("BTC", "venue", "USDC", ("ETH",)) == core._fault_keys(
        "BTC", "venue", "USDC", ("root:ETH",)
    )):
        raise AssertionError()
    if not ("root:root:ETH" not in core._fault_keys("BTC", "venue", "USDC", ("root:ETH",))):
        raise AssertionError()


def test_price_capacity_handles_zero_hedge_alpha() -> None:
    core = RiskCore(RiskConfig(hedge_alpha=0.0, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    core.on_snapshot(1000.0, 10000.0, [], {"BTC": 0.04})
    decision = core.evaluate(
        TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0), now=1001.0
    )
    if not (decision.action in ("ALLOW", "RESIZE", "REJECT")):
        raise AssertionError()


def test_slippage_brake_uses_unstressed_volatility() -> None:
    core = RiskCore(RiskConfig(vol_floor=0.04, max_slippage_vol_mult=0.5))
    core.register_sleeve("A", 10000.0)
    core.on_snapshot(1000.0, 10000.0, [], {"BTC": 0.04}, market_stress_mult=3.0)
    decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 1000.0)
    if not (decision.order_id is not None):
        raise AssertionError()
    core.on_fill(
        decision.order_id,
        "A",
        0.0,
        0.0,
        1001.0,
        expected_price=100.0,
        actual_price=103.0,
        asset="BTC",
        side="long",
        is_close=False,
        counts_for_canary=False,
        filled_notional=decision.approved_notional * 1.03,
    )
    if not (core.sleeves["A"].in_canary is True):
        raise AssertionError()


def test_pending_config_activates_before_loosening_decision() -> None:
    cfg = RiskConfig(config_timelock_sec=100.0)
    core = RiskCore(cfg)
    core.register_sleeve("A", 10000.0)
    core.on_snapshot(1000.0, 10000.0, [])
    if not (core.request_config_update(replace(cfg, min_s_price=5.0), 1001.0).startswith(
        "TIMELOCKED"
    )):
        raise AssertionError()
    core.on_snapshot(1101.0, 10000.0, [])
    if not (core.cfg.min_s_price == 5.0):
        raise AssertionError()
    if not (core.request_config_update(replace(core.cfg, min_s_price=6.0), 1101.0) == (
        "APPLIED_IMMEDIATELY"
    )):
        raise AssertionError()


def test_forensics_cli_exit_codes() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1001.0)
        valid = subprocess.run(
            [sys.executable, "-m", "inverse_fragility.forensics", str(audit_path)],
            capture_output=True,
            text=True,
        )
        if not (valid.returncode == 0):
            raise AssertionError(valid.stderr)
        audit_path.write_text(
            audit_path.read_text(encoding="utf-8").replace("10000.0", "9000.0", 1),
            encoding="utf-8",
        )
        tampered = subprocess.run(
            [sys.executable, "-m", "inverse_fragility.forensics", str(audit_path)],
            capture_output=True,
            text=True,
        )
        if not (tampered.returncode == 1):
            raise AssertionError(tampered.stdout)


def test_xray_caps_safe_fraction_without_losing_trades() -> None:
    report = run_xray("all_positive", [0.01, 0.02, 0.015, 0.03, 0.012], num_trials=1)
    if not (report.safe_left_f <= 0.15):
        raise AssertionError()
    if not ("NO_LOSING_TRADES_OBSERVED" in report.flags):
        raise AssertionError()



def test_adapter_ambiguous_transport_keeps_reservation_and_halts() -> None:
    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=1.0, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    exchange = _MockExchange(equity=10000.0)
    guarded = GuardedExchange(exchange, core, strategy_id="A", venue="venue", collateral="USDC")
    guarded.sync_snapshot({"BTC": 0.04}, now=1000.0)
    exchange.fail_next = True
    try:
        guarded.create_order("BTC", "long", 100.0, 100.0, now=1001.0)
    except ConnectionError:
        pass
    else:
        raise AssertionError("ambiguous transport failure must propagate")
    if not (len(core.in_flight) == 1):
        raise AssertionError("ambiguous failures must keep the reservation")
    if not (core.fault_halted is True and core.recon_mismatch is True):
        raise AssertionError()
    if not ("AMBIGUOUS_TRANSPORT" in (core.fault_reason or "")):
        raise AssertionError()


def test_adapter_post_fill_reconciliation_failure_halts() -> None:
    class BadFillExchange:
        def fetch_total_equity(self) -> float:
            return 10000.0

        def fetch_positions(self) -> list[dict[str, object]]:
            return []

        def create_order(self, asset, side, qty, expected_price, reduce_only):
            return {"status": "filled", "asset": asset, "side": side, "filled_qty": qty,
                    "fill_price": float("nan"), "realized_pnl": 0.0, "raw_return": 0.0}

    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=1.0, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    guarded = GuardedExchange(
        BadFillExchange(), core, strategy_id="A", venue="venue", collateral="USDC"
    )
    guarded.sync_snapshot({"BTC": 0.04}, now=1000.0)
    try:
        guarded.create_order("BTC", "long", 100.0, 100.0, now=1001.0)
    except RuntimeError as exc:
        if not ("reconciliation" in str(exc)):
            raise AssertionError()
    else:
        raise AssertionError("post-fill reconciliation failure must surface")
    if not (core.fault_halted is True):
        raise AssertionError()
    if not ("POST_FILL_RECONCILIATION_FAILED" in (core.fault_reason or "")):
        raise AssertionError()


def test_adapter_forwards_horizon_and_risk_roots() -> None:
    class MetaExchange:
        def fetch_total_equity(self) -> float:
            return 10000.0

        def fetch_positions(self) -> list[dict[str, object]]:
            return [
                {
                    "asset": "ETH",
                    "side": "long",
                    "notional": 100.0,
                    "unrealized_pnl": 0.0,
                    "horizon_days": 3.0,
                    "risk_roots": ["ETH"],
                }
            ]

        def create_order(self, asset, side, qty, expected_price, reduce_only):
            raise TimeoutError("ambiguous transport")

    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=1.0, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    guarded = GuardedExchange(
        MetaExchange(), core, strategy_id="A", venue="venue", collateral="USDC"
    )
    guarded.sync_snapshot({"ETH": 0.04}, now=1000.0)
    if not (core.positions[0].risk_roots == ("ETH",)):
        raise AssertionError()
    if not (core.positions[0].horizon_days == 3.0):
        raise AssertionError()
    try:
        guarded.create_order(
            "ETH", "long", 100.0, 100.0, horizon_days=2.0, risk_roots=("ETH",), now=1001.0
        )
    except TimeoutError:
        pass
    else:
        raise AssertionError("ambiguous transport must propagate")
    (reservation,) = core.in_flight.values()
    if not (reservation.risk_roots == ("ETH",)):
        raise AssertionError()
    if not (reservation.horizon_days == 2.0):
        raise AssertionError()


def test_cli_forensics_exit_codes() -> None:
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        cli = ["-m", "inverse_fragility.cli"]
        valid = subprocess.run(
            [sys.executable, *cli, "forensics", str(audit_path)],
            capture_output=True,
            text=True,
        )
        if not (valid.returncode == 0):
            raise AssertionError(valid.stderr)
        audit_path.write_text(
            audit_path.read_text(encoding="utf-8").replace("10000.0", "9000.0", 1),
            encoding="utf-8",
        )
        tampered = subprocess.run(
            [sys.executable, *cli, "forensics", str(audit_path)],
            capture_output=True,
            text=True,
        )
        if not (tampered.returncode == 1):
            raise AssertionError(tampered.stdout)


def test_cli_eval_persists_fail_closed_state_on_rejected_snapshot() -> None:
    cli = ["-m", "inverse_fragility.cli"]
    with tempfile.TemporaryDirectory() as tmp:
        state_path = Path(tmp) / "state.json"
        init = subprocess.run(
            [sys.executable, *cli, "init", "--state", str(state_path), "--sleeve", "A:10000",
             "--now", "1000"],
            capture_output=True,
            text=True,
        )
        if not (init.returncode == 0):
            raise AssertionError(init.stderr)
        intent = json.dumps(
            {
                "strategy_id": "A", "asset": "BTC", "venue": "hyperliquid",
                "collateral": "USDC", "side": "long", "desired_notional": 100.0,
            }
        )
        good_snapshot = json.dumps(
            {"timestamp": 1001.0, "total_equity": 10000.0, "positions": []}
        )
        ok = subprocess.run(
            [sys.executable, *cli, "eval", "--state", str(state_path), "--intent", intent,
             "--snapshot", good_snapshot, "--now", "1001"],
            capture_output=True,
            text=True,
        )
        if not (ok.returncode == 0):
            raise AssertionError(ok.stderr)
        backwards = json.dumps(
            {"timestamp": 1000.0, "total_equity": 10000.0, "positions": []}
        )
        rejected = subprocess.run(
            [sys.executable, *cli, "eval", "--state", str(state_path), "--intent", intent,
             "--snapshot", backwards, "--now", "1001"],
            capture_output=True,
            text=True,
        )
        if not (rejected.returncode != 0):
            raise AssertionError()
        persisted = json.loads(state_path.read_text(encoding="utf-8"))
        if not (persisted["fault_halted"] is True):
            raise AssertionError()
        if not (persisted["recon_mismatch"] is True):
            raise AssertionError()


def test_lookthrough_shared_bulkhead_and_canonicalization() -> None:
    # An asset implicitly maps to its own look-through root, and all tokens are
    # canonicalised (upper-case, stripped), so a spot ``BTC`` position and a
    # derivative carrying ``risk_roots=(" btc ",)`` share one structural bucket.
    core = RiskCore(RiskConfig(min_s_price=5.0, max_s_struct=0.30, vol_floor=0.03))
    core.register_sleeve("defi", 10000.0)
    spot = Position("defi", "BTC", "venue", "USDC", "long", 2000.0)
    core.on_snapshot(
        100.0,
        10000.0,
        [spot],
        {"BTC": 0.03, "BTC_CARRY": 0.03},
        sleeve_unrealized_pnl={"defi": 0.0},
    )
    decision = core.evaluate(
        TradeIntent(
            "defi", "BTC_CARRY", "venue2", "USDT", "long", 2000.0, risk_roots=(" btc ",)
        ),
        now=101.0,
    )
    if not (decision.action == "RESIZE"):
        raise AssertionError(decision)
    if not (abs(decision.approved_notional - 1000.0) < 1.0):
        raise AssertionError()
    if not (abs(decision.s_struct - 0.30) < 1e-3):
        raise AssertionError()
    spot_keys = set(core._fault_keys("BTC", "venue", "USDC", ()))
    deriv_keys = set(core._fault_keys("BTC_CARRY", "venue2", "USDT", (" btc ",)))
    if not ("root:BTC" in spot_keys and "root:BTC" in deriv_keys):
        raise AssertionError()
    if not (spot_keys & deriv_keys):
        raise AssertionError("spot and look-through derivative must share a bucket")


def test_canary_geometric_compounding_and_sign_guard() -> None:
    # initial_floor_ratio == 1.0 traps every sleeve at birth with zero cushion.
    try:
        RiskConfig(initial_floor_ratio=1.0)
    except ValueError:
        pass
    else:
        raise AssertionError("initial_floor_ratio == 1.0 must be rejected")

    # A loss fill may not claim a positive return to unlock Canary.
    core = _fresh_core()
    sleeve = core.sleeves["A"]
    sleeve.in_canary = True
    sleeve.canary_entered_at = 1000.0
    try:
        _test_close(core,
            None, "A", realized_pnl=-5.0, raw_return=0.01, timestamp=1001.0,
            is_close=True, counts_for_canary=True,
        )
    except ValueError:
        pass
    else:
        raise AssertionError("contradictory realized_pnl/raw_return was accepted")
    if not (core.fault_halted is True):
        raise AssertionError()

    # Canary returns compound geometrically, not linearly: +10% twice == 21%.
    core = _fresh_core()
    sleeve = core.sleeves["A"]
    sleeve.in_canary = True
    sleeve.canary_entered_at = 1000.0
    for ts in (1001.0, 1002.0):
        position = Position("A", "BTC", "venue", "USDC", "long", 100.0)
        core.on_snapshot(ts, core.total_equity, [position], sleeve_unrealized_pnl={"A": 0.0})
        _test_close(core,
            None, "A", realized_pnl=10.0, raw_return=0.10, timestamp=ts,
            is_close=True, counts_for_canary=True,
        )
    if not (abs(sleeve.canary_cum_ret - 0.21) < 1e-9):
        raise AssertionError()


def test_forensics_rejects_duplicate_keys_and_noncanonical_lines() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        audit_path = Path(tmp) / "audit.jsonl"
        audit_path.write_text(
            '{"event": "fill", "realized_pnl": 1.0, "realized_pnl": 2.0}\n',
            encoding="utf-8",
        )
        report = analyze_audit_log(audit_path)
        if not (report.chain_valid is False):
            raise AssertionError()
        if not (report.tamper_line == 1):
            raise AssertionError()

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        audit_path = Path(tmp) / "audit.jsonl"
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", audit_path))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 1000.0}, now=1000.0)
        if not (analyze_audit_log(audit_path).chain_valid is True):
            raise AssertionError()
        text = audit_path.read_text(encoding="utf-8")
        # Re-formatting a line (extra whitespace) keeps the parsed dict and hash
        # identical but must still be flagged as a non-canonical raw-line edit.
        tampered = text.replace(",", ", ", 1)
        if not (tampered != text):
            raise AssertionError()
        audit_path.write_text(tampered, encoding="utf-8")
        report = analyze_audit_log(audit_path)
        if not (report.chain_valid is False):
            raise AssertionError()
        if not (report.tamper_line == 1):
            raise AssertionError()


def test_sidecar_auth_role_separation_and_unauth_dos_immunity() -> None:
    auth = AuthConfig(operator_token="op-secret", trader_token="tr-secret")
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        engine = resources.enter_context(SidecarEngine(Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"))
        engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(engine, auth))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address

        def post(path: str, body: bytes, token: str | None) -> tuple[int, dict]:
            headers = {"Content-Type": "application/json", "Content-Length": str(len(body))}
            if token is not None:
                headers["Authorization"] = f"Bearer {token}"
            connection = http.client.HTTPConnection(host, port, timeout=3.0)
            connection.request("POST", path, body=body, headers=headers)
            response = connection.getresponse()
            payload = json.loads(response.read() or b"{}")
            status = response.status
            connection.close()
            return status, payload

        try:
            snap = json.dumps({"total_equity": 10000.0, "positions": []}).encode("utf-8")
            # Unauthenticated malformed body must be rejected BEFORE parsing and
            # must not trip the engine's fail-closed fault halt (DoS immunity).
            if not (post("/snapshot", b"{not-json", None)[0] == 401):
                raise AssertionError()
            if not (engine.core.fault_halted is False):
                raise AssertionError()
            # Trader token may snapshot; operator token is not required here.
            if not (post("/snapshot", snap, "tr-secret")[0] == 200):
                raise AssertionError()
            # Trader token cannot reach an operator-only route.
            reg = json.dumps({"strategy_id": "B", "equity": 1000.0}).encode("utf-8")
            if not (post("/register_sleeve", reg, "tr-secret")[0] == 403):
                raise AssertionError()
            # Operator token may.
            if not (post("/register_sleeve", reg, "op-secret")[0] == 200):
                raise AssertionError()
            # Wrong token is rejected.
            if not (post("/snapshot", snap, "nope")[0] == 401):
                raise AssertionError()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)


def test_xray_block_bootstrap_small_kelly_and_safe_plan() -> None:
    from examples.pipeline_demo import derive_deployment_plan
    from inverse_fragility.xray import _bootstrap_ruin_prob, _search_kelly, run_xray

    # Clustered losses must not look safer than an i.i.d. reshuffle: the block
    # bootstrap preserves loss runs and reports a strictly higher ruin risk.
    clustered = [-0.25] * 5 + [0.06] * 45
    iid = _bootstrap_ruin_prob(clustered, 0.5, 0.25, n_sims=400, seed=7, block_length=1, horizon_trades=50)
    block = _bootstrap_ruin_prob(clustered, 0.5, 0.25, n_sims=400, seed=7, block_length=5, horizon_trades=50)
    if not (block > iid):
        raise AssertionError()

    # A small positive Kelly fraction (f* < 0.025) must be recovered, never
    # rounded down to 0.0 by a coarse grid.
    small_kelly = [0.22, -0.218] * 50
    f_star, growth = _search_kelly(small_kelly, 1.0)
    if not (0.0 < f_star < 0.025 and growth > 0.0):
        raise AssertionError()

    # derive_deployment_plan defaults to a safe structural cap, never 0.90.
    healthy = run_xray(
        "healthy", [0.02, -0.01, 0.03, 0.015, -0.005, 0.025, 0.01, -0.008] * 6,
        ruin_dd=0.25, num_trials=5,
    )
    plan = derive_deployment_plan(healthy, holding_period_days=1.0)
    if not (plan.config.max_s_struct <= 0.30):
        raise AssertionError()


def test_in_flight_survives_dump_and_load() -> None:
    core = _fresh_core()
    decision = core.evaluate(
        TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), now=1001.0
    )
    if not (decision.order_id and decision.order_id in core.in_flight):
        raise AssertionError()
    reborn = RiskCore.load_state(core.dump_state())
    if not (decision.order_id in reborn.in_flight):
        raise AssertionError("in_flight reservation lost on restart")
    if not (reborn.last_snapshot_ts is None):
        raise AssertionError("restart must stay fail-closed")
    reborn.on_snapshot(1002.0, 10000.0, [], {"BTC": 0.04})
    reborn.on_fill(
        decision.order_id, "A", realized_pnl=1.0, raw_return=0.01, timestamp=1002.0,
        filled_notional=decision.approved_notional,
        is_close=False, counts_for_canary=False,
    )
    if not (decision.order_id not in reborn.in_flight):
        raise AssertionError()


def test_hyperliquid_live_spread_feeds_stress() -> None:
    def book(bid: float, ask: float) -> dict:
        return {
            "coin": "BTC",
            "levels": [[{"px": f"{bid}", "sz": "10"}], [{"px": f"{ask}", "sz": "10"}]],
            "time": 1_000_000,
        }

    meta = [
        {"universe": [{"name": "BTC", "szDecimals": 5}]},
        [
            {
                "markPx": "100", "midPx": "100", "funding": "0.00001",
                "openInterest": "1000", "dayNtlVlm": "1000000",
            }
        ],
    ]
    books = iter([book(99.95, 100.05)] * 4 + [book(99.5, 100.5)])

    def fake_post(payload: dict) -> tuple:
        if payload["type"] == "l2Book":
            return next(books), 1.0
        return meta, 1.0

    client = HyperliquidPublicClient(timeout_sec=1.0, max_retries=0)
    with patch.object(client, "_post", side_effect=fake_post):
        for _ in range(4):
            client.observe_accepted_book(client.fetch_book("BTC"))
        normal = client.fetch_context("BTC")
        client.observe_accepted_book(client.fetch_book("BTC"))
        wide = client.fetch_context("BTC")
    if not (client.spread_history):
        raise AssertionError("observed spreads must be recorded")
    if not (wide.stress_mult > normal.stress_mult):
        raise AssertionError("live spread widening must raise the stress multiplier")


def run_hardening_tests() -> None:
    test_invalid_snapshots_fail_closed()
    test_invalid_and_duplicate_fills_fail_closed()
    test_slippage_is_side_aware()
    test_clock_skew_blocks_new_risk_but_not_exits()
    test_all_loosening_fields_are_timelocked()
    test_hedge_alpha_timelock_direction()
    test_clock_spoof_cannot_backdate_or_fast_forward_gates()
    test_closing_fill_releases_mark_without_double_count()
    test_multi_position_release_uses_explicit_leg_mark()
    test_canary_slippage_shock_restarts_probation()
    test_floor_breach_is_checked_on_partial_fills_and_empty_snapshot_marks()
    test_canary_unlock_respects_stricter_initial_floor()
    test_exact_price_capacity_and_huge_desired_notional()
    test_sub_cent_approval_is_rejected_without_reservation()
    test_non_positive_ledger_reconciles_against_confirmed_equity()
    test_clock_high_water_survives_restart()
    test_capital_flow_rebases_zero_equity_and_scales_vault_hwm()
    test_canary_reject_leaves_no_in_flight()
    test_opening_fill_does_not_count_for_canary()
    test_capital_flow_fail_closed()
    test_observe_returns_does_not_renew_lease()
    test_duplicate_sleeve_and_invalid_intent()
    test_invalid_config_and_restart_are_fail_closed()
    test_xray_rejects_non_finite_and_invalid_parameters()
    test_market_stress_rejects_non_finite_and_invalid_bounds()
    test_adapter_rejects_invalid_expected_price_without_reservation()
    test_forensics_rejects_unhashed_and_malformed_records()
    test_sidecar_stress_passthrough_and_fill_audit()
    test_sidecar_refuses_tampered_audit_and_rejected_inputs()
    test_sidecar_clock_authority_ignores_body_time()
    test_sidecar_malformed_routes_fail_closed_and_audit()
    test_sidecar_config_requires_snapshot_and_seed_returns_is_audited()
    test_sidecar_rejects_boolean_numeric_payloads()
    test_sidecar_http_boundaries_fail_closed_without_bricking_forensics()
    test_synthetic_book_fills_and_momentum()
    test_paper_entry_exit_accounting()
    test_paper_short_exit_uses_target_quantity_without_dust()
    test_paper_thin_book_partial_exit_retries_across_ticks()
    test_paper_independent_ledger_triggers_reconciliation_halt()
    test_paper_stale_pending_entry_expires_after_outage()
    test_paper_frozen_book_stops_lease_renewal()
    test_paper_normal_exit_uses_decision_mid_and_triggers_canary_on_gap()
    test_paper_stale_exit_preserves_reference_and_exposes_outage_gap()
    test_paper_end_of_run_records_decision_and_last_mid_ignores_error_tick()
    test_paper_end_of_run_retries_thin_book_partial()
    test_paper_http_client_retries_429_and_reuses_connection()
    test_canary_stale_snapshot_does_not_unlock_early()
    test_conservative_total_equity_blocks_unconfirmed_gain_inflation()
    test_suggest_vault_sweep_rejects_invalid_bounds()
    test_reduce_only_preserves_sub_cent_dust()
    test_load_state_rejects_malformed_shapes()
    test_public_validate_intent_api()
    test_cli_xray_negative_edge_writes_strict_json()
    test_sidecar_creates_nested_audit_parent()
    test_reference_bot_carry_exit_does_not_double_step_canary()
    test_paper_quantity_weighted_exit_slippage()
    test_paper_local_clock_survives_wall_clock_step_back()
    test_paper_seed_volatility_rejects_non_finite()
    test_canary_capacity_is_total_sleeve_exposure()
    test_entry_fill_is_counted_before_next_snapshot()
    test_sidecar_monotonic_clock_and_audit_hash_order()
    test_sidecar_http_clock_survives_wall_step_back()
    test_forensics_reports_clock_skew_rejects()
    test_adapter_multistrategy_upnl_and_reduce_only_release()
    test_reference_bot_linear_short_pnl()
    test_cli_init_now_is_deterministic()
    test_paper_context_refresh_precedes_book()
    test_paper_end_of_run_preserves_pending_decision_mid_and_outage_gap()
    test_paper_stale_context_blocks_entries_but_allows_exits()
    test_paper_end_of_run_retries_transient_fetch_errors()
    test_partial_close_requires_explicit_released_upnl()
    test_order_ids_are_full_uuid_hex_and_never_overwrite()
    test_sidecar_audit_failure_rolls_back_mutation()
    test_sidecar_rejects_conflicting_config_on_load()
    test_forensics_blank_lines_canary_entries_and_sizing_shave()
    test_xray_top3_trim_and_no_losing_trades_flag()
    test_paper_stats_quantiles_are_ordered_for_small_samples()
    test_paper_hourly_funding_keeps_ledger_gap_zero()
    test_paper_volatility_refreshes_on_day_rollover()
    test_paper_end_of_run_rejects_backwards_exchange_time()
    test_paper_fetch_book_rejects_unsorted_levels()
    test_paper_session_rejects_non_finite_parameters()
    test_adapter_consecutive_orders_and_adverse_short_slippage()
    test_adapter_ambiguous_transport_keeps_reservation_and_halts()
    test_adapter_post_fill_reconciliation_failure_halts()
    test_adapter_forwards_horizon_and_risk_roots()
    test_cli_forensics_exit_codes()
    test_cli_eval_persists_fail_closed_state_on_rejected_snapshot()
    test_adapter_partial_close_does_not_count_for_canary()
    test_cli_eval_rejects_non_finite_now_and_json()
    test_cli_init_rejects_malformed_plan_and_sleeve()
    test_seed_returns_is_atomic_and_sidecar_restores_pre_state()
    test_recon_mismatch_roundtrip_legacy_and_strict_state_json()
    test_malformed_snapshot_fill_persists_halt_across_restart()
    test_reject_malformed_audit_io_failure_returns_500()
    test_forensics_counts_first_fill_canary_entry()
    test_forensics_does_not_count_preexisting_canary_fill()
    test_paper_volatility_returns_only_new_observation()
    test_paper_volatility_detects_upside_shock_under_stress()
    test_paper_partial_exit_final_fill_reports_full_trade_raw_return()
    test_paper_funding_fill_failure_leaves_broker_ledger_untouched()
    test_paper_public_client_rejects_nonfinite_json()
    test_paper_summary_includes_canary_fill_entries()
    test_reference_bot_short_exit_fee_uses_exit_notional()
    test_cli_init_rejects_non_boolean_plan_flags()
    test_sidecar_rejected_routes_preserve_runtime_state()
    test_sidecar_concurrent_http_clock_is_lock_ordered()
    test_sticky_fault_halt_survives_snapshot_and_requires_ack()
    test_risk_root_normalization_and_high_floor_ratio()
    test_price_capacity_handles_zero_hedge_alpha()
    test_slippage_brake_uses_unstressed_volatility()
    test_pending_config_activates_before_loosening_decision()
    test_forensics_cli_exit_codes()
    test_xray_caps_safe_fraction_without_losing_trades()
    test_lookthrough_shared_bulkhead_and_canonicalization()
    test_canary_geometric_compounding_and_sign_guard()
    test_forensics_rejects_duplicate_keys_and_noncanonical_lines()
    test_sidecar_auth_role_separation_and_unauth_dos_immunity()
    test_xray_block_bootstrap_small_kelly_and_safe_plan()
    test_in_flight_survives_dump_and_load()
    test_hyperliquid_live_spread_feeds_stress()
    print("CORE HARDENING REGRESSIONS PASSED.")


if __name__ == "__main__":
    run_hardening_tests()
