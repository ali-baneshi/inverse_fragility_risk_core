"""Single-command CI verification runner for the entire Inverse Fragility Risk Core repository."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from pathlib import Path

from forensics import analyze_audit_log
from sidecar import SidecarEngine

SUITE_COUNT = 11


def _run_script(cmd: list[str], label: str) -> None:
    t0 = time.perf_counter()
    res = subprocess.run(cmd, capture_output=True, text=True)
    dt = (time.perf_counter() - t0) * 1000.0
    if res.returncode != 0:
        print(f"[FAIL] {label} ({dt:.0f} ms)\n{res.stdout}\n{res.stderr}")
        sys.exit(1)
    print(f"[PASS] {label:38s} ({dt:6.0f} ms)")
    if res.stderr:
        print(f"[STDERR] {label}:\n{res.stderr}", file=sys.stderr, end="")


def _check_sidecar_hash_chain() -> None:
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions; disable optimization")
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory() as d:
        audit_p = Path(d) / "audit.jsonl"
        eng = SidecarEngine(Path(d) / "state.json", audit_p)
        eng.handle("/register_sleeve", {"strategy_id": "A", "equity": 5000})
        code, _ = eng.handle("/register_close_producer", {"producer": "run-all", "reason": "forensics test"})
        assert code == 200
        eng.handle("/snapshot", {"total_equity": 5000, "positions": [{
            "strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC",
            "side": "long", "notional": 5000}], "sleeve_unrealized_pnl": {"A": 0}})
        code, _ = eng.handle("/fill", {"strategy_id": "A", "realized_pnl": 1200.0, "raw_return": 0.24,
                                      "close_producer": "run-all", "close_sequence": 1,
                                      "execution_id": "close-1"})
        assert code == 200
        _, h = eng.handle("/health", {})
        sweep = h["suggested_vault_sweeps"]["A"]
        assert sweep > 0
        code, _ = eng.handle("/capital_flow", {"strategy_id": "A", "delta_amount": -sweep, "is_vault_sweep": True,
                                              "capital_flow_producer": "run-all", "capital_flow_sequence": 1})
        assert code == 200
        rep_ok = analyze_audit_log(audit_p)
        assert rep_ok.chain_valid is True

        # Tamper detection test
        audit_p.write_text(audit_p.read_text(encoding="utf-8").replace("1200.0", "9200.0"), encoding="utf-8")
        rep_bad = analyze_audit_log(audit_p)
        assert rep_bad.chain_valid is False and rep_bad.tamper_line == 4
        eng.close()
    dt = (time.perf_counter() - t0) * 1000.0
    print(f"[PASS] {'Sidecar + VaultSweep + SHA256 Tamper':38s} ({dt:6.0f} ms)")


def main() -> None:
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions; disable optimization")
    py = sys.executable
    _run_script([py, "demo_scenarios.py"], "12 Hardened Production Scenarios")
    _run_script([py, "-m", "unittest", "test_adapter_order_failures", "test_trade_realized_pnl", "test_filled_notional", "test_cashflow_replay", "test_close_replay", "test_capital_flow_replay", "test_cli_init_safety", "test_sidecar_ownership", "test_sidecar_io_integrity", "test_sidecar_loopback", "test_volatility_identity", "test_risk_root_validation", "test_structural_boundaries", "test_production_core", "test_economic_accounting", "test_leg_accounting", "test_operational_health", "test_paper_tick_accounting", "test_paper_freshness", "test_paper_feed_health", "test_paper_funding_guard", "test_paper_close_outcome", "test_paper_rate_limit", "test_paper_client_lifecycle", "test_paper_candle_integrity", "test_paper_book_integrity", "test_paper_memory", "test_paper_size_precision", "test_reference_bot_lifecycle", "test_documentation_contract", "test_verification_runner", "test_forensics_metrics", "test_pipeline_replay"], "Adapter, Accounting and CLI Checks")
    _run_script([py, "test_invariants.py"], "6,000-Step Adversarial Fuzzer")
    _run_script([py, "test_hardening.py"], "Core Hardening Regressions")
    _run_script([py, "test_fault_injection.py"], "Fault-Injection Stress Drill")
    _run_script([py, "xray.py"], "Pre-Flight X-Ray Diagnostics")
    _run_script([py, "cli.py", "xray", "sample_trades.csv", "--trials", "5"], "CLI X-Ray on sample_trades.csv")
    _run_script([py, "reference_bot.py"], "1-Year Dual-Sleeve Reference Bot")
    _check_sidecar_hash_chain()
    _run_script([py, "research/test_research.py"], "Path A Real-Data Research (offline)")
    _run_script([py, "test_hygiene.py"], "Repository Hygiene & Doc-Drift Gate")
    print(f"\nALL {SUITE_COUNT} VERIFICATION SUITES PASSED.")


if __name__ == "__main__":
    main()
