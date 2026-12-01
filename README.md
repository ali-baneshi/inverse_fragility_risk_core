# Inverse Fragility Risk Core

A zero-dependency, market- and strategy-agnostic risk X-Ray, ex-ante gate, tamper-evident sidecar and forensic toolkit.

> **Current status:** Research only. The public-data paper runner has crash-recovery, stale-feed, execution, funding and risk-model gaps and is **not** suitable for unattended strict paper trading or live orders. See `docs/PRODUCTION_READINESS_PLAN.md`; historical runs do not certify this tree.

> **Core Thesis:** Edges can decay. Modeled risk limits, virtual sleeves and withdrawal accounting cannot guarantee performance, custody isolation or survival.

---

## Architecture Overview

- `xray.py` derives a modeled `RiskConfig`; `risk_core.py` gates intents using modeled risk, reservations, a telemetry lease and virtual sleeves. Valid `reduce_only` intents bypass ordinary risk gates but do not guarantee execution. Structural buckets include explicit `risk_roots` and canonical `root:ASSET` buckets.
- `sidecar.py` serializes requests and binds a SHA-256 audit chain to checkpoints; `forensics.py` checks evidence. The unkeyed, unanchored chain cannot authenticate writers or detect coordinated replacement or rollback.
- `adapter_example.py` illustrates integration; `hyperliquid_paper.py` simulates fills. The Solidity contract is a conceptual, unaudited blueprint.

These components cannot independently verify venue positions or fills, transfer custody, guarantee solvency, or atomically recover the paper broker. Architecture, configuration and operational limits: `docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md`, `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

---

## Quickstart (Zero External Dependencies — Python 3.10+)

### 1. Run the Complete 11-Suite Verification Runner
```bash
python3 run_all.py
```
Runs offline scenarios, invariant/fault drills and regressions; see `run_all.py`. These checks do not establish readiness.

### 2. Pre-Flight X-Ray -> Persistent State -> Trade Evaluation (CLI)
```bash
python3 cli.py xray sample_trades.csv --column return --ruin-dd 0.25 --trials 5 --out plan.json
python3 cli.py init --state state.json --plan plan.json --sleeve trend_A:10000
python3 cli.py eval --state state.json \
  --snapshot '{"total_equity": 10000, "positions": [], "asset_daily_returns": {"BTC": 0.04}}' \
  --intent '{"strategy_id": "trend_A", "asset": "BTC", "venue": "binance", "collateral": "USDC", "side": "long", "desired_notional": 8000}'

python3 cli.py forensics sidecar_audit.jsonl
```
`eval` persists entry reservations but has no fill/cancel command and writes no audit. Use disposable state for this diagnostic; never reset a reservation while an order might still execute. The final command requires an existing sidecar audit.

### 3. Run as an Isolated Local HTTP Sidecar
See the operations guide for start, `GET /health`, `/acknowledge_fault`, route schemas and recovery. Routes require `Authorization: Bearer <token>` with distinct operator token and trader token unless explicitly disabled for disposable loopback testing; non-loopback binds need authenticated TLS/mTLS. CLI state is separate. Do not delete the sidecar's sibling `.lock` files while processes run or use hard-link aliases.

### 4. Example Exchange Adapter (`adapter_example.py`)
`adapter_example.py` is illustrative, not drop-in CCXT; its close-ID mapping is not crash-safe. See the operations guide.

### 5. Run the Full 1-Year Dual-Sleeve Reference Bot & OOS Pipeline
```bash
python3 reference_bot.py
python3 pipeline_demo.py
```

### 5b. Path A — Real-Data Structural-Edge Research
See `research/README.md` for commands and methodology. Fetching and research overwrite outputs; `--clean` deletes more files. Preserve evidence first. Raw data is ignored; `reports/path_a_summary.json` is historical.

### 6. Live Public-Data Paper Session (Read-Only, No Keys)
```bash
python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/paper_001
```
The ignored directory holds state, ticks, audit and optional execution evidence; redirect console output separately. `--clean` deletes prior artifacts, not resumes them. `reports/live_paper_summary.json` is historical. Approval and simulated fill share displayed depth without extra latency. Blocking calls delay stale-feed checks; exposed UTC-hour funding crossings halt strict mode. SIGINT/SIGTERM attempts but cannot guarantee a close. Recovery, minimum-order rules, liquidation and bounded resources are absent. No real orders are placed; profitability and execution realism are unproven. See the operations guide.

---

## Documentation Suite

Current limitations and milestones: `docs/PRODUCTION_READINESS_PLAN.md`; architecture: `docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md`; interfaces and runbook: `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`. `LIVE_AUDIT_REPORT.md` indexes historical runs through core `v0.2.4`; later runs: `docs/audit_runs/INDEX.md`. `MANIFESTO.md` presents the principles in Persian.

---

## Disclaimer

For research and engineering only. No repository-wide license file is included; the Solidity source and test carry MIT SPDX identifiers. `ExAnteRiskGuard.sol` is an unaudited conceptual blueprint, not for real funds.
