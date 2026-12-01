"""Deterministic offline fault-injection drills for the paper runner and sidecar.

A calm live session rarely hits these paths.  Each drill drives the real
``SidecarEngine``, ``PaperBroker``, and ``PaperSession`` code with scripted
clocks and books so the failure behavior is reproducible and fast.
"""

from __future__ import annotations

import tempfile
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.hyperliquid_paper import (
    BookSnapshot,
    MarketContext,
    PaperBroker,
    PaperConfig,
    PaperSession,
    _apply_entry,
    _apply_exit,
    _snapshot,
)
from inverse_fragility.risk_core import RiskConfig
from inverse_fragility.sidecar import SidecarEngine


def _book(
    received_at: float,
    bid: float,
    ask: float,
    bids: tuple,
    asks: tuple,
    exchange_time_ms: int | None = None,
) -> BookSnapshot:
    return BookSnapshot(
        coin="BTC",
        exchange_time_ms=exchange_time_ms if exchange_time_ms is not None else int(received_at * 1000),
        received_at=received_at,
        bid=bid,
        ask=ask,
        mid=(bid + ask) / 2.0,
        spread_bps=(ask - bid) / ((bid + ask) / 2.0) * 10_000.0,
        bids=bids,
        asks=asks,
        latency_ms=1.0,
    )


def _engine(tmp: str, cfg: RiskConfig | None = None) -> SidecarEngine:
    engine = SidecarEngine(
        Path(tmp) / "state.json", Path(tmp) / "audit.jsonl", config=cfg
    )
    engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
    engine.handle(
        "/snapshot",
        {"total_equity": 10000.0, "positions": [], "asset_daily_returns": {"BTC": 0.04}},
        now=1000.0,
    )
    return engine


def _intent(**overrides: object) -> dict:
    intent: dict[str, object] = {
        "strategy_id": "A",
        "asset": "BTC",
        "venue": "hyperliquid",
        "collateral": "USDC",
        "side": "long",
        "desired_notional": 1000.0,
        "horizon_days": 1.0,
    }
    intent.update(overrides)
    return intent


def drill_s_price_binding(tmp: str) -> None:
    """The price-survival cap, not only the structural cap, must bind."""
    engine = _engine(tmp, RiskConfig(min_s_price=10.0, max_s_struct=1.0, vol_floor=0.04))
    dec = engine.handle(
        "/evaluate", {"intent": _intent(desired_notional=10000.0)}, now=1000.0
    )[1]
    if not (dec["action"] == "RESIZE"):
        raise AssertionError(dec)
    if not (dec["reason"] == "CAPPED_BY_S_PRICE"):
        raise AssertionError(dec)
    if not (dec["approved_notional"] < 10000.0):
        raise AssertionError()
    if not (dec["s_price"] >= 10.0):
        raise AssertionError()


def drill_reconciliation_drift(tmp: str) -> None:
    """A real ledger gap must halt new risk while exits still execute."""
    engine = _engine(tmp)
    broker = PaperBroker(cash=10000.0)
    book = _book(1001.0, 100.0, 100.1, ((100.0, 100.0),), ((100.1, 100.0),))
    entry = engine.handle(
        "/evaluate", {"intent": _intent(desired_notional=1000.0)}, now=1001.0
    )[1]
    if not (entry["action"] in ("ALLOW", "RESIZE", "CANARY")):
        raise AssertionError(entry)
    position = _apply_entry(
        engine, broker, book, entry, "long", book.mid, "BTC", "A", 0.0005, 1.0, 5
    )
    if not (position is not None):
        raise AssertionError()
    _snapshot(engine, broker, book, "BTC", "A", 1.0, 1.0, 1001.0)
    if not (engine.core.recon_mismatch is False):
        raise AssertionError()

    broker.apply_drift(-500.0)
    confirmed, _ = _snapshot(engine, broker, book, "BTC", "A", 1.0, 1.0, 1002.0)
    if not (engine.core.recon_mismatch is True):
        raise AssertionError()
    if not (confirmed < engine.core.sleeves["A"].equity + engine.core.sleeves["A"].unrealized_pnl):
        raise AssertionError()

    blocked = engine.handle(
        "/evaluate", {"intent": _intent(desired_notional=100.0)}, now=1003.0
    )[1]
    if not (blocked["action"] == "REJECT"):
        raise AssertionError()
    if not (blocked["reason"] == "RECONCILIATION_MISMATCH_HALT"):
        raise AssertionError()

    exit_decision = engine.handle(
        "/evaluate",
        {"intent": _intent(side="short", desired_notional=1000.0, reduce_only=True)},
        now=1003.0,
    )[1]
    if not (exit_decision["action"] == "ALLOW"):
        raise AssertionError()
    exit_book = _book(1003.0, 100.0, 100.1, ((100.0, 100.0),), ((100.1, 100.0),))
    code, payload = engine.handle(
        "/register_close_producer", {"producer": "drill-close", "reason": "synthetic drill"}, now=1003.0
    )
    if not (code == 200):
        raise AssertionError(payload)
    remaining, trade, _ = _apply_exit(
        engine, broker, exit_book, exit_book.mid, "BTC", "A", 0.0005, "RECON_DRILL", 1.0,
        close_producer="drill-close", close_sequence=1, execution_id="drill-1"
    )
    if not (remaining is None and trade is not None):
        raise AssertionError()
    if not (engine.core.recon_mismatch is True):
        raise AssertionError("a successful exit must not hide the ledger gap")

    engine.handle(
        "/capital_flow", {"strategy_id": "A", "delta_amount": -500.0,
                          "capital_flow_producer": "drill", "capital_flow_sequence": 1}, now=1004.0
    )
    final_book = _book(1004.0, 100.0, 100.1, ((100.0, 100.0),), ((100.1, 100.0),))
    _snapshot(engine, broker, final_book, "BTC", "A", 1.0, 1.0, 1004.0)
    if not (engine.core.recon_mismatch is False):
        raise AssertionError()


def drill_canary_probation(tmp: str) -> None:
    """Slippage shock -> micro-size probation -> time and return gated unlock."""
    cfg = RiskConfig(
        min_s_price=10.0,
        max_s_struct=0.5,
        vol_floor=0.04,
        canary_ratio=0.05,
        canary_unlock_ret=0.12,
        canary_unlock_trades=3,
        canary_unlock_sec=100.0,
        max_slippage_vol_mult=0.5,
        lease_ttl_sec=60.0,
    )
    engine = _engine(tmp, cfg)
    entry = engine.handle(
        "/evaluate", {"intent": _intent(desired_notional=200.0)}, now=1000.0
    )[1]
    if not (entry["action"] in ("ALLOW", "RESIZE")):
        raise AssertionError(entry)
    fill_code, fill_payload = engine.handle(
        "/fill",
        {
            "order_id": entry["order_id"],
            "filled_notional": entry["approved_notional"] * 1.05,
            "strategy_id": "A",
            "realized_pnl": -0.5,
            "raw_return": 0.0,
            "expected_price": 100.0,
            "actual_price": 105.0,
            "asset": "BTC",
            "side": "long",
            "is_close": False,
            "counts_for_canary": False,
        },
        now=1000.0,
    )
    if not (fill_code == 200):
        raise AssertionError(fill_payload)
    sleeve = engine.core.sleeves["A"]
    if not (sleeve.in_canary is True):
        raise AssertionError()

    probation = engine.handle(
        "/evaluate", {"intent": _intent(desired_notional=1000.0)}, now=1001.0
    )[1]
    if not (probation["action"] == "CANARY"):
        raise AssertionError(probation)
    if not (probation["approved_notional"] <= 0.05 * 10000.0 + 1e-6):
        raise AssertionError()
    if not (probation["approved_notional"] < 1000.0):
        raise AssertionError()
    cancel_code, cancel_payload = engine.handle("/cancel", {"order_id": probation["order_id"]}, now=1001.0)
    if not (cancel_code == 200):
        raise AssertionError(cancel_payload)

    returns = [0.05, 0.05, -0.20, 0.05, 0.05, 0.05]
    now = 1000.0
    code, payload = engine.handle(
        "/register_close_producer", {"producer": "canary-drill", "reason": "synthetic drill"}, now=now
    )
    if not (code == 200):
        raise AssertionError(payload)
    for index, raw_return in enumerate(returns):
        now += 40.0
        positions = [asdict(engine.core.positions[0])] if index == 0 else []
        snapshot_code, snapshot_payload = engine.handle(
            "/snapshot",
            {"total_equity": engine.core.total_equity, "positions": positions,
             "sleeve_unrealized_pnl": {"A": 0.0}},
            now=now,
        )
        if not (snapshot_code == 200):
            raise AssertionError(snapshot_payload)
        if index > 0:
            evaluate_code, approved = engine.handle(
                "/evaluate", {"intent": _intent(desired_notional=200.0)}, now=now
            )
            if not (evaluate_code == 200 and approved["order_id"]):
                raise AssertionError(approved)
            entry_code, entry_payload = engine.handle("/fill", {
                "order_id": approved["order_id"], "strategy_id": "A", "realized_pnl": 0.0,
                "raw_return": 0.0, "is_close": False, "counts_for_canary": False,
                "filled_notional": approved["approved_notional"],
            }, now=now)
            if not (entry_code == 200):
                raise AssertionError(entry_payload)
        notional = engine.core.positions[0].notional
        close_code, close_payload = engine.handle(
            "/fill",
            {
                "strategy_id": "A",
                "realized_pnl": notional * raw_return,
                "raw_return": raw_return,
                "is_close": True,
                "close_producer": "canary-drill", "close_sequence": index + 1,
                "execution_id": f"canary-{index + 1}",
                "counts_for_canary": True,
                "asset": "BTC", "side": "short",
            },
            now=now,
        )
        if not (close_code == 200):
            raise AssertionError(close_payload)
        if index < len(returns) - 1:
            if not (sleeve.in_canary is True):
                raise AssertionError(f"unlocked too early at trade {index + 1}")
    if not (sleeve.in_canary is False):
        raise AssertionError("time and return gates never unlocked the sleeve")


def drill_normal_exit_gap_triggers_canary(tmp: str) -> None:
    """A normal next-tick exit gap must use the decision mid and trip the brake."""
    clock = _FakeClock(1000.0)
    client = _ScriptedClient(clock, [110.0])
    engine = _engine(tmp, RiskConfig(vol_floor=0.04, lease_ttl_sec=60.0))
    session = PaperSession(
        engine,
        client,
        _paper_config(tmp, duration=10.0, stale_action_sec=5.0),
        Path(tmp) / "ticks.jsonl",
        clock=clock,
        sleep=clock.sleep,
    )
    session.last_progress = clock.now
    entry_book = _book(1000.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
    entry = engine.handle(
        "/evaluate", {"intent": _intent(side="short", desired_notional=1000.0)}, now=1000.0
    )[1]
    if not (entry["action"] in ("ALLOW", "RESIZE", "CANARY")):
        raise AssertionError(entry)
    position = _apply_entry(
        engine, session.broker, entry_book, entry, "short", entry_book.mid, "BTC", "A", 0.0, 1.0, 5
    )
    if not (position is not None):
        raise AssertionError()
    session.pending_action = {
        "kind": "exit",
        "exit_reason": "DRILL",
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


class _FakeClock:
    def __init__(self, start: float) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += max(0.0, seconds)


class _ScriptedClient:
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
        return _book(
            now, mid - 0.05, mid + 0.05, ((mid - 0.05, 100.0),), ((mid + 0.05, 100.0),), exchange_ms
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
        "duration": 5.0,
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


def drill_stale_pending_after_outage(tmp: str) -> None:
    """An entry intent must not survive a network outage and execute late."""
    clock = _FakeClock(1000.0)
    client = _ScriptedClient(clock, [100.0, 100.5, 100.6], fail_at=(1002.0, 1003.0))
    engine = SidecarEngine(Path(tmp) / "state.json", Path(tmp) / "audit.jsonl")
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
    executed = [
        tick
        for tick in session.ticks
        if tick.get("action", {}).get("kind") == "entry"
        and tick.get("action", {}).get("action") in ("ALLOW", "RESIZE", "CANARY")
    ]
    if not (executed == []):
        raise AssertionError("stale entry executed after the outage")


def drill_frozen_book_lease(tmp: str) -> None:
    """A frozen exchange timestamp must stop renewing the Dead-Man's Lease."""
    clock = _FakeClock(1000.0)
    client = _ScriptedClient(clock, [100.0, 100.0, 100.0, 100.0], frozen=True)
    engine = SidecarEngine(
        Path(tmp) / "state.json",
        Path(tmp) / "audit.jsonl",
        config=RiskConfig(lease_ttl_sec=1.0, vol_floor=0.04),
    )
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
    if not (engine.core.last_snapshot_ts == 1000.0):
        raise AssertionError()
    blocked = engine.handle(
        "/evaluate", {"intent": _intent(desired_notional=100.0)}, now=1003.0
    )[1]
    if not (blocked["action"] == "REJECT"):
        raise AssertionError()
    if not (blocked["reason"] == "STALE_TELEMETRY_LEASE_EXPIRED"):
        raise AssertionError()


def drill_forensics_chain(tmp: str) -> None:
    """The audit chain must verify cleanly and detect a tampered fill."""
    engine = _engine(tmp)
    entry = engine.handle(
        "/evaluate", {"intent": _intent(desired_notional=500.0)}, now=1000.0
    )[1]
    engine.handle(
        "/fill",
        {
            "order_id": entry["order_id"],
            "filled_notional": entry["approved_notional"],
            "strategy_id": "A",
            "realized_pnl": 12.5,
            "raw_return": 0.01,
            "is_close": False,
            "counts_for_canary": False,
        },
        now=1000.0,
    )
    engine.handle(
        "/capital_flow", {"strategy_id": "A", "delta_amount": -100.0, "is_vault_sweep": True,
                          "capital_flow_producer": "drill", "capital_flow_sequence": 1}, now=1001.0
    )
    audit_path = Path(tmp) / "audit.jsonl"
    report = analyze_audit_log(audit_path)
    if not (report.chain_valid is True):
        raise AssertionError()
    if not (report.total_events >= 5):
        raise AssertionError()
    if not (report.head_hash != "0" * 64):
        raise AssertionError()

    lines = audit_path.read_text(encoding="utf-8").splitlines()
    tampered_line = None
    for index, line in enumerate(lines):
        if '"event": "fill"' in line:
            lines[index] = line.replace('"realized_pnl": 12.5', '"realized_pnl": 99.5')
            tampered_line = index + 1
            break
    if not (tampered_line is not None):
        raise AssertionError()
    audit_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tampered = analyze_audit_log(audit_path)
    if not (tampered.chain_valid is False):
        raise AssertionError()
    if not (tampered.tamper_line == tampered_line):
        raise AssertionError()

    engine.close()
    try:
        SidecarEngine(Path(tmp) / "state2.json", audit_path)
    except RuntimeError:
        pass
    else:
        raise AssertionError("sidecar appended to a tampered audit log")


def drill_funding_boundary_zero_gap(tmp: str) -> None:
    """An hourly funding cashflow must move broker and core ledgers together."""
    engine = _engine(tmp)
    broker = PaperBroker(cash=10000.0)
    class _NoClient:
        def fetch_book(self, coin: str) -> BookSnapshot:
            raise AssertionError("funding drill must not fetch a live book")

        def fetch_context(self, coin: str) -> MarketContext:
            raise AssertionError("funding drill must not fetch live context")

    session = PaperSession(
        engine,
        _NoClient(),
        PaperConfig(
            coin="BTC",
            strategy_id="A",
            equity=10000.0,
            duration=10.0,
            poll_sec=1.0,
            context_sec=100.0,
            lookback_sec=1.0,
            max_hold_sec=100.0,
            fee_bps=0.0,
            horizon_days=1.0,
            stale_action_sec=1.0,
            book_freshness_sec=5.0,
            context_stale_sec=100.0,
            out_dir=Path(tmp),
            allow_estimated_funding=True,
        ),
        Path(tmp) / "ticks.jsonl",
        clock=lambda: 3700.0,
    )
    session.broker = broker
    book = _book(1001.0, 100.0, 100.1, ((100.0, 100.0),), ((100.1, 100.0),))
    entry = engine.handle(
        "/evaluate", {"intent": _intent(desired_notional=1000.0)}, now=1001.0
    )[1]
    if not (entry["action"] in ("ALLOW", "RESIZE", "CANARY")):
        raise AssertionError(entry)
    position = _apply_entry(
        engine, broker, book, entry, "long", book.mid, "BTC", "A", 0.0, 1.0, 5
    )
    if not (position is not None):
        raise AssertionError()
    _snapshot(engine, broker, book, "BTC", "A", 1.0, 1.0, 1001.0)
    session.last_context = MarketContext(
        coin="BTC",
        received_at=3500.0,
        mark_px=100.0,
        mid_px=100.0,
        funding_hourly=-0.0002,
        abs_funding_annual=0.0,
        open_interest=1.0,
        day_notional_volume=1.0,
        oi_to_volume=1.0,
        stress_mult=1.0,
        latency_ms=1.0,
        size_decimals=5,
    )
    session._apply_hourly_funding(book)
    session.last_context = replace(session.last_context, received_at=3699.0)
    boundary_book = _book(3700.0, 100.0, 100.1, ((100.0, 100.0),), ((100.1, 100.0),))
    applied = session._apply_hourly_funding(boundary_book)
    expected_funding = position.qty * session.last_context.mark_px * 0.0002
    if not (abs(applied - expected_funding) < 1e-12):
        raise AssertionError()
    sleeve = engine.core.sleeves["A"]
    if not (abs(broker.cash - sleeve.equity) < 1e-9):
        raise AssertionError()
    _snapshot(engine, broker, boundary_book, "BTC", "A", 1.0, 1.0, 3700.0)
    if not (engine.core.recon_mismatch is False):
        raise AssertionError()
    if not (abs(broker.cash - engine.core.sleeves["A"].equity) < 1e-9):
        raise AssertionError()


def drill_funding_fill_failure_preserves_broker_ledger(tmp: str) -> None:
    """A rejected funding /fill must not move broker cash or funding totals."""
    engine = _engine(tmp)
    broker = PaperBroker(cash=10000.0)
    class _NoClient:
        def fetch_book(self, coin: str) -> BookSnapshot:
            raise AssertionError("funding drill must not fetch a live book")

        def fetch_context(self, coin: str) -> MarketContext:
            raise AssertionError("funding drill must not fetch live context")

    session = PaperSession(
        engine,
        _NoClient(),
        PaperConfig(
            coin="BTC",
            strategy_id="A",
            equity=10000.0,
            duration=10.0,
            poll_sec=1.0,
            context_sec=100.0,
            lookback_sec=1.0,
            max_hold_sec=100.0,
            fee_bps=0.0,
            horizon_days=1.0,
            stale_action_sec=1.0,
            book_freshness_sec=5.0,
            context_stale_sec=100.0,
            out_dir=Path(tmp),
            allow_estimated_funding=True,
        ),
        Path(tmp) / "ticks.jsonl",
        clock=lambda: 3700.0,
    )
    session.broker = broker
    book = _book(1001.0, 100.0, 100.1, ((100.0, 100.0),), ((100.1, 100.0),))
    entry = engine.handle(
        "/evaluate", {"intent": _intent(desired_notional=1000.0)}, now=1001.0
    )[1]
    if not (entry["action"] in ("ALLOW", "RESIZE", "CANARY")):
        raise AssertionError(entry)
    position = _apply_entry(
        engine, broker, book, entry, "long", book.mid, "BTC", "A", 0.0, 1.0, 5
    )
    if not (position is not None):
        raise AssertionError()
    _snapshot(engine, broker, book, "BTC", "A", 1.0, 1.0, 1001.0)
    session.last_context = MarketContext(
        coin="BTC",
        received_at=3500.0,
        mark_px=100.0,
        mid_px=100.0,
        funding_hourly=0.0002,
        abs_funding_annual=0.0,
        open_interest=1.0,
        day_notional_volume=1.0,
        oi_to_volume=1.0,
        stress_mult=1.0,
        latency_ms=1.0,
        size_decimals=5,
    )
    session._apply_hourly_funding(book)
    session.last_context = replace(session.last_context, received_at=3699.0)
    cash_before = broker.cash
    funding_before = broker.funding_total
    position_funding_before = broker.position.funding_cashflow
    boundary_book = _book(3700.0, 100.0, 100.1, ((100.0, 100.0),), ((100.1, 100.0),))

    real_handle = engine.handle

    def failing_handle(route: str, body: dict, *, now: float | None = None):
        if route == "/fill":
            return 500, {"error": "simulated audit failure"}
        return real_handle(route, body, now=now)

    with patch.object(engine, "handle", side_effect=failing_handle):
        try:
            session._apply_hourly_funding(boundary_book)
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
    if not (abs(broker.cash - engine.core.sleeves["A"].equity) < 1e-9):
        raise AssertionError()


def run_fault_injection_drills() -> None:
    drills = (
        drill_s_price_binding,
        drill_reconciliation_drift,
        drill_canary_probation,
        drill_normal_exit_gap_triggers_canary,
        drill_stale_pending_after_outage,
        drill_frozen_book_lease,
        drill_forensics_chain,
        drill_funding_boundary_zero_gap,
        drill_funding_fill_failure_preserves_broker_ledger,
    )
    for drill in drills:
        with tempfile.TemporaryDirectory() as tmp:
            drill(tmp)
        print(f"[ok] {drill.__name__}")
    print("FAULT-INJECTION DRILLS PASSED.")


if __name__ == "__main__":
    run_fault_injection_drills()
