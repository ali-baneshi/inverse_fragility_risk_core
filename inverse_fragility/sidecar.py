"""Zero-dependency HTTP Sidecar for RiskCore (thread-safe, atomic persistence, JSONL audit log)."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import math
import os
import socket
import tempfile
import threading
import time
from contextlib import ExitStack
from dataclasses import asdict, dataclass, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import urlsplit

from inverse_fragility.forensics import _is_sha256, analyze_audit_log
from inverse_fragility.file_ownership import acquire_file_ownership
from inverse_fragility.json_utils import json_safe as _json_safe
from inverse_fragility.json_utils import reject_duplicate_keys
from inverse_fragility.risk_core import Position, RiskConfig, RiskCore, TradeIntent


MAX_BODY_BYTES = 1_048_576
MAX_HEADER_BYTES = 16_384
POST_ROUTES = {
    "/snapshot",
    "/fill",
    "/evaluate",
    "/cancel",
    "/register_sleeve",
    "/register_close_producer",
    "/confirm_close_history",
    "/confirm_capital_history",
    "/capital_flow",
    "/config",
    "/seed_returns",
    "/acknowledge_fault",
    "/start_canary",
}
POST_FIELDS = {
    "/snapshot": {"total_equity", "positions", "asset_daily_returns", "sleeve_unrealized_pnl", "market_stress_mult"},
    "/fill": {"order_id", "strategy_id", "realized_pnl", "raw_return", "expected_price", "actual_price", "asset", "side", "is_close", "counts_for_canary", "released_unrealized_pnl", "trade_realized_pnl", "filled_notional", "position_id", "cashflow_producer", "cashflow_sequence", "close_producer", "close_sequence", "execution_id"},
    "/evaluate": {"intent"},
    "/cancel": {"order_id"},
    "/register_sleeve": {"strategy_id", "equity"},
    "/register_close_producer": {"producer", "reason"},
    "/confirm_close_history": {"reason"},
    "/confirm_capital_history": {"reason"},
    "/capital_flow": {"strategy_id", "delta_amount", "is_vault_sweep", "capital_flow_producer", "capital_flow_sequence"},
    "/config": {"updates"},
    "/seed_returns": {"asset", "returns"},
    "/acknowledge_fault": {"reason"},
    "/start_canary": {"strategy_id"},
}
OPERATOR_ROUTES = {
    "/config",
    "/acknowledge_fault",
    "/capital_flow",
    "/register_sleeve",
    "/register_close_producer",
    "/confirm_close_history",
    "/confirm_capital_history",
    "/start_canary",
}
TRADER_ROUTES = {
    "/health",
    "/snapshot",
    "/evaluate",
    "/fill",
    "/cancel",
    "/seed_returns",
}


@dataclass(frozen=True)
class AuthConfig:
    operator_token: Optional[str] = None
    trader_token: Optional[str] = None
    enabled: bool = True

    def __post_init__(self) -> None:
        if not self.enabled:
            return
        for name in ("operator_token", "trader_token"):
            token = getattr(self, name)
            if not isinstance(token, str) or not token or token != token.strip() or not token.isascii():
                raise ValueError(f"{name} must be nonempty ASCII without surrounding whitespace")
        if hmac.compare_digest(self.operator_token, self.trader_token):
            raise ValueError("operator and trader tokens must be distinct")

    def role_for_token(self, token: str) -> Optional[str]:
        if not self.enabled:
            return "insecure"
        if not isinstance(token, str) or not token.isascii():
            return None
        if self.operator_token and hmac.compare_digest(token, self.operator_token):
            return "operator"
        if self.trader_token and hmac.compare_digest(token, self.trader_token):
            return "trader"
        return None


def _reject_nonfinite_json(value: str) -> None:
    raise ValueError(f"non-finite JSON constant is forbidden: {value}")


def _state_digest(payload: Dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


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
        _ownership: Optional[ExitStack] = None,
    ) -> None:
        state_path = Path(state_path).resolve()
        audit_path = Path(audit_path).resolve() if audit_path is not None else None
        commit_path = state_path.with_name(state_path.name + ".commit")
        if audit_path is not None and state_path == audit_path:
            raise ValueError("state and audit paths must be different")
        if audit_path is not None and commit_path == audit_path:
            raise ValueError("audit path conflicts with the commit marker")
        self.lock = threading.Lock()
        self._ownership = _ownership if _ownership is not None else acquire_file_ownership(
            [state_path, commit_path, audit_path]
            if audit_path is not None else [state_path, commit_path]
        )
        self._closed = False
        try:
            self._initialize(state_path, audit_path, config=config, clock=clock)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        with self.lock:
            if not self._closed:
                self._closed = True
                self._ownership.close()

    def __enter__(self) -> "SidecarEngine":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def _initialize(
        self,
        state_path: Path,
        audit_path: Optional[Path] = None,
        *,
        config: Optional[RiskConfig] = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self.state_path = state_path
        self.audit_path = audit_path
        self.commit_path = state_path.with_name(state_path.name + ".commit")
        self.clock = clock if clock is not None else LocalMonotonicClock()
        self.last_audit_hash, audit_state_hash = self._recover_audit_head()
        self.startup_integrity_halt: Optional[str] = (
            "AUDIT_STATE_COMMIT_INCOMPLETE" if self.commit_path.exists() else None
        )
        if state_path.exists():
            raw_state = state_path.read_text(encoding="utf-8")
            try:
                state_payload = json.loads(
                    raw_state, parse_constant=_reject_nonfinite_json,
                    object_pairs_hook=reject_duplicate_keys,
                )
            except (json.JSONDecodeError, ValueError) as exc:
                raise ValueError(f"state is not valid JSON: {exc}") from exc
            if not isinstance(state_payload, dict):
                raise ValueError("state root must be a JSON object")
            checkpoint = state_payload.get("_sidecar")
            checkpoint_hash: Optional[str] = None
            if checkpoint is not None:
                if not isinstance(checkpoint, dict):
                    raise ValueError("state._sidecar must be a JSON object")
                raw_hash = checkpoint.get("last_audit_hash")
                if not _is_sha256(raw_hash):
                    raise ValueError("state._sidecar.last_audit_hash must be a SHA-256")
                checkpoint_hash = raw_hash
            loaded = RiskCore.load_state(raw_state)
            if config is not None and loaded.cfg != config:
                raise ValueError(
                    "config argument conflicts with the persisted RiskCore config"
                )
            self.core = loaded
            audit_has_entries = bool(
                self.audit_path
                and self.audit_path.exists()
                and self.audit_path.stat().st_size > 0
            )
            if self.startup_integrity_halt is not None:
                pass
            elif audit_has_entries and checkpoint_hash is None:
                self.startup_integrity_halt = "AUDIT_STATE_CHECKPOINT_MISSING"
            elif checkpoint_hash is not None and checkpoint_hash != self.last_audit_hash:
                self.startup_integrity_halt = "AUDIT_STATE_SPLIT_BRAIN"
            elif audit_has_entries and audit_state_hash is None:
                self.startup_integrity_halt = "AUDIT_STATE_CONTENT_UNBOUND"
            elif audit_has_entries:
                checkpoint_content = {
                    key: value for key, value in state_payload.items() if key != "_sidecar"
                }
                if _state_digest(checkpoint_content) != audit_state_hash:
                    self.startup_integrity_halt = "AUDIT_STATE_CONTENT_MISMATCH"
        else:
            self.core = RiskCore(config) if config is not None else RiskCore()
            if (
                self.startup_integrity_halt is None
                and self.audit_path
                and self.audit_path.exists()
                and self.audit_path.stat().st_size > 0
            ):
                self.startup_integrity_halt = "AUDIT_STATE_MISSING"
        if (
            self.startup_integrity_halt is None
            and self.core.clock_high_water is not None
            and self.clock() < self.core.clock_high_water - 1e-6
        ):
            self.startup_integrity_halt = "CLOCK_STEPBACK_ON_RESTART"
        if self.startup_integrity_halt is not None:
            self.core.mark_fault(self.startup_integrity_halt)

    def _recover_audit_head(self) -> Tuple[str, Optional[str]]:
        if not self.audit_path or not self.audit_path.exists():
            return "0" * 64, None
        report = analyze_audit_log(self.audit_path)
        if not report.chain_valid:
            raise RuntimeError(
                f"Refusing to append to tampered audit log: {self.audit_path} "
                f"(line {report.tamper_line})"
            )
        return report.head_hash, report.head_state_hash

    def _persist_atomic(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.loads(self.core.dump_state())
        payload["_sidecar"] = {
            "schema_version": 1,
            "last_audit_hash": self.last_audit_hash,
        }
        text = json.dumps(payload, allow_nan=False)
        fd, tmp_name = tempfile.mkstemp(
            prefix=self.state_path.name + ".", suffix=".tmp", dir=self.state_path.parent
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.state_path)
            dir_fd = os.open(self.state_path.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    def _sync_directory(self) -> None:
        dir_fd = os.open(self.state_path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)

    def _begin_commit(self, event: str) -> None:
        """Persist an intent marker before touching audit or checkpoint state."""
        self.commit_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "event": event,
            "previous_audit_hash": self.last_audit_hash,
        }
        fd, tmp_name = tempfile.mkstemp(
            prefix=self.commit_path.name + ".", suffix=".tmp", dir=self.commit_path.parent
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, sort_keys=True, separators=(",", ":"))
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.commit_path)
            self._sync_directory()
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    def _finish_commit(self) -> None:
        """Remove the intent marker only after audit and checkpoint are durable."""
        self.commit_path.unlink()
        self._sync_directory()

    def _audit(self, event: str, payload: Dict[str, Any], *, now: Optional[float] = None) -> None:
        if not self.audit_path:
            return
        body = _json_safe(
            {
                **payload, "ts": round(self.clock() if now is None else now, 3), "event": event,
                "state_hash": _state_digest(json.loads(self.core.dump_state())),
                "prev_hash": self.last_audit_hash,
            }
        )
        body.pop("hash", None)
        canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, allow_nan=False)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        body["hash"] = digest
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(body, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        dir_fd = os.open(self.audit_path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
        self.last_audit_hash = digest

    def _latch_io_failure(self, reason: str) -> None:
        self.core.mark_fault(reason)
        self.startup_integrity_halt = "RUNTIME_IO_FAILURE"

    def _commit(
        self, pre_state: Dict[str, Any], event: str, payload: Dict[str, Any], *, now: Optional[float] = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Record intent, audit, checkpoint, then clear the recovery marker."""
        if event in ("config", "snapshot") and pre_state["cfg"] != self.core.cfg:
            payload = {
                **payload,
                "config_activation": {
                    "previous": asdict(pre_state["cfg"]), "new": asdict(self.core.cfg),
                },
            }
        if self.core.fault_halted and not pre_state.get("fault_halted", False):
            payload = {
                **payload,
                "fault_entered": True,
                "fault_reason": self.core.fault_reason,
            }
        try:
            self._begin_commit(event)
            if now is None:
                self._audit(event, payload)
            else:
                self._audit(event, payload, now=now)
            self._persist_atomic()
            self._finish_commit()
        except Exception as exc:
            self.core.restore_runtime_state(pre_state)
            self._latch_io_failure(f"COMMIT_FAILED:{event}")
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
        mid-mutation ``ValueError`` cannot leave half-applied state behind. A
        fail-closed rejection uses the same durable intent marker as a normal
        mutation; an interrupted write therefore forces explicit recovery on
        restart.
        """
        was_halted = (
            pre_state.get("fault_halted", False)
            if pre_state is not None else self.core.fault_halted
        )
        if pre_state is not None:
            self.core.restore_runtime_state(pre_state)
        if fail_closed:
            self.core.mark_fault(f"REJECTED:{event}")
        if self.core.fault_halted and not was_halted:
            payload = {
                **payload,
                "fault_entered": True,
                "fault_reason": self.core.fault_reason,
            }
        try:
            self._begin_commit(event)
            self._audit(event, payload)
            self._persist_atomic()
            self._finish_commit()
        except Exception as exc:
            self._latch_io_failure(f"REJECT_COMMIT_FAILED:{event}")
            return 500, {"error": f"reject commit failed: {exc}"}
        return 400, {"error": payload.get("error", "rejected")}

    def reject_malformed(self, route: str, error: str) -> Tuple[int, Dict[str, Any]]:
        """Audit a request whose JSON body could not be parsed."""
        event = route.strip("/").replace("/", "_") + "_rejected"
        with self.lock:
            if self._closed:
                return 503, {"error": "sidecar engine is closed"}
            if self.startup_integrity_halt is not None:
                return 503, {
                    "error": "integrity halt",
                    "reason": self.startup_integrity_halt,
                }
            return self._reject(
                event,
                {"error": error},
                fail_closed=route in ("/snapshot", "/fill", "/capital_flow"),
            )

    def mark_fault(
        self, reason: str, *, now: Optional[float] = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Audited sticky fault transition for adapters and paper runners."""
        with self.lock:
            if self._closed:
                return 503, {"error": "sidecar engine is closed"}
            if self.startup_integrity_halt is not None:
                return 503, {
                    "error": "integrity halt",
                    "reason": self.startup_integrity_halt,
                }
            if now is None:
                now = self.clock()
            try:
                now = float(now)
                if not math.isfinite(now):
                    raise ValueError("server clock must be finite")
            except (TypeError, ValueError, OverflowError):
                return 400, {"error": "invalid server clock"}
            pre_state = self.core.snapshot_runtime_state()
            try:
                self.core.mark_fault(reason)
            except ValueError as exc:
                return self._reject(
                    "fault_mark_rejected", {"error": str(exc)}, pre_state=pre_state
                )
            return self._commit(pre_state, "fault_marked", {"reason": reason}, now=now)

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
            if self._closed:
                return 503, {"error": "sidecar engine is closed"}
            if self.startup_integrity_halt is not None and route != "/health":
                return 503, {
                    "error": "integrity halt",
                    "reason": self.startup_integrity_halt,
                }
            if route in POST_FIELDS:
                unknown = set(body) - POST_FIELDS[route]
                if unknown:
                    return self._reject(
                        route[1:] + "_rejected",
                        {"error": f"unknown fields: {', '.join(sorted(map(str, unknown)))}"},
                        fail_closed=route in ("/snapshot", "/fill", "/capital_flow"),
                    )
            try:
                if now is None:
                    now = self.clock()
                if isinstance(now, bool):
                    raise ValueError("invalid server clock")
                now = float(now)
                if not math.isfinite(now):
                    raise ValueError("server clock must be finite")
            except Exception as exc:
                error = f"invalid server clock: {type(exc).__name__}: {exc}"
                if route in ("/snapshot", "/fill", "/capital_flow"):
                    code, response = self._reject(
                        route[1:] + "_rejected", {"error": error},
                        fail_closed=True,
                    )
                    if code == 500:
                        response["error"] = f"{error}; {response['error']}"
                    return code, response
                return 400, {"error": error}
            return self._handle_locked(route, body, now)

    def _handle_locked(
        self, route: str, body: Dict[str, Any], now: float
    ) -> Tuple[int, Dict[str, Any]]:
            if route == "/health":
                snapshot_age = (
                    now - self.core.last_snapshot_ts
                    if self.core.last_snapshot_ts is not None else None
                )
                reasons = []
                if self.audit_path is None:
                    reasons.append("AUDIT_DISABLED")
                if snapshot_age is not None and not math.isfinite(snapshot_age):
                    snapshot_age = None
                    reasons.append("SNAPSHOT_AGE_UNREPRESENTABLE")
                if self.startup_integrity_halt is not None:
                    reasons.append(
                        "RUNTIME_INTEGRITY_HALT"
                        if self.startup_integrity_halt == "RUNTIME_IO_FAILURE"
                        else "STARTUP_INTEGRITY_HALT"
                    )
                if self.core.fault_halted:
                    reasons.append("FAULT_HALTED")
                if self.core.recon_mismatch:
                    reasons.append("RECONCILIATION_MISMATCH")
                if self.core.last_snapshot_ts is None:
                    reasons.append("NO_SNAPSHOT")
                elif snapshot_age is not None and snapshot_age > self.core.cfg.lease_ttl_sec:
                    reasons.append("STALE_SNAPSHOT")
                if self.core.clock_high_water is not None and now < self.core.clock_high_water:
                    reasons.append("CLOCK_STEPBACK")
                if not self.core.sleeves:
                    reasons.append("NO_SLEEVES")
                if self.core.total_equity <= 0.0:
                    reasons.append("ZERO_CAPITAL")
                status = (
                    "halted" if self.core.fault_halted or self.startup_integrity_halt
                    else "degraded" if reasons else "ok"
                )
                return 200, {
                    "status": status,
                    "audit_enabled": self.audit_path is not None,
                    "risk_gate_ready": not reasons,
                    "readiness_reasons": reasons,
                    "snapshot_age_sec": snapshot_age,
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
                    "startup_integrity_halt": self.startup_integrity_halt,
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
                    applied = self.core.record_capital_flow(
                        sid, delta, is_sweep, body["capital_flow_producer"],
                        body["capital_flow_sequence"], now,
                    )
                except (KeyError, TypeError, ValueError) as exc:
                    return self._reject(
                        "capital_flow_rejected",
                        {"strategy_id": body.get("strategy_id"), "error": str(exc),
                         "capital_flow_producer": body.get("capital_flow_producer"),
                         "capital_flow_sequence": body.get("capital_flow_sequence")},
                        fail_closed=True,
                        pre_state=pre_state,
                    )
                code, error = self._commit(
                    pre_state,
                    "capital_flow" if applied else "capital_flow_duplicate",
                    {"strategy_id": sid, "delta_amount": delta, "is_vault_sweep": is_sweep,
                     "capital_flow_producer": body["capital_flow_producer"],
                     "capital_flow_sequence": body["capital_flow_sequence"]},
                )
                if code != 200:
                    return code, error
                return 200, {"ok": True, "duplicate": not applied, "sleeve": asdict(self.core.sleeves[sid])}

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

            if route in ("/register_close_producer", "/confirm_close_history", "/confirm_capital_history"):
                pre_state = self.core.snapshot_runtime_state()
                try:
                    reason = body["reason"]
                    if route == "/register_close_producer":
                        self.core.register_close_producer(body["producer"], reason)
                    elif route == "/confirm_close_history":
                        self.core.confirm_close_history(reason, now)
                    else:
                        self.core.confirm_capital_history(reason, now)
                except (KeyError, TypeError, ValueError) as exc:
                    return self._reject(
                        route[1:] + "_rejected", {"error": str(exc)}, pre_state=pre_state
                    )
                audit_payload = {"reason": reason}
                if route == "/register_close_producer":
                    audit_payload["producer"] = body["producer"]
                code, error = self._commit(pre_state, route[1:], audit_payload)
                if code != 200:
                    return code, error
                return 200, {"ok": True}

            if route == "/seed_returns":
                pre_state = None
                try:
                    asset = body["asset"]
                    returns = body["returns"]
                    pre_state = self.core.snapshot_runtime_state()
                    self.core.observe_returns(asset, returns)
                    vol_state = self.core.get_vol_state(asset)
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
                        "sigma_fast": vol_state.sigma_fast,
                        "sigma_slow": vol_state.sigma_slow,
                    },
                )
                if code != 200:
                    return code, error
                return 200, {
                    "ok": True,
                    "sigma_fast": vol_state.sigma_fast,
                    "sigma_slow": vol_state.sigma_slow,
                }

            if route == "/snapshot":
                pre_state = None
                raw_positions = None
                try:
                    if "positions" not in body:
                        raise ValueError("positions is required; use an empty list to report flat")
                    raw_positions = body["positions"]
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
                        market_stress_mult=body.get("market_stress_mult", self.core.market_stress_mult),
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
                        "sleeve_canary": {
                            sid: sleeve.in_canary
                            for sid, sleeve in self.core.sleeves.items()
                        },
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
                canary_entered_by: Optional[str] = None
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
                    trade_realized_pnl = body.get("trade_realized_pnl")
                    filled_notional = body.get("filled_notional")
                    position_id = body.get("position_id")
                    cashflow_producer = body.get("cashflow_producer")
                    cashflow_sequence = body.get("cashflow_sequence")
                    close_producer = body.get("close_producer")
                    close_sequence = body.get("close_sequence")
                    execution_id = body.get("execution_id")
                    pre_state = self.core.snapshot_runtime_state()
                    applied = self.core.on_fill(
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
                        trade_realized_pnl=trade_realized_pnl,
                        filled_notional=filled_notional,
                        position_id=position_id,
                        cashflow_producer=cashflow_producer,
                        cashflow_sequence=cashflow_sequence,
                        close_producer=close_producer,
                        close_sequence=close_sequence,
                        execution_id=execution_id,
                    )
                    if strategy_id in self.core.sleeves:
                        before_canary = False
                        if pre_state is not None:
                            before_sleeve = pre_state.get("sleeves", {}).get(
                                strategy_id, {}
                            )
                            before_canary = bool(
                                getattr(before_sleeve, "in_canary", False)
                            )
                        if (
                            not before_canary
                            and self.core.sleeves[strategy_id].in_canary
                        ):
                            canary_entered_by = "fill"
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
                    "fill_duplicate" if applied is False else "fill",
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
                        "trade_realized_pnl": trade_realized_pnl,
                        "filled_notional": filled_notional,
                        "position_id": position_id,
                        "cashflow_producer": cashflow_producer,
                        "cashflow_sequence": cashflow_sequence,
                        "close_producer": close_producer,
                        "close_sequence": close_sequence,
                        "execution_id": execution_id,
                        "in_canary": self.core.sleeves[strategy_id].in_canary
                        if strategy_id in self.core.sleeves else None,
                        "canary_entered_by": canary_entered_by,
                    },
                )
                if code != 200:
                    return code, error
                if applied is False:
                    return 200, {"ok": True, "duplicate": True}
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
                    pre_state, "config", {
                        "updates": updates, "status": status,
                        "config_changed": pre_state["cfg"] != self.core.cfg,
                    }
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

            if route == "/start_canary":
                pre_state = None
                try:
                    sid = body["strategy_id"]
                    pre_state = self.core.snapshot_runtime_state()
                    self.core.start_canary(sid, now)
                except (KeyError, TypeError, ValueError) as exc:
                    return self._reject(
                        "start_canary_rejected",
                        {"strategy_id": body.get("strategy_id"), "error": str(exc)},
                        pre_state=pre_state,
                    )
                code, error = self._commit(
                    pre_state,
                    "start_canary",
                    {"strategy_id": sid, "timestamp": now},
                )
                if code != 200:
                    return code, error
                return 200, {"ok": True, "sleeve": asdict(self.core.sleeves[sid])}

            return 404, {"error": f"Unknown route: {route}"}


def make_handler(engine: SidecarEngine, auth: Optional[AuthConfig] = None):
    class Handler(BaseHTTPRequestHandler):
        timeout = 10.0

        def _send(self, code: int, payload: Dict[str, Any]) -> None:
            raw = json.dumps(_json_safe(payload), allow_nan=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _headers_within_limit(self) -> bool:
            total = sum(
                len(str(key)) + len(str(value)) + 4
                for key, value in self.headers.items()
            )
            return total <= MAX_HEADER_BYTES

        def _authenticate(self) -> Optional[str]:
            if auth is None or not auth.enabled:
                return "insecure"
            header = self.headers.get("Authorization", "")
            if not header.startswith("Bearer "):
                self._send(401, {"error": "missing bearer token"})
                return None
            token = header[7:].strip()
            role = auth.role_for_token(token)
            if role is None:
                self._send(401, {"error": "invalid bearer token"})
                return None
            return role

        def _require_scope(self, role: str, path: str) -> bool:
            if auth is None or not auth.enabled or role == "insecure":
                return True
            if path == "/health":
                if role in ("operator", "trader"):
                    return True
            elif path in OPERATOR_ROUTES:
                if role == "operator":
                    return True
            elif path in TRADER_ROUTES:
                if role == "trader":
                    return True
            self._send(403, {"error": "token scope does not permit this route"})
            return False

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if not self._headers_within_limit():
                self._send(431, {"error": "request headers too large"})
                return
            role = self._authenticate()
            if role is None:
                return
            if path in POST_ROUTES:
                self._send(405, {"error": f"Method Not Allowed: {path}"})
                return
            if path != "/health":
                self._send(404, {"error": f"Unknown route: {path}"})
                return
            if not self._require_scope(role, path):
                return
            try:
                code, res = engine.handle(path, {})
            except Exception as exc:
                code, res = 500, {"error": f"internal error: {exc}"}
            self._send(code, res)

        def do_POST(self) -> None:
            path = urlsplit(self.path).path
            if not self._headers_within_limit():
                self._send(431, {"error": "request headers too large"})
                return
            role = self._authenticate()
            if role is None:
                return
            if path == "/health":
                self._send(405, {"error": "Method Not Allowed: /health"})
                return
            if path not in POST_ROUTES:
                self._send(404, {"error": f"Unknown route: {path}"})
                return
            if not self._require_scope(role, path):
                return
            raw_lengths = self.headers.get_all("Content-Length", [])
            try:
                if self.headers.get_all("Transfer-Encoding", []):
                    raise ValueError("unsupported Transfer-Encoding")
                if len(raw_lengths) != 1 or not raw_lengths[0].isascii() or not raw_lengths[0].isdigit():
                    raise ValueError("expected one nonnegative decimal Content-Length")
                length = int(raw_lengths[0])
            except (TypeError, ValueError) as exc:
                code, res = engine.reject_malformed(path, f"invalid request framing: {exc}")
                self._send(code, res)
                return
            if length > MAX_BODY_BYTES:
                code, res = engine.reject_malformed(path, f"request body exceeds {MAX_BODY_BYTES} bytes")
                self._send(413 if code == 400 else code, res)
                return
            try:
                raw = self.rfile.read(length)
            except (TimeoutError, socket.timeout) as exc:
                code, res = engine.reject_malformed(path, f"request read timeout: {exc}")
                self._send(code, res)
                return
            if len(raw) != length:
                code, res = engine.reject_malformed(path, "truncated request body")
                self._send(code, res)
                return
            try:
                body = json.loads(
                    raw.decode("utf-8") if raw else "{}",
                    parse_constant=_reject_nonfinite_json,
                    object_pairs_hook=reject_duplicate_keys,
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


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: Tuple[str, int], handler: Any, *, max_workers: int = 8):
        if max_workers < 1:
            raise ValueError("max_workers must be positive")
        self._slots = threading.BoundedSemaphore(max_workers)
        super().__init__(address, handler)

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._slots.acquire(blocking=False):
            body = b'{"error":"server saturated"}'
            response = (
                b"HTTP/1.1 503 Service Unavailable\r\n"
                b"Content-Type: application/json\r\n"
                + f"Content-Length: {len(body)}\r\n".encode("ascii")
                + b"Connection: close\r\n\r\n"
                + body
            )
            try:
                request.settimeout(0.1)
                request.sendall(response)
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class BoundedThreadingHTTPServerV6(BoundedThreadingHTTPServer):
    address_family = socket.AF_INET6


def _is_loopback(host: str) -> bool:
    return host in ("127.0.0.1", "::1", "localhost")


def main() -> None:
    parser = argparse.ArgumentParser(description="RiskCore HTTP Sidecar")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--state", default="state.json")
    parser.add_argument("--audit", default="audit.jsonl")
    parser.add_argument(
        "--operator-token", default=os.environ.get("RISK_OPERATOR_TOKEN")
    )
    parser.add_argument(
        "--trader-token", default=os.environ.get("RISK_TRADER_TOKEN")
    )
    parser.add_argument("--allow-insecure-local-dev", action="store_true")
    parser.add_argument("--max-workers", type=int, default=8)
    args = parser.parse_args()

    auth: Optional[AuthConfig]
    if args.allow_insecure_local_dev:
        if not _is_loopback(args.host):
            parser.error("--allow-insecure-local-dev is only valid on loopback hosts")
        auth = AuthConfig(enabled=False)
    else:
        if not args.operator_token or not args.trader_token:
            parser.error(
                "operator and trader tokens are required unless "
                "--allow-insecure-local-dev is used"
            )
        auth = AuthConfig(
            operator_token=args.operator_token,
            trader_token=args.trader_token,
        )
    if not _is_loopback(args.host):
        print(
            "WARNING: binding outside loopback; place this sidecar behind "
            "authenticated TLS/mTLS and a reverse proxy.",
            flush=True,
        )

    bind_host = "127.0.0.1" if args.host == "localhost" else args.host
    server_type = BoundedThreadingHTTPServerV6 if ":" in bind_host else BoundedThreadingHTTPServer
    with SidecarEngine(Path(args.state), Path(args.audit) if args.audit else None) as engine:
        server = server_type(
            (bind_host, args.port),
            make_handler(engine, auth),
            max_workers=args.max_workers,
        )
        display_host = f"[{args.host}]" if ":" in args.host else args.host
        print(f"RiskCore Sidecar listening on http://{display_host}:{args.port} (state={args.state}, audit={args.audit})")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
