"""Zero-dependency HTTP Sidecar for RiskCore (thread-safe, atomic persistence, JSONL audit log)."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import socket
import tempfile
import threading
import time
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import urlsplit

from forensics import analyze_audit_log
from json_utils import json_safe as _json_safe
from risk_core import Position, RiskConfig, RiskCore, TradeIntent


MAX_BODY_BYTES = 1_048_576
POST_ROUTES = {
    "/snapshot",
    "/fill",
    "/evaluate",
    "/cancel",
    "/register_sleeve",
    "/capital_flow",
    "/config",
    "/seed_returns",
    "/acknowledge_fault",
}


def _reject_nonfinite_json(value: str) -> None:
    raise ValueError(f"non-finite JSON constant is forbidden: {value}")


class LocalMonotonicClock:
    """Local receive-time source immune to NTP wall-clock step-backs.

    The clock is anchored once to wall time and then advances only with the
    monotonic clock.  Exchange timestamps remain a separate authority.
    """

    def __init__(
        self,
        wall: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._wall_t0 = wall()
        self._mono_t0 = monotonic()
        self._monotonic = monotonic

    def __call__(self) -> float:
        return self._wall_t0 + (self._monotonic() - self._mono_t0)


class SidecarEngine:
    """Thread-safe wrapper around RiskCore with atomic state persistence and append-only audit log."""

    def __init__(
        self,
        state_path: Path,
        audit_path: Optional[Path] = None,
        *,
        config: Optional[RiskConfig] = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self.lock = threading.Lock()
        self.state_path = state_path
        self.audit_path = audit_path
        self.clock = clock if clock is not None else LocalMonotonicClock()
        self.last_audit_hash = self._recover_last_hash()
        if state_path.exists():
            loaded = RiskCore.load_state(state_path.read_text(encoding="utf-8"))
            if config is not None and loaded.cfg != config:
                raise ValueError(
                    "config argument conflicts with the persisted RiskCore config"
                )
            self.core = loaded
        else:
            self.core = RiskCore(config) if config is not None else RiskCore()

    def _recover_last_hash(self) -> str:
        if not self.audit_path or not self.audit_path.exists():
            return "0" * 64
        report = analyze_audit_log(self.audit_path)
        if not report.chain_valid:
            raise RuntimeError(
                f"Refusing to append to tampered audit log: {self.audit_path} "
                f"(line {report.tamper_line})"
            )
        return report.head_hash

    def _persist_atomic(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=self.state_path.name + ".", suffix=".tmp", dir=self.state_path.parent
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(self.core.dump_state())
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.state_path)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    def _audit(self, event: str, payload: Dict[str, Any]) -> None:
        if not self.audit_path:
            return
        body = _json_safe(
            {"ts": round(self.clock(), 3), "event": event, **payload, "prev_hash": self.last_audit_hash}
        )
        canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, allow_nan=False)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        body["hash"] = digest
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(body, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self.last_audit_hash = digest

    def _commit(
        self, pre_state: Dict[str, Any], event: str, payload: Dict[str, Any]
    ) -> Tuple[int, Dict[str, Any]]:
        """Audit first, then persist; roll back memory if either step fails.

        The audit log may be ahead of ``state.json`` if the atomic replace fails
        after the audit append.  It can never be behind a persisted mutation.
        The engine fails closed and requires operator reconciliation in that
        case.
        """
        try:
            self._audit(event, payload)
            self._persist_atomic()
        except Exception as exc:
            self.core.restore_runtime_state(pre_state)
            self.core.mark_fault(f"COMMIT_FAILED:{event}")
            return 500, {"error": f"commit failed: {exc}"}
        return 200, {}

    def _reject(
        self,
        event: str,
        payload: Dict[str, Any],
        *,
        fail_closed: bool = False,
        pre_state: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Reject a request, restoring any partially mutated core state.

        A route that captured ``pre_state`` before mutating passes it here so a
        mid-mutation ``ValueError`` cannot leave half-applied state behind.  A
        fail-closed rejection then persists the halt flag: the audit entry is
        written first, and the state file is replaced afterwards.  If either
        write fails the in-memory core stays halted and the caller receives a
        clean HTTP 500 instead of an unhandled exception.
        """
        if pre_state is not None:
            self.core.restore_runtime_state(pre_state)
        if fail_closed:
            self.core.mark_fault(f"REJECTED:{event}")
        try:
            self._audit(event, payload)
        except Exception as exc:
            self.core.mark_fault(f"AUDIT_FAILED:{event}")
            return 500, {"error": f"reject audit failed: {exc}"}
        if fail_closed:
            try:
                self._persist_atomic()
            except Exception as exc:
                self.core.mark_fault(f"REJECT_PERSIST_FAILED:{event}")
                return 500, {"error": f"reject persist failed: {exc}"}
        return 400, {"error": payload.get("error", "rejected")}

    def reject_malformed(self, route: str, error: str) -> Tuple[int, Dict[str, Any]]:
        """Audit a request whose JSON body could not be parsed."""
        event = route.strip("/").replace("/", "_") + "_rejected"
        with self.lock:
            return self._reject(
                event,
                {"error": error},
                fail_closed=route in ("/snapshot", "/fill"),
            )

    def handle(
        self,
        route: str,
        body: Dict[str, Any],
        *,
        now: Optional[float] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Dispatch one request.

        ``now`` is the server clock.  HTTP handlers use the engine's local
        monotonic clock; deterministic offline callers may pass an explicit
        value.  A ``now`` or ``timestamp`` field inside the request body is
        never used as a clock authority.
        """
        if not isinstance(body, dict):
            return self.reject_malformed(route, "request body must be a JSON object")

        with self.lock:
            if now is None:
                now = self.clock()
            if isinstance(now, bool):
                return 400, {"error": "invalid server clock"}
            try:
                now = float(now)
                if not math.isfinite(now):
                    raise ValueError("server clock must be finite")
            except (TypeError, ValueError):
                return 400, {"error": "invalid server clock"}
            return self._handle_locked(route, body, now)

    def _handle_locked(
        self, route: str, body: Dict[str, Any], now: float
    ) -> Tuple[int, Dict[str, Any]]:
            if route == "/health":
                return 200, {
                    "status": "ok",
                    "server_time": now,
                    "total_equity": self.core.total_equity,
                    "sleeves": {k: asdict(v) for k, v in self.core.sleeves.items()},
                    "suggested_vault_sweeps": {
                        k: self.core.suggest_vault_sweep(k) for k in self.core.sleeves
                    },
                    "in_flight_count": len(self.core.in_flight),
                    "recon_mismatch": self.core.recon_mismatch,
                    "fault_halted": self.core.fault_halted,
                    "fault_reason": self.core.fault_reason,
                    "last_snapshot_ts": self.core.last_snapshot_ts,
                    "market_stress_mult": self.core.market_stress_mult,
                    "cfg": asdict(self.core.cfg),
                }

            if route == "/capital_flow":
                pre_state: Optional[Dict[str, Any]] = None
                try:
                    sid = body["strategy_id"]
                    delta = body["delta_amount"]
                    is_sweep = body.get("is_vault_sweep", False)
                    if not isinstance(is_sweep, bool):
                        raise ValueError("is_vault_sweep must be a boolean")
                    pre_state = self.core.snapshot_runtime_state()
                    self.core.record_capital_flow(sid, delta, is_vault_sweep=is_sweep)
                except (KeyError, TypeError, ValueError) as exc:
                    return self._reject(
                        "capital_flow_rejected",
                        {"strategy_id": body.get("strategy_id"), "error": str(exc)},
                        pre_state=pre_state,
                    )
                code, error = self._commit(
                    pre_state,
                    "capital_flow",
                    {"strategy_id": sid, "delta_amount": delta, "is_vault_sweep": is_sweep},
                )
                if code != 200:
                    return code, error
                return 200, {"ok": True, "sleeve": asdict(self.core.sleeves[sid])}

            if route == "/register_sleeve":
                pre_state = None
                try:
                    sid = body["strategy_id"]
                    eq = body["equity"]
                    pre_state = self.core.snapshot_runtime_state()
                    self.core.register_sleeve(sid, eq)
                except (KeyError, TypeError, ValueError) as exc:
                    return self._reject(
                        "register_sleeve_rejected",
                        {"strategy_id": body.get("strategy_id"), "error": str(exc)},
                        pre_state=pre_state,
                    )
                code, error = self._commit(
                    pre_state, "register_sleeve", {"strategy_id": sid, "equity": eq}
                )
                if code != 200:
                    return code, error
                return 200, {"ok": True, "sleeve": asdict(self.core.sleeves[sid])}

            if route == "/seed_returns":
                pre_state = None
                try:
                    asset = body["asset"]
                    returns = body["returns"]
                    pre_state = self.core.snapshot_runtime_state()
                    self.core.observe_returns(asset, returns)
                except (KeyError, TypeError, ValueError) as exc:
                    return self._reject(
                        "seed_returns_rejected",
                        {"asset": body.get("asset"), "error": str(exc)},
                        pre_state=pre_state,
                    )
                code, error = self._commit(
                    pre_state,
                    "seed_returns",
                    {
                        "asset": asset,
                        "n_returns": len(returns),
                        "sigma_fast": self.core.vols[asset].sigma_fast,
                        "sigma_slow": self.core.vols[asset].sigma_slow,
                    },
                )
                if code != 200:
                    return code, error
                return 200, {
                    "ok": True,
                    "sigma_fast": self.core.vols[asset].sigma_fast,
                    "sigma_slow": self.core.vols[asset].sigma_slow,
                }

            if route == "/snapshot":
                pre_state = None
                try:
                    raw_positions = body.get("positions", [])
                    if not isinstance(raw_positions, list):
                        raise ValueError("positions must be a list")
                    positions = []
                    for raw_position in raw_positions:
                        if not isinstance(raw_position, dict):
                            raise ValueError("each position must be an object")
                        roots = raw_position.get("risk_roots", ())
                        if not isinstance(roots, (list, tuple)):
                            raise ValueError("position.risk_roots must be a list")
                        positions.append(
                            Position(**{**raw_position, "risk_roots": tuple(roots)})
                        )
                    pre_state = self.core.snapshot_runtime_state()
                    self.core.on_snapshot(
                        timestamp=now,
                        confirmed_total_equity=body["total_equity"],
                        positions=positions,
                        asset_daily_returns=body.get("asset_daily_returns"),
                        sleeve_unrealized_pnl=body.get("sleeve_unrealized_pnl"),
                        market_stress_mult=body.get("market_stress_mult", 1.0),
                    )
                except (AttributeError, KeyError, TypeError, ValueError) as exc:
                    return self._reject(
                        "snapshot_rejected",
                        {
                            "error": str(exc),
                            "n_positions": len(raw_positions) if isinstance(raw_positions, list) else None,
                        },
                        fail_closed=True,
                        pre_state=pre_state,
                    )
                code, error = self._commit(
                    pre_state,
                    "snapshot",
                    {
                        "timestamp": now,
                        "total_equity": self.core.total_equity,
                        "n_positions": len(positions),
                        "recon_mismatch": self.core.recon_mismatch,
                        "market_stress_mult": self.core.market_stress_mult,
                    },
                )
                if code != 200:
                    return code, error
                return 200, {"ok": True, "recon_mismatch": self.core.recon_mismatch}

            if route == "/evaluate":
                try:
                    raw_intent = body["intent"]
                    if not isinstance(raw_intent, dict):
                        raise ValueError("intent must be a JSON object")
                    raw_i = dict(raw_intent)
                    if "risk_roots" in raw_i:
                        roots = raw_i["risk_roots"]
                        if not isinstance(roots, (list, tuple)):
                            raise ValueError("intent.risk_roots must be a list")
                        raw_i["risk_roots"] = tuple(roots)
                    intent = TradeIntent(**raw_i)
                    self.core.validate_intent(intent)
                except (KeyError, TypeError, ValueError) as exc:
                    return self._reject("evaluate_rejected", {"error": str(exc)})
                pre_state = self.core.snapshot_runtime_state()
                dec = self.core.evaluate(intent, now=now)
                code, error = self._commit(
                    pre_state,
                    "evaluate",
                    {"intent": asdict(intent), "decision": asdict(dec)},
                )
                if code != 200:
                    return code, error
                return 200, asdict(dec)

            if route == "/fill":
                pre_state = None
                try:
                    order_id = body.get("order_id")
                    strategy_id = body["strategy_id"]
                    realized_pnl = body["realized_pnl"]
                    raw_return = body["raw_return"]
                    expected_price = body.get("expected_price")
                    actual_price = body.get("actual_price")
                    asset = body.get("asset")
                    side = body.get("side")
                    is_close = body.get("is_close", True)
                    counts_for_canary = body.get("counts_for_canary", True)
                    released = body.get("released_unrealized_pnl")
                    pre_state = self.core.snapshot_runtime_state()
                    self.core.on_fill(
                        order_id=order_id,
                        strategy_id=strategy_id,
                        realized_pnl=realized_pnl,
                        raw_return=raw_return,
                        timestamp=now,
                        expected_price=expected_price,
                        actual_price=actual_price,
                        asset=asset,
                        side=side,
                        is_close=is_close,
                        counts_for_canary=counts_for_canary,
                        released_unrealized_pnl=released,
                    )
                except (KeyError, TypeError, ValueError) as exc:
                    return self._reject(
                        "fill_rejected",
                        {
                            "order_id": body.get("order_id"),
                            "strategy_id": body.get("strategy_id"),
                            "error": str(exc),
                        },
                        fail_closed=True,
                        pre_state=pre_state,
                    )
                code, error = self._commit(
                    pre_state,
                    "fill",
                    {
                        "order_id": order_id,
                        "strategy_id": strategy_id,
                        "realized_pnl": realized_pnl,
                        "raw_return": raw_return,
                        "timestamp": now,
                        "expected_price": expected_price,
                        "actual_price": actual_price,
                        "asset": asset,
                        "side": side,
                        "is_close": is_close,
                        "counts_for_canary": counts_for_canary,
                        "released_unrealized_pnl": released,
                        "in_canary": self.core.sleeves[strategy_id].in_canary
                        if strategy_id in self.core.sleeves else None,
                    },
                )
                if code != 200:
                    return code, error
                return 200, {"ok": True}

            if route == "/cancel":
                pre_state = None
                try:
                    oid = body["order_id"]
                    pre_state = self.core.snapshot_runtime_state()
                    self.core.on_cancel(oid)
                except (KeyError, TypeError, ValueError) as exc:
                    return self._reject(
                        "cancel_rejected", {"error": str(exc)}, pre_state=pre_state
                    )
                code, error = self._commit(pre_state, "cancel", {"order_id": oid})
                if code != 200:
                    return code, error
                return 200, {"ok": True}

            if route == "/config":
                pre_state = None
                try:
                    updates = body.get("updates", {})
                    if not isinstance(updates, dict):
                        raise ValueError("updates must be an object")
                    new_cfg = replace(self.core.cfg, **updates)
                    pre_state = self.core.snapshot_runtime_state()
                    status = self.core.request_config_update(new_cfg, now=now)
                except (TypeError, ValueError) as exc:
                    return self._reject(
                        "config_rejected",
                        {"updates": body.get("updates"), "error": str(exc)},
                        pre_state=pre_state,
                    )
                code, error = self._commit(
                    pre_state, "config", {"updates": updates, "status": status}
                )
                if code != 200:
                    return code, error
                return 200, {"status": status, "active_cfg": asdict(self.core.cfg)}

            if route == "/acknowledge_fault":
                pre_state = None
                try:
                    reason = body["reason"]
                    pre_state = self.core.snapshot_runtime_state()
                    self.core.acknowledge_fault(reason)
                except (KeyError, TypeError, ValueError) as exc:
                    return self._reject(
                        "acknowledge_fault_rejected",
                        {"error": str(exc)},
                        pre_state=pre_state,
                    )
                code, error = self._commit(
                    pre_state, "acknowledge_fault", {"reason": reason}
                )
                if code != 200:
                    return code, error
                return 200, {"ok": True, "fault_halted": False}

            return 404, {"error": f"Unknown route: {route}"}


def make_handler(engine: SidecarEngine):
    class Handler(BaseHTTPRequestHandler):
        timeout = 10.0

        def _send(self, code: int, payload: Dict[str, Any]) -> None:
            raw = json.dumps(_json_safe(payload), allow_nan=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path in POST_ROUTES:
                self._send(405, {"error": f"Method Not Allowed: {path}"})
                return
            if path != "/health":
                self._send(404, {"error": f"Unknown route: {path}"})
                return
            try:
                code, res = engine.handle(path, {})
            except Exception as exc:
                code, res = 500, {"error": f"internal error: {exc}"}
            self._send(code, res)

        def do_POST(self) -> None:
            path = urlsplit(self.path).path
            if path == "/health":
                self._send(405, {"error": "Method Not Allowed: /health"})
                return
            if path not in POST_ROUTES:
                self._send(404, {"error": f"Unknown route: {path}"})
                return
            raw_length = self.headers.get("Content-Length")
            try:
                if raw_length is None:
                    raise ValueError("missing Content-Length")
                length = int(raw_length)
                if length < 0:
                    raise ValueError("negative Content-Length")
            except (TypeError, ValueError) as exc:
                self._send(400, {"error": f"invalid Content-Length: {exc}"})
                return
            if length > MAX_BODY_BYTES:
                self._send(413, {"error": f"request body exceeds {MAX_BODY_BYTES} bytes"})
                return
            try:
                raw = self.rfile.read(length) if length > 0 else b"{}"
            except (TimeoutError, socket.timeout) as exc:
                code, res = engine.reject_malformed(path, f"request read timeout: {exc}")
                self._send(408, res)
                return
            if len(raw) != length:
                code, res = engine.reject_malformed(path, "truncated request body")
                self._send(400, res)
                return
            try:
                body = json.loads(
                    raw.decode("utf-8"),
                    parse_constant=_reject_nonfinite_json,
                )
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                code, res = engine.reject_malformed(path, f"invalid JSON body: {exc}")
            else:
                try:
                    code, res = engine.handle(path, body)
                except Exception as exc:
                    code, res = 500, {"error": f"internal error: {exc}"}
            self._send(code, res)

        def log_message(self, fmt: str, *args: Any) -> None:
            return  # quiet by default

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="RiskCore HTTP Sidecar")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--state", default="state.json")
    parser.add_argument("--audit", default="audit.jsonl")
    args = parser.parse_args()

    engine = SidecarEngine(Path(args.state), Path(args.audit) if args.audit else None)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(engine))
    print(f"RiskCore Sidecar listening on http://{args.host}:{args.port} (state={args.state}, audit={args.audit})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
