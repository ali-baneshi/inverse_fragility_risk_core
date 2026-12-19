"""Single-command CI verification runner for the entire Inverse Fragility Risk Core repository."""

from __future__ import annotations

import subprocess
import shutil
import sys
import tempfile
import time
from pathlib import Path

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.sidecar import SidecarEngine

SUITE_COUNT = 11
ROOT = Path(__file__).resolve().parent


def _foundry_forge() -> str | None:
    candidates = (shutil.which("forge"), str(Path.home() / ".foundry" / "bin" / "forge"))
    for candidate in candidates:
        if not candidate or not Path(candidate).is_file():
            continue
        try:
            result = subprocess.run([candidate, "--version"], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0 and result.stdout.startswith("forge Version:"):
            return candidate
    return None


def _run_script(cmd: list[str], label: str) -> None:
    t0 = time.perf_counter()
    res = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    dt = (time.perf_counter() - t0) * 1000.0
    if res.returncode != 0:
        print(f"[FAIL] {label} ({dt:.0f} ms)\n{res.stdout}\n{res.stderr}")
        sys.exit(1)
    print(f"[PASS] {label:38s} ({dt:6.0f} ms)")
    if res.stderr:
        print(f"[STDERR] {label}:\n{res.stderr}", file=sys.stderr, end="")


def _check_sidecar_hash_chain() -> None:
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory() as d:
        audit_p = Path(d) / "audit.jsonl"
        with SidecarEngine(Path(d) / "state.json", audit_p) as eng:
            eng.handle("/register_sleeve", {"strategy_id": "A", "equity": 5000})
            code, _ = eng.handle("/register_close_producer", {"producer": "run-all", "reason": "forensics test"})
            if not (code == 200):
                raise AssertionError()
            eng.handle("/snapshot", {"total_equity": 5000, "positions": [{
                "strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC",
                "side": "long", "notional": 5000}], "sleeve_unrealized_pnl": {"A": 0}})
            code, _ = eng.handle("/fill", {"strategy_id": "A", "realized_pnl": 1200.0, "raw_return": 0.24,
                                          "close_producer": "run-all", "close_sequence": 1,
                                          "execution_id": "close-1"})
            if not (code == 200):
                raise AssertionError()
            _, h = eng.handle("/health", {})
            sweep = h["suggested_vault_sweeps"]["A"]
            if not (sweep > 0):
                raise AssertionError()
            code, _ = eng.handle("/capital_flow", {"strategy_id": "A", "delta_amount": -sweep, "is_vault_sweep": True,
                                                  "capital_flow_producer": "run-all", "capital_flow_sequence": 1})
            if not (code == 200):
                raise AssertionError()
            rep_ok = analyze_audit_log(audit_p)
            if not (rep_ok.chain_valid is True):
                raise AssertionError()

            # Tamper detection test
            audit_p.write_text(audit_p.read_text(encoding="utf-8").replace("1200.0", "9200.0"), encoding="utf-8")
            rep_bad = analyze_audit_log(audit_p)
            if not (rep_bad.chain_valid is False and rep_bad.tamper_line == 4):
                raise AssertionError()
    dt = (time.perf_counter() - t0) * 1000.0
    print(f"[PASS] {'Sidecar + VaultSweep + SHA256 Tamper':38s} ({dt:6.0f} ms)")


def main() -> None:
    py = [sys.executable] + (["-" + "O" * sys.flags.optimize] if sys.flags.optimize else [])
    _run_script([*py, "-m", "examples.demo_scenarios"], "12 Hardened Production Scenarios")
    _run_script([*py, "-m", "unittest", "tests.test_adapter_order_failures", "tests.test_trade_realized_pnl", "tests.test_filled_notional", "tests.test_cashflow_replay", "tests.test_close_replay", "tests.test_capital_flow_replay", "tests.test_cli_init_safety", "tests.test_sidecar_ownership", "tests.test_sidecar_io_integrity", "tests.test_sidecar_loopback", "tests.test_volatility_identity", "tests.test_risk_root_validation", "tests.test_structural_boundaries", "tests.test_production_core", "tests.test_economic_accounting", "tests.test_leg_accounting", "tests.test_operational_health", "tests.test_paper_tick_accounting", "tests.test_paper_freshness", "tests.test_paper_feed_health", "tests.test_paper_funding_guard", "tests.test_paper_close_outcome", "tests.test_paper_rate_limit", "tests.test_paper_client_lifecycle", "tests.test_paper_candle_integrity", "tests.test_paper_book_integrity", "tests.test_paper_memory", "tests.test_paper_size_precision", "tests.test_reference_bot_lifecycle", "tests.test_documentation_contract", "tests.test_verification_runner", "tests.test_forensics_metrics", "tests.test_pipeline_replay", "tests.test_release_interfaces", "tests.test_core_release_regressions", "tests.test_paper_release_regressions", "tests.test_research_infrastructure", "tests.test_release_research", "tests.test_synthetic_closure"], "Adapter, Accounting and CLI Checks")
    _run_script([*py, "-m", "tests.test_invariants"], "6,000-Step Adversarial Fuzzer")
    _run_script([*py, "-m", "tests.test_hardening"], "Core Hardening Regressions")
    _run_script([*py, "-m", "tests.test_fault_injection"], "Fault-Injection Stress Drill")
    _run_script([*py, "-m", "inverse_fragility.xray"], "Pre-Flight X-Ray Diagnostics")
    _run_script([*py, "-m", "inverse_fragility.cli", "xray", "examples/sample_trades.csv", "--trials", "5"], "CLI X-Ray on sample_trades.csv")
    _run_script([*py, "-m", "examples.reference_bot"], "1-Year Dual-Sleeve Reference Bot")
    _check_sidecar_hash_chain()
    _run_script([*py, "-m", "research.test_research"], "Path A Real-Data Research (offline)")
    _run_script([*py, "-m", "tests.test_hygiene"], "Repository Hygiene & Doc-Drift Gate")
    forge = _foundry_forge()
    if forge:
        _run_script([forge, "test", "--root", str(ROOT / "contracts")], "Foundry Solidity Tests")
    else:
        print("[SKIP] Foundry forge is not installed")
    print(f"\nALL {SUITE_COUNT} VERIFICATION SUITES PASSED.")


if __name__ == "__main__":
    main()
