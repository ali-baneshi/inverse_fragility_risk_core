"""Zero-dependency HTTP Sidecar for RiskCore (thread-safe, atomic persistence, JSONL audit log)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import threading
import time
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from risk_core import Position, RiskConfig, RiskCore, TradeIntent


class SidecarEngine:
    """Thread-safe wrapper around RiskCore with atomic state persistence and append-only audit log."""

    def __init__(self, state_path: Path, audit_path: Optional[Path] = None) -> None:
        self.lock = threading.Lock()
        self.state_path = state_path
        self.audit_path = audit_path
        self.last_audit_hash = self._recover_last_hash()
        if state_path.exists():
            self.core = RiskCore.load_state(state_path.read_text(encoding="utf-8"))
        else:
            self.core = RiskCore()

    def _recover_last_hash(self) -> str:
        if not self.audit_path or not self.audit_path.exists():
            return "0" * 64
        last = "0" * 64
        with open(self.audit_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    last = json.loads(line).get("hash", last)
        return last

    def _persist_atomic(self) -> None:
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp.write_text(self.core.dump_state(), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _audit(self, event: str, payload: Dict[str, Any]) -> None:
        if not self.audit_path:
            return
        body = {"ts": round(time.time(), 3), "event": event, **payload, "prev_hash": self.last_audit_hash}
        canonical = json.dumps(body, sort_keys=True, ensure_ascii=False)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        body["hash"] = digest
        self.last_audit_hash = digest
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(body, sort_keys=True, ensure_ascii=False) + "\n")

    def handle(self, route: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        now = float(body.get("now", time.time()))
        with self.lock:
            if route == "/health":
                return 200, {
                    "status": "ok",
                    "total_equity": self.core.total_equity,
                    "sleeves": {k: asdict(v) for k, v in self.core.sleeves.items()},
                    "suggested_vault_sweeps": {
                        k: self.core.suggest_vault_sweep(k) for k in self.core.sleeves
                    },
                    "in_flight_count": len(self.core.in_flight),
                    "recon_mismatch": self.core.recon_mismatch,
                    "last_snapshot_ts": self.core.last_snapshot_ts,
                    "cfg": asdict(self.core.cfg),
                }

            if route == "/capital_flow":
                sid = body["strategy_id"]
                delta = float(body["delta_amount"])
                is_sweep = bool(body.get("is_vault_sweep", False))
                self.core.record_capital_flow(sid, delta, is_vault_sweep=is_sweep)
                self._persist_atomic()
                self._audit("capital_flow", {"strategy_id": sid, "delta_amount": delta, "is_vault_sweep": is_sweep})
                return 200, {"ok": True, "sleeve": asdict(self.core.sleeves[sid]) if sid in self.core.sleeves else None}

            if route == "/register_sleeve":
                sid = body["strategy_id"]
                eq = float(body["equity"])
                self.core.register_sleeve(sid, eq)
                self._persist_atomic()
                self._audit("register_sleeve", {"strategy_id": sid, "equity": eq})
                return 200, {"ok": True, "sleeve": asdict(self.core.sleeves[sid])}

            if route == "/snapshot":
                positions = [
                    Position(**{**p, "risk_roots": tuple(p.get("risk_roots", ()))})
                    for p in body.get("positions", [])
                ]
                self.core.on_snapshot(
                    timestamp=float(body.get("timestamp", now)),
                    confirmed_total_equity=float(body["total_equity"]),
                    positions=positions,
                    asset_daily_returns=body.get("asset_daily_returns"),
                    sleeve_unrealized_pnl=body.get("sleeve_unrealized_pnl"),
                )
                self._persist_atomic()
                self._audit("snapshot", {
                    "total_equity": self.core.total_equity,
                    "n_positions": len(positions),
                    "recon_mismatch": self.core.recon_mismatch,
                })
                return 200, {"ok": True, "recon_mismatch": self.core.recon_mismatch}

            if route == "/evaluate":
                raw_i = dict(body["intent"])
                if "risk_roots" in raw_i:
                    raw_i["risk_roots"] = tuple(raw_i["risk_roots"])
                intent = TradeIntent(**raw_i)
                dec = self.core.evaluate(intent, now=now)
                self._persist_atomic()
                self._audit("evaluate", {"intent": asdict(intent), "decision": asdict(dec)})
                return 200, asdict(dec)

            if route == "/fill":
                self.core.on_fill(
                    order_id=body.get("order_id"),
                    strategy_id=body["strategy_id"],
                    realized_pnl=float(body["realized_pnl"]),
                    raw_return=float(body["raw_return"]),
                    timestamp=float(body.get("timestamp", now)),
                    expected_price=body.get("expected_price"),
                    actual_price=body.get("actual_price"),
                    asset=body.get("asset"),
                )
                self._persist_atomic()
                self._audit("fill", {
                    "strategy_id": body["strategy_id"],
                    "realized_pnl": body["realized_pnl"],
                    "in_canary": self.core.sleeves[body["strategy_id"]].in_canary
                    if body["strategy_id"] in self.core.sleeves else None,
                })
                return 200, {"ok": True}

            if route == "/cancel":
                oid = body["order_id"]
                self.core.on_cancel(oid)
                self._persist_atomic()
                self._audit("cancel", {"order_id": oid})
                return 200, {"ok": True}

            if route == "/config":
                updates = body.get("updates", {})
                new_cfg = replace(self.core.cfg, **updates)
                status = self.core.request_config_update(new_cfg, now=now)
                self._persist_atomic()
                self._audit("config", {"updates": updates, "status": status})
                return 200, {"status": status, "active_cfg": asdict(self.core.cfg)}

            return 404, {"error": f"Unknown route: {route}"}


def make_handler(engine: SidecarEngine):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, payload: Dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            code, res = engine.handle(self.path, {})
            self._send(code, res)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
                code, res = engine.handle(self.path, body)
            except Exception as exc:
                code, res = 400, {"error": str(exc)}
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
