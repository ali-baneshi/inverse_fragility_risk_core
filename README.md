# Inverse Fragility Risk Core

A minimal, **zero-dependency**, market- and strategy-agnostic **Pre-Flight Risk X-Ray**, **Ex-Ante Survival Gate**, **Tamper-Evident Audit Sidecar**, and **Post-Flight Forensics** toolkit built from first principles.

> **Current status:** Research and development only. The public-data paper runner has known crash-recovery, stale-feed, execution, funding, and risk-model gaps and is **not** suitable for unattended strict paper trading or live orders. See `docs/PRODUCTION_READINESS_PLAN.md` for the current findings and verification scope; historical version and run claims below do not certify the present working tree.

> **Core Thesis:** Strategy evidence is uncertain and edges can decay. This project explores modeled pre-trade risk limits, virtual strategy sleeves, and accounting for external withdrawals. These tools do not guarantee strategy performance, venue isolation, custody transfers, or survival.

---

## Architecture Overview

```text
                    +-------------------------------------------+
                    |   1. PRE-FLIGHT X-RAY (xray.py / cli.py)  |
                    |  - Tail-bomb & negative skew detection    |
                    |  - Lab overfitting (M-trial noise bar)    |
                    |  - Top-3 lucky outlier & slippage audits  |
                    |  - Inverse-Bootstrap safe_left_f solver   |
                    +---------------------+---------------------+
                                          | derives RiskConfig (explicit sizing formula)
                                          v
+--------------------+   Ex-Ante    +-------------------------------------------+   Hashed JSONL
|  Your Bot / Agent  | --Intent---> | 2. IN-FLIGHT GATE (risk_core / sidecar)   | --(SHA-256)--> audit.jsonl
|  (Any Language)    | <---Decision |  - Validated reduce_only bypasses gates   |                    |
+--------------------+  ALLOW/RESIZE|  - S_price >= min_s_price (vs Floor)      |                    v
          ^             CANARY/REJ  |  - S_struct <= max_s_struct (Look-Through)|    +---------------------------+
          |                         |  - Virtual strategy Sleeves + Canary     |    | 3. POST-FLIGHT FORENSICS  |
          +-- GuardedExchange       |  - Dead-Man's Lease + Recon Guard         |    |   (forensics.py / cli.py) |
              (adapter_example.py)  |  - In-Flight reserve + Ulysses Timelock   |    |  - Hash-chain tamper check|
                                    |  - Optional market_stress.py Powder-Keg   |    |  - Risk shaved & alerts   |
                                    +---------------------+---------------------+    |  - Operator discipline    |
                                                          | External-flow accounting +---------------------------+
                                                          v
                                                [ Operator-managed reserve ]
```

---

## What Makes This Different

1. **Two Modeled Risk Factors — Zero Covariance Matrices:**
   - **`S_price = max(0, Equity_eff - Floor) / V_portfolio(1σ)`** — a modeled adverse-move cushion, not a liquidation prediction. For an observed asset, volatility uses Fast-Attack, Slow-Release estimates ($\sigma_{\text{eff}} = \max(\sigma_{\text{fast}}, \sigma_{\text{slow}}, \sigma_{\text{floor}}) \cdot M_{\text{stress}} \cdot \sqrt{\max(H, 10^{-4})}$), same-side aggregation, and partial hedge credit (`α = 0.25` by default). An unobserved asset uses `max(0.05, vol_floor)` as its daily base. Unrealized losses reduce the cushion; unrealized gains do not raise the realized-equity floor.
   - Volatility asset identities are stripped and uppercased, so return observations and position or order symbols use the same estimate even when their case or surrounding whitespace differs. Duplicate aliases in one snapshot are rejected.
   - **`S_struct = max(Fault_Domain_Exposure) / Total_Equity`** — caps single points of failure across asset, venue, collateral, **and Look-Through DeFi `risk_roots`** (catching hidden overlap such as `ETH_PERP` + `stETH` sharing `root:ETH`). Fault-key tokens are canonicalized (asset/collateral/root uppercased, venue lowercased, whitespace stripped), and every asset implicitly joins its own `root:ASSET` domain, so `asset="BTC"` and `risk_roots=("BTC",)` always collide in the same structural bulkhead.
2. **Virtual Strategy Sleeves + Time-Gated Canary Probation:**
   - Sleeves track separate accounting and use a default 5% Canary exposure cap after a trigger; recovery depends on adapter-supplied trade returns and snapshot time. Global faults, total-equity limits, and shared venue failures can affect all sleeves.
3. **Risk-Guard Mechanisms:**
   - Valid `reduce_only` intents bypass risk gates; the core cannot ensure an exchange accepts or fills an exit.
   - `In-Flight` reservations count approved but unsettled entry exposure. `SidecarEngine` serializes its requests; direct `RiskCore` and the example adapter require external synchronization.
   - `Dead-Man's Lease` (`Fail-Closed`) + `Reconciliation Mismatch Guard` + `NaN/Inf` input guards.
   - Atomic replacement for the sidecar's core checkpoint; it is not an atomic paper-broker ledger. New risk and closing-fill accounting require a fresh snapshot after restart; reduce-only intents remain allowed.
   - **Asymmetric Ulysses Timelock:** tightening applies immediately; the Python default loosening delay is configurable and is 24 hours.
   - **Vault Sweep Accounting** (`suggest_vault_sweep` / `record_capital_flow`) records external capital flows separately from trading PnL; it does not transfer assets.
4. **Tamper-Evident Audit Trail & On-Chain Blueprint:**
   - `sidecar.py` writes a `SHA-256` hash-chained `audit.jsonl` and binds each new event to the core checkpoint contents. The chain is unkeyed and unanchored, so it cannot authenticate a writer or detect a coordinated rewrite or rollback. Older unbound audit/checkpoint pairs halt on startup; see the operations guide.
   - `ExAnteRiskGuard.sol` provides a minimal Solidity blueprint for keeping strategy alpha private off-chain while demonstrating on-chain survival limits and a 48h Timelock. It currently checks venue and asset exposure only, uses operator-supplied equity and volatility, and does not transfer vault funds; see the production caveats in `docs/02`.

---

## Quickstart (Zero External Dependencies — Python 3.10+)

### 1. Run the Complete 11-Suite Verification Runner
```bash
python3 run_all.py
```
Executes all 12 production scenarios, the `GuardedExchange` adapter checks, the 6,000-step adversarial invariant fuzzer (populated long/short books, look-through roots, stress multipliers, capital flows, every timelock field, and clock attacks), focused core hardening regressions, the deterministic fault-injection drill, Pre-Flight X-Ray diagnostics, CLI X-Ray, the 1-year Dual-Sleeve Reference Bot, Sidecar `SHA-256` tamper-detection tests, and the offline Path A real-data research harness.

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

# 4. Verify a Sidecar audit log (CLI eval updates state only; it does not write audit.jsonl)
python3 cli.py forensics audit.jsonl
```
`cli.py eval` persists approved entry reservations but has no fill or cancel command. Use disposable state for this diagnostic and the audited sidecar for an actual order lifecycle; do not reset a reservation while an order might still execute.

### 3. Run as an Isolated Local HTTP Sidecar
```bash
export RISK_OPERATOR_TOKEN="$(openssl rand -hex 32)"   # control plane
export RISK_TRADER_TOKEN="$(openssl rand -hex 32)"     # trading adapter
python3 sidecar.py --host 127.0.0.1 --port 8765 --state state.json --audit audit.jsonl
```
Exposes `GET /health` and `POST` routes `/register_sleeve`, `/start_canary`, `/snapshot`, `/evaluate`, `/fill`, `/cancel`, `/capital_flow`, `/config`, `/seed_returns`, and `/acknowledge_fault`. Wrong methods return `405`; unknown paths return `404`; malformed or oversized bodies fail before accounting is touched.

Each sidecar holds exclusive advisory locks for its state and audit files. Competing sidecars and CLI state operations fail while either file is owned. Persistent sibling `.lock` files must not be removed while processes are running; use reliable shared `flock` semantics and avoid hard-link aliases. In-process users should close `SidecarEngine` or use it as a context manager.

**Authentication & role separation.** With authentication enabled, every route, including `/health`, requires an `Authorization: Bearer <token>` header, compared in constant time (`hmac.compare_digest`). Two distinct tokens are mandatory: the **operator token** gates the control plane (`/config`, `/acknowledge_fault`, `/capital_flow`, `/register_sleeve`, `/start_canary`) and the **trader token** gates the data plane (`/snapshot`, `/evaluate`, `/fill`, `/cancel`, `/seed_returns`); either token can read `/health`. Authentication is checked before the body is parsed. Tokens come from `--operator-token`/`--trader-token` or `RISK_OPERATOR_TOKEN`/`RISK_TRADER_TOKEN`. The server refuses unauthenticated binds except `127.0.0.1`, `::1`, and `localhost`; it binds `localhost` directly as `127.0.0.1`. Non-loopback binds produce a TLS/reverse-proxy warning. For throwaway local testing only, `--allow-insecure-local-dev` disables auth.

### 4. Example Exchange Adapter (`adapter_example.py`)
This is an illustrative normalized interface, not a drop-in CCXT integration; it requires explicit position marks and confirmed complete fill fields. See `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md` for its limitations.
```python
from adapter_example import GuardedExchange
safe_ex = GuardedExchange(raw_exchange, risk_core, strategy_id="trend_A", venue="binance", collateral="USDT")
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
`research/` calls the checked-out `SidecarEngine` in-process, not over HTTP. Fetching overwrites the named snapshot files and the study replaces its named state and audit outputs; the optional `--clean` deletes additional matching files. Preserve needed evidence first. Default raw datasets are git-ignored; the compact, dated summary in `reports/path_a_summary.json` describes a historical run against an earlier core, not the present working tree. In that run, no trend candidate passed the in-sample gates and the carry candidate that passed produced zero holdout trades. `research/test_research.py` runs the harness twice on a deterministic synthetic fixture, so `run_all.py` stays offline with no committed data files.

### 6. Live Public-Data Paper Session (Read-Only, No Keys)
```bash
python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/paper_001
python3 forensics.py artifacts/paper_001/audit.jsonl
```
Raw run files (`ticks.jsonl`, `audit.jsonl`, `state.json`, optional `execution.jsonl`, and any redirected console log) remain in the selected output directory. The shown `artifacts/` path is git-ignored; arbitrary selected paths may not be. The runner requires a fresh directory unless `--clean` explicitly deletes its prior raw artifacts; it cannot resume a run. The tracked `reports/live_paper_summary.json` is historical evidence, not an automatically updated report.
`hyperliquid_paper.py` polls the public Hyperliquid `info` endpoint and passes simulated decisions through `SidecarEngine` and `RiskCore`. Simulated fills walk displayed depth on a later tick, round quantity down using polled `szDecimals`, and charge a configured taker fee; risk approval and execution use that same book with no additional latency. Exit slippage uses the original decision-mid reference across stale delays and partial-exit retries. The broker cash ledger is independent of the core, but is not atomically persisted with it. An exposed UTC-hour crossing halts with unresolved funding rather than booking an estimate; the CLI cannot enable estimated funding. Books with future, excessively old, backward, or frozen timestamps are rejected, subject to the local and venue clocks being trustworthy. A rejected feed at shutdown or an accepted-book gap of 60 seconds by default fails the session and attempts a sticky fault; the check cannot interrupt a blocked request. The CLI handles SIGINT/SIGTERM by attempting an orderly close, not by guaranteeing immediate or successful liquidation; see the runbook. Minimum order constraints, liquidation, and long-run resource bounds are not enforced. No private keys or real orders are used. The momentum probe exercises the plumbing, not a claimed edge; neither a short run nor a zero ledger gap demonstrates realistic execution or profitability.

---

## Documentation Suite

Read the complete deep-dive documentation in `docs/` (English) and `MANIFESTO.md` (Persian):

- [**01 — First Principles & Philosophy**](docs/01_FIRST_PRINCIPLES_AND_PHILOSOPHY.md) — Multiplicative growth, variance drag, Knightian uncertainty, endogenous risk, Statistical Fog, Lab Error, Smooth-Line Trap, Inverse Fragility, and the Numéraire Paradox.
- [**02 — Architecture & Design Tradeoffs**](docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md) — The 4 core design constraints, pruning 12 mechanisms, exact formulas, 6 hardened production traps, SHA-256 audit chains, and on-chain guard architecture.
- [**03 — Empirical Experiments & Findings**](docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md) — Monte Carlo results across the design studies, the Path A real-data study, and the live paper sessions, with an explicit label on which have executable code in this repository and which are historical design-study summaries.
- [**04 — Research, Execution & DeFi Playbook**](docs/04_RESEARCH_EXECUTION_AND_DEFI_PLAYBOOK.md) — Forced-flow structural edges, dark-forest microstructure survival, 5-stage anti-self-deception research loop, and DeFi systemic risk checklist.
- [**05 — API, CLI & Operations Guide**](docs/05_API_CLI_AND_OPERATIONS_GUIDE.md) — Full module map, `RiskConfig` parameters, Python API, Sidecar HTTP schema, CLI commands, operational runbook, and boundaries.
- [**Historical Live Public-API Audit**](LIVE_AUDIT_REPORT.md) — Index of dated BTC paper sessions through historical core `v0.2.4` and an immutable Git reference to the complete report; later runs are indexed in `docs/audit_runs/INDEX.md`.
- [**MANIFESTO.md**](MANIFESTO.md) — Condensed first-principles manifesto in Persian.

---

## Disclaimer

This codebase is provided for research and engineering purposes. No repository-wide license file is included; the Solidity source and test carry MIT SPDX identifiers. `ExAnteRiskGuard.sol` is a conceptual reference blueprint and has **not** been audited for mainnet deployment with real funds.
