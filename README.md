# Inverse Fragility Risk Core

A minimal, **zero-dependency**, market- and strategy-agnostic **Pre-Flight Risk X-Ray**, **Ex-Ante Survival Gate**, **Tamper-Evident Audit Sidecar**, and **Post-Flight Forensics** toolkit built from first principles.

> **Current status:** Research and development only. The public-data paper runner has known crash-recovery, stale-feed, execution, funding, and risk-model gaps and is **not** suitable for unattended strict paper trading or live orders. See `docs/PRODUCTION_READINESS_PLAN.md` for the current findings and verification scope; historical version and run claims below do not certify the present working tree.

> **Core Thesis:** Strategy evidence is uncertain and edges can decay. This project explores modeled pre-trade risk limits, virtual strategy sleeves, and accounting for external withdrawals. These tools do not guarantee strategy performance, venue isolation, custody transfers, or survival.

---

## Architecture Overview

- `xray.py` derives a modeled `RiskConfig`; `risk_core.py` gates intents using modeled risk, reservations, a telemetry lease and virtual sleeves. Valid `reduce_only` intents bypass ordinary risk gates but do not guarantee execution. Structural buckets include explicit `risk_roots` and canonical `root:ASSET` buckets.
- `sidecar.py` serializes requests and binds a SHA-256 audit chain to checkpoints; `forensics.py` checks evidence. The unkeyed, unanchored chain cannot authenticate writers or detect coordinated replacement or rollback.
- `adapter_example.py` illustrates integration; `hyperliquid_paper.py` simulates fills. The Solidity contract is a conceptual, unaudited blueprint.

These components cannot independently verify venue positions or fills, transfer custody, guarantee solvency, or atomically recover the paper broker with the core. See the architecture, exact configuration and operational limitations in `docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md` and `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

---

## Quickstart (Zero External Dependencies — Python 3.10+)

### 1. Run the Complete 11-Suite Verification Runner
```bash
python3 run_all.py
```
Runs the deterministic scenario, adapter, invariant, fault-injection, CLI, research, forensics, and focused regression suites; see `run_all.py` for the current list. These checks do not establish production readiness.

### 2. Pre-Flight X-Ray -> Persistent State -> Trade Evaluation (CLI)
```bash
# 1. X-Ray a CSV of trade returns and derive an exploratory modeled plan
python3 cli.py xray sample_trades.csv --column return --ruin-dd 0.25 --trials 5 --out plan.json

# 2. Initialize RiskCore persistent state from the plan
python3 cli.py init --state state.json --plan plan.json --sleeve trend_A:10000

# 3. Gate an incoming TradeIntent (callable from Python, Node.js, Go, Rust, etc.)
python3 cli.py eval --state state.json \
  --snapshot '{"total_equity": 10000, "positions": [], "asset_daily_returns": {"BTC": 0.04}}' \
  --intent '{"strategy_id": "trend_A", "asset": "BTC", "venue": "binance", "collateral": "USDC", "side": "long", "desired_notional": 8000}'

# 4. If a sidecar audit already exists, verify it (eval writes no audit log)
python3 cli.py forensics sidecar_audit.jsonl
```
`cli.py eval` persists approved entry reservations but has no fill or cancel command. Use disposable state for this diagnostic and the audited sidecar for an actual order lifecycle; do not reset a reservation while an order might still execute.

### 3. Run as an Isolated Local HTTP Sidecar
```bash
export RISK_OPERATOR_TOKEN="$(openssl rand -hex 32)"   # control plane
export RISK_TRADER_TOKEN="$(openssl rand -hex 32)"     # trading adapter
python3 sidecar.py --host 127.0.0.1 --port 8765 --state sidecar_state.json --audit sidecar_audit.jsonl
```
The sidecar exposes `GET /health` and authenticated trading and operator routes, including `/acknowledge_fault`. See the operations guide for route schemas, roles, authentication failures, and migration procedures. Each engine holds advisory locks for its state and audit paths; do not delete their sibling `.lock` files while processes run or use hard-link aliases.

Use fresh sidecar paths for this example; `sidecar_audit.jsonl` appears only after an auditable event. The diagnostic CLI state and its reservations are separate and are not bound to this new audit history.

Capital flows require durable producer identity and sequence; a newly applied flow requires a reconciled snapshot before new risk. It cannot revoke already-approved orders: cancel and reconcile them and record actual fills. Pre-v8 state with sleeves additionally requires capital-history confirmation and separate fault acknowledgement. Only the latest identical event per producer is deduplicated; external identity and history are not independently verified.

**Authentication.** With authentication enabled, every route requires `Authorization: Bearer <token>`; distinct operator and trader tokens are mandatory. The operator token controls privileged operations. Token environment variables are shown above; the guide documents flags, roles and recovery. Non-loopback binds need authenticated TLS/mTLS; `--allow-insecure-local-dev` disables auth for disposable local testing only.

### 4. Example Exchange Adapter (`adapter_example.py`)
This is an illustrative normalized interface, not a drop-in CCXT integration. Closing requires a registered producer and a durable, independently reconciled venue-execution-ID-to-sequence mapping; the demo uses an in-memory mapping that is not crash-safe. See `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.
```python
from adapter_example import GuardedExchange
risk_core.register_close_producer("venue-feed", "operator setup")
safe_ex = GuardedExchange(raw_exchange, risk_core, strategy_id="trend_A", venue="binance",
                          collateral="USDT", close_producer="venue-feed",
                          close_sequence_for_execution=durable_sequence_for_execution)
```

### 5. Run the Full 1-Year Dual-Sleeve Reference Bot & OOS Pipeline
```bash
python3 reference_bot.py
python3 pipeline_demo.py
```

### 5b. Path A — Real-Data Structural-Edge Research
```bash
python3 research/fetch_public_data.py            # fetches and overwrites public snapshot files
python3 research/strategy_research.py            # 5-stage study on the saved snapshot
```
The study uses the checked-out sidecar in process. Fetching and research replace named outputs; `--clean` deletes additional matching files. Preserve evidence first. Default raw data is git-ignored. `reports/path_a_summary.json` is historical, not current; see `research/README.md` for methodology and limitations.

### 6. Live Public-Data Paper Session (Read-Only, No Keys)
```bash
python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/paper_001
python3 forensics.py artifacts/paper_001/audit.jsonl
```
Raw run files (`ticks.jsonl`, `audit.jsonl`, `state.json`, optional `execution.jsonl`, and any redirected console log) remain in the selected output directory. The shown `artifacts/` path is git-ignored; arbitrary selected paths may not be. The runner refuses existing reserved artifact names unless `--clean` deletes its prior raw artifacts; it cannot resume a run. The tracked `reports/live_paper_summary.json` is historical evidence, not an automatically updated report.
The runner polls public Hyperliquid data, gates simulated next-tick displayed-book fills through the sidecar, rounds size to the polled `szDecimals`, and charges taker fees. Approval and fill use the same book without additional latency; stale data is rejected, but blocking requests delay checks. Exposed UTC-hour funding boundaries halt strict mode rather than booking estimates. SIGINT/SIGTERM attempts a close but cannot guarantee one. Broker recovery, minimum order rules, liquidation, and bounded resources are not implemented. No real orders are placed; the probe and internally reconciled ledgers establish neither profitability nor execution realism. See the operations guide for exact assumptions, evidence, and failure boundaries.

---

## Documentation Suite

Read the current limitations and milestones in `docs/PRODUCTION_READINESS_PLAN.md`, the design and financial boundaries in `docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md`, and exact interfaces and procedures in `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`. The remaining `docs/` contain first principles, historical experiments and research notes. `LIVE_AUDIT_REPORT.md` indexes historical runs through core `v0.2.4`; later observations are indexed in `docs/audit_runs/INDEX.md`. `MANIFESTO.md` presents the principles in Persian.

---

## Disclaimer

This codebase is provided for research and engineering purposes. No repository-wide license file is included; the Solidity source and test carry MIT SPDX identifiers. `ExAnteRiskGuard.sol` is a conceptual reference blueprint and has **not** been audited for mainnet deployment with real funds.
