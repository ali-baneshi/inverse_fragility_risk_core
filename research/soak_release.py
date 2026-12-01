"""Continuous loopback exercise of the paper runner and risk sidecar.

Run with ``python -m research.soak_release --output artifacts/soak_release_check``.
The optional smoke mode is for validating this harness, not a release soak.
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from examples.adapter_example import GuardedExchange
from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.hyperliquid_paper import HyperliquidPublicClient, PaperConfig, PaperSession, StopRequest
from inverse_fragility.risk_core import RiskCore
from inverse_fragility.sidecar import (
    OPERATOR_ROUTES, AuthConfig, BoundedThreadingHTTPServer, SidecarEngine,
    _state_digest, make_handler,
)


ROOT = Path(__file__).resolve().parents[1]
OPERATOR = "loopback-soak-operator"
TRADER = "loopback-soak-trader"


class Feed:
    def __init__(self, clock: Any) -> None:
        self.clock = clock
        self.requests = 0
        self.injected_failures = 0
        self.lock = threading.Lock()
        self.started = time.monotonic()

    def response(self, request: dict[str, Any]) -> tuple[int, Any]:
        with self.lock:
            self.requests += 1
            count = self.requests
            if count % 97 == 0:
                self.injected_failures += 1
                return 503, {"error": "injected transient outage"}
        elapsed = time.monotonic() - self.started
        mid = 100.0 * (1.0 + 0.003 * math.sin(elapsed / 12.0))
        spread = 0.03 + 0.01 * (1.0 + math.sin(elapsed / 17.0))
        if request.get("type") == "l2Book":
            bid, ask = mid - spread / 2, mid + spread / 2
            depth = 0.25 if int(elapsed) % 19 < 4 else 100.0
            return 200, {"coin": "BTC", "time": int(self.clock() * 1000), "levels": [
                [{"px": str(bid), "sz": str(depth)}],
                [{"px": str(ask), "sz": str(depth)}],
            ]}
        if request.get("type") == "metaAndAssetCtxs":
            return 200, [{"universe": [{"name": "BTC", "szDecimals": 5}]}, [{
                "markPx": str(mid), "midPx": str(mid), "funding": "0.00001",
                "openInterest": "1000", "dayNtlVlm": "10000000",
            }]]
        return 400, {"error": "unexpected feed request"}


def feed_handler(feed: Feed) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            try:
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                code, payload = feed.response(data)
                raw = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                if code == 503:
                    self.send_header("Retry-After", "0")
                self.end_headers()
                self.wfile.write(raw)
            except (OSError, ValueError, KeyError):
                self.close_connection = True

        def log_message(self, format: str, *args: Any) -> None:
            pass
    return Handler


class HttpEngine:
    def __init__(self, engine: SidecarEngine, port: int) -> None:
        self.engine = engine
        self.core = engine.core
        self.startup_integrity_halt = engine.startup_integrity_halt
        self.port = port
        self.requests = 0
        self.elapsed_total = 0.0
        self.elapsed_max = 0.0

    def handle(self, route: str, body: dict[str, Any], now: float | None = None) -> tuple[int, Any]:
        del now
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        started = time.monotonic()
        try:
            token = OPERATOR if route in OPERATOR_ROUTES else TRADER
            connection.request("POST", route, json.dumps(body), {
                "Authorization": f"Bearer {token}", "Content-Type": "application/json",
            })
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            elapsed = time.monotonic() - started
            self.requests += 1
            self.elapsed_total += elapsed
            self.elapsed_max = max(self.elapsed_max, elapsed)
            connection.close()

    def mark_fault(self, reason: str, now: float | None = None) -> tuple[int, Any]:
        return self.engine.mark_fault(reason, now=now)


class TimedPaperSession(PaperSession):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.tick_seconds_total = 0.0
        self.tick_seconds_max = 0.0

    def _tick(self, ticks_file: Any) -> None:
        start = time.monotonic()
        try:
            super()._tick(ticks_file)
        finally:
            elapsed = time.monotonic() - start
            self.tick_seconds_total += elapsed
            self.tick_seconds_max = max(self.tick_seconds_max, elapsed)


class FlatExchange:
    def fetch_total_equity(self) -> float:
        return 10000.0

    def fetch_positions(self) -> list[Any]:
        return []


def rss_bytes() -> int | None:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def accepted(proxy: HttpEngine, route: str, body: dict[str, Any]) -> Any:
    code, payload = proxy.handle(route, body)
    if code != 200:
        raise RuntimeError(f"{route} rejected: {code} {payload}")
    return payload


def exercise_auxiliary(proxy: HttpEngine, sequence: int) -> int:
    equity = proxy.core.sleeves["aux"].equity
    positions = [{"strategy_id": "aux", "asset": asset, "venue": "mock", "collateral": "USDC",
                  "side": "long", "notional": 100.0, "position_id": identity,
                  "unrealized_pnl": mark}
                 for asset, identity, mark in (("BTC", "loss", -1.0), ("ETH", "gain", 1.0))]
    accepted(proxy, "/snapshot", {"total_equity": equity, "positions": positions,
                                   "sleeve_unrealized_pnl": {"aux": 0.0}})
    for identity, amount, complete in (("loss", -0.4, False), ("loss", -0.6, True), ("gain", 1.0, True)):
        sequence += 1
        accepted(proxy, "/fill", {"strategy_id": "aux", "position_id": identity,
            "realized_pnl": amount, "raw_return": amount / 100.0,
            "released_unrealized_pnl": amount, "counts_for_canary": complete,
            "close_producer": "soak-close", "close_sequence": sequence,
            "execution_id": f"soak-{sequence}"})
    return sequence


def chain_result(engine: SidecarEngine, output: Path) -> dict[str, Any]:
    report = analyze_audit_log(output / "audit.jsonl")
    checkpoint = json.loads((output / "state.json").read_text())
    sidecar_metadata = checkpoint.pop("_sidecar", {})
    state_hash = _state_digest(checkpoint)
    return {"valid": report.chain_valid, "head_hash": report.head_hash,
            "head_state_hash": report.head_state_hash, "state_hash": state_hash,
            "state_matches": report.head_state_hash == state_hash,
            "checkpoint_matches": sidecar_metadata.get("last_audit_hash") == report.head_hash,
            "events": report.total_events, "faults": report.fault_halts,
            "reservations": len(engine.core.in_flight)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--duration", type=float, default=1860.0)
    parser.add_argument("--smoke", action="store_true", help="allow a short harness check; not a release soak")
    args = parser.parse_args()
    if not math.isfinite(args.duration) or args.duration <= 0 or (not args.smoke and args.duration < 1800):
        parser.error("duration must be at least 1800 seconds unless --smoke is set")
    output = args.output.resolve()
    if not output.is_relative_to((ROOT / "artifacts").resolve()):
        parser.error("output must be inside the git-ignored artifacts directory")
    output.mkdir(parents=True, exist_ok=False)
    paper_dir, aux_dir = output / "paper", output / "aux"
    paper_dir.mkdir()
    aux_dir.mkdir()
    start_wall = time.time()
    start_mono = time.monotonic()
    synthetic_start = (math.floor(start_wall / 3600) + 1) * 3600 - 120
    clock = lambda: synthetic_start + time.monotonic() - start_mono
    feed = Feed(clock)
    feed_server = ThreadingHTTPServer(("127.0.0.1", 0), feed_handler(feed))
    servers: list[Any] = [feed_server]
    engines: list[SidecarEngine] = []
    client = None
    session = None
    try:
        threading.Thread(target=feed_server.serve_forever, daemon=True).start()
        proxies = []
        for directory in (paper_dir, aux_dir):
            engine = SidecarEngine(directory / "state.json", directory / "audit.jsonl", clock=clock)
            engines.append(engine)
            server = BoundedThreadingHTTPServer(("127.0.0.1", 0), make_handler(
                engine, AuthConfig(operator_token=OPERATOR, trader_token=TRADER)))
            servers.append(server)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            proxies.append(HttpEngine(engine, server.server_port))
        paper, aux = proxies
        accepted(paper, "/register_sleeve", {"strategy_id": "paper", "equity": 10000.0})
        accepted(aux, "/register_sleeve", {"strategy_id": "aux", "equity": 10000.0})
        accepted(aux, "/register_close_producer", {"producer": "soak-close", "reason": "loopback soak"})
        close_sequence = exercise_auxiliary(aux, 0)
        accepted(aux, "/capital_flow", {"strategy_id": "aux", "delta_amount": 10.0,
            "capital_flow_producer": "soak-capital", "capital_flow_sequence": 1})
        accepted(aux, "/capital_flow", {"strategy_id": "aux", "delta_amount": -10.0,
            "is_vault_sweep": True, "capital_flow_producer": "soak-capital", "capital_flow_sequence": 2})
        adapter_core = RiskCore()
        adapter_core.register_sleeve("adapter", 10000.0)
        adapter = GuardedExchange(FlatExchange(), adapter_core, "adapter", "mock")
        client = HyperliquidPublicClient(host="127.0.0.1", port=feed_server.server_port,
            use_tls=False, clock=clock, base_backoff_sec=0.01, max_backoff_sec=0.05)
        cfg = PaperConfig("BTC", "paper", 10000.0, args.duration, 1.0, 5.0, 3.0, 30.0,
                          0.1, 1.0, 5.0, 5.0, 15.0, paper_dir,
                          allow_estimated_funding=True)
        stop = StopRequest()
        session = TimedPaperSession(paper, client, cfg, paper_dir / "ticks.jsonl", clock=clock,
                                    stop_request=stop)
        rss_start: int | None = None
        rss_peak: int | None = None
        rss_end: int | None = None
        checks = 0
        monitor_stop = threading.Event()
        monitor_errors: list[str] = []
        def monitor() -> None:
            nonlocal checks, close_sequence, rss_start, rss_peak, rss_end
            try:
                with (output / "metrics.jsonl").open("w") as metrics:
                    while not monitor_stop.wait(1.0):
                        adapter.sync_snapshot(now=clock())
                        checks += 1
                        if checks == 1 or checks % 30 == 0:
                            if checks > 1:
                                close_sequence = exercise_auxiliary(aux, close_sequence)
                            rss = rss_bytes()
                            if rss is not None:
                                if rss_start is None:
                                    rss_start = rss
                                rss_peak = max(rss_peak or rss, rss)
                                rss_end = rss
                            with engines[0].lock:
                                core = paper.core
                                sleeve = core.sleeves["paper"]
                                sample = {"elapsed_sec": time.monotonic() - start_mono, "rss_bytes": rss,
                                    "ticks": session.tick_index, "fault_halted": core.fault_halted,
                                    "reservations": len(core.in_flight), "equity": sleeve.equity,
                                    "floor": sleeve.floor, "feed_retries": client.retry_count,
                                    "feed_errors": dict(client.http_failure_counts),
                                    "http_requests": paper.requests, "http_max_ms": paper.elapsed_max * 1000,
                                    "tick_max_ms": session.tick_seconds_max * 1000}
                            metrics.write(json.dumps(sample) + "\n")
                            metrics.flush()
                            if sample["fault_halted"] or sample["reservations"] > core.cfg.max_in_flight_reservations:
                                raise RuntimeError(f"paper invariant violation: {sample}")
            except Exception as exc:
                monitor_errors.append(f"{type(exc).__name__}: {exc}")
                stop.signal_number = 1
        monitor_thread = threading.Thread(target=monitor, daemon=True)
        monitor_thread.start()
        try:
            session.run()
        finally:
            monitor_stop.set()
            monitor_thread.join()
        final_rss = rss_bytes()
        if final_rss is not None:
            if rss_start is None:
                rss_start = final_rss
            rss_peak = max(rss_peak or final_rss, final_rss)
            rss_end = final_rss
        elapsed = time.monotonic() - start_mono
        paper_chain = chain_result(engines[0], paper_dir)
        aux_chain = chain_result(engines[1], aux_dir)
        partial_fills = sum(1 for tick in session.ticks
                            if isinstance(tick.get("action"), dict) and tick["action"].get("partial") is True)
        result = {"mode": "local loopback", "release_duration_valid": elapsed >= 1800 and not args.smoke,
            "wall_duration_seconds": elapsed, "ticks": session.tick_index, "trades": len(session.trades),
            "partial_fills": partial_fills, "funding_fills": session.funding_fills, "feed_requests": feed.requests,
            "injected_http_failures": feed.injected_failures, "http_retries": client.retry_count,
            "adapter_snapshots": checks, "aux_close_fills": close_sequence,
            "rss_start_bytes": rss_start, "rss_peak_bytes": rss_peak,
            "rss_end_bytes": rss_end, "paper_chain": paper_chain,
            "aux_chain": aux_chain, "paper_error": session.error, "monitor_errors": monitor_errors,
            "tick_mean_ms": 1000 * session.tick_seconds_total / max(1, session.tick_index),
            "tick_max_ms": 1000 * session.tick_seconds_max,
            "http_mean_ms": 1000 * paper.elapsed_total / max(1, paper.requests),
            "http_max_ms": 1000 * paper.elapsed_max}
        coverage = (args.smoke or (elapsed >= 1800 and len(session.trades) > 0 and partial_fills > 0
                    and session.funding_fills > 0 and client.retry_count > 0 and close_sequence > 3))
        result["coverage_satisfied"] = coverage
        ok = (coverage and session.error is None and not monitor_errors and all(item["valid"] and item["state_matches"]
              and item["checkpoint_matches"] and
              item["faults"] == 0 and item["reservations"] == 0 for item in (paper_chain, aux_chain)))
        result["passed"] = ok
        (output / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))
        return 0 if ok else 1
    finally:
        if client is not None:
            client.close()
        for server in reversed(servers):
            server.shutdown()
            server.server_close()
        for engine in reversed(engines):
            engine.close()


if __name__ == "__main__":
    raise SystemExit(main())
