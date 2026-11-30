# Inverse Fragility Risk Core

A minimal, **zero-dependency**, market- and strategy-agnostic **Pre-Flight Risk X-Ray**, **Ex-Ante Survival Gate**, **Tamper-Evident Audit Sidecar**, and **Post-Flight Forensics** toolkit built from first principles.

> **Current status:** Research and development only. The public-data paper runner has known crash-recovery, stale-feed, execution, funding, and risk-model gaps and is **not** suitable for unattended strict paper trading or live orders. See `docs/PRODUCTION_READINESS_PLAN.md` for the current findings and verification scope; historical version and run claims below do not certify the present working tree.

> **Core Thesis:** In crypto and high-volatility markets, the time required to statistically prove whether an edge is alive or dead is often longer than the lifetime of the edge itself. Instead of trying to forecast market probabilities or micromanage open trades during liquidity vacuums, engineer **Inverse Fragility**: expose invisible risks before launch, enforce two dimensionless survival invariants *Ex-Ante* without distorting healthy strategies, isolate strategies in watertight compartments, and sweep realized profits one-way into Cold Storage.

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
+--------------------+   Ex-Ante    +-------------------------------------------+   Atomic JSONL
|  Your Bot / Agent  | --Intent---> | 2. IN-FLIGHT GATE (risk_core / sidecar)   | --(SHA-256)--> audit.jsonl
|  (Any Language)    | <---Decision |  - Rule 0: reduce_only ALWAYS ALLOWED     |                    |
+--------------------+  ALLOW/RESIZE|  - S_price >= min_s_price (vs Floor)      |                    v
          ^             CANARY/REJ  |  - S_struct <= max_s_struct (Look-Through)|    +---------------------------+
          |                         |  - Isolated per-strategy Sleeves + Canary |    | 3. POST-FLIGHT FORENSICS  |
          +-- GuardedExchange       |  - Dead-Man's Lease + Recon Guard         |    |   (forensics.py / cli.py) |
              (adapter_example.py)  |  - In-Flight reserve + Ulysses Timelock   |    |  - Hash-chain tamper check|
                                    |  - Optional market_stress.py Powder-Keg   |    |  - Risk shaved & alerts   |
                                    +---------------------+---------------------+    |  - Operator discipline    |
                                                          | One-Way Vault Sweep      +---------------------------+
                                                          v
                                                [ Cold Reserve Vault ]
```

---

## What Makes This Different

1. **Two Dimensionless Invariants — Zero Covariance Matrices:**
   - **`S_price = (Equity_eff - Floor) / V_portfolio(1σ)`** — measures exact sigmas of simultaneous adverse move until your survival floor, using a **Fast-Attack, Slow-Release** volatility estimator ($\sigma_{\text{eff}} = \max(\sigma_{\text{fast}}, \sigma_{\text{slow}}, \sigma_{\text{floor}}) \cdot M_{\text{stress}} \cdot \sqrt{H}$), worst-case same-side correlation (`= 1.0`), partial hedge credit (`α = 0.25`), and conservative mark-to-market (unrealized losses cut cushion immediately; unrealized gains never inflate `Floor`).
   - Volatility asset identities are stripped and uppercased, so return observations and position or order symbols use the same estimate even when their case or surrounding whitespace differs. Duplicate aliases in one snapshot are rejected.
   - **`S_struct = max(Fault_Domain_Exposure) / Total_Equity`** — caps single points of failure across asset, venue, collateral, **and Look-Through DeFi `risk_roots`** (catching hidden overlap such as `ETH_PERP` + `stETH` sharing `root:ETH`). Fault-key tokens are canonicalized (asset/collateral/root uppercased, venue lowercased, whitespace stripped), and every asset implicitly joins its own `root:ASSET` domain, so `asset="BTC"` and `risk_roots=("BTC",)` always collide in the same structural bulkhead.
2. **Fractal Strategy Isolation + Time-Gated Canary Probation:**
   - Every strategy runs in its own watertight sleeve. A dying strategy drops automatically into **5% real micro-size Canary** and must earn trust back through live profit *plus* elapsed wall time—without dragging down healthy sleeves and without blind rebalancing draining winners into losers.
3. **Production-Hardened Against Real Failure Traps:**
   - Always allows `reduce_only` exits (never traps open positions inside a crash).
   - `In-Flight` order reservation stops millisecond concurrency bursts.
   - `Dead-Man's Lease` (`Fail-Closed`) + `Reconciliation Mismatch Guard` + `NaN/Inf` input guards.
   - Crash-safe atomic JSON state persistence (reboots strictly `Fail-Closed` until live snapshot).
   - **Asymmetric Ulysses Timelock:** tightening safety rules applies in `0s`; loosening waits `24h–48h`.
   - **One-Way Cold Vault Sweep** (`suggest_vault_sweep` / `record_capital_flow`) separates external withdrawals from trading PnL.
4. **Tamper-Evident Audit Trail & On-Chain Blueprint:**
   - `sidecar.py` writes a `SHA-256` hash-chained `audit.jsonl` verifiable by `forensics.py`.
   - `ExAnteRiskGuard.sol` provides a minimal Solidity blueprint for keeping strategy alpha private off-chain while demonstrating on-chain survival limits and a 48h Timelock. It currently checks venue and asset exposure only, uses operator-supplied equity and volatility, and does not transfer vault funds; see the production caveats in `docs/02`.

---

## Quickstart (Zero External Dependencies — Python 3.10+)

### 1. Run the Complete 11-Suite Verification Runner
```bash
python3 run_all.py
```
Executes all 12 production scenarios, the `GuardedExchange` adapter checks, the 5,000-step adversarial invariant fuzzer (populated long/short books, look-through roots, stress multipliers, capital flows, every timelock field, and clock attacks), focused core hardening regressions, the deterministic fault-injection drill, Pre-Flight X-Ray diagnostics, CLI X-Ray, the 1-year Dual-Sleeve Reference Bot, Sidecar `SHA-256` tamper-detection tests, and the offline Path A real-data research harness.

### 2. Pre-Flight X-Ray -> Persistent State -> Trade Evaluation (CLI)
```bash
# 1. X-Ray a CSV of trade returns and derive a safe deployment plan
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

### 3. Run as an Isolated Local HTTP Sidecar
```bash
export RISK_OPERATOR_TOKEN="$(openssl rand -hex 32)"   # control plane
export RISK_TRADER_TOKEN="$(openssl rand -hex 32)"     # trading adapter
python3 sidecar.py --host 127.0.0.1 --port 8765 --state state.json --audit audit.jsonl
```
Exposes `GET /health` and `POST` routes `/register_sleeve`, `/start_canary`, `/snapshot`, `/evaluate`, `/fill`, `/cancel`, `/capital_flow`, `/config`, `/seed_returns`, and `/acknowledge_fault`. Wrong methods return `405`; unknown paths return `404`; malformed or oversized bodies fail before accounting is touched.

Each sidecar holds exclusive advisory locks for its state and audit files. Competing sidecars and CLI state operations fail while either file is owned. Persistent sibling `.lock` files must not be removed while processes are running; use reliable shared `flock` semantics and avoid hard-link aliases. In-process users should close `SidecarEngine` or use it as a context manager.

**Authentication & role separation.** Every non-`/health` route requires an `Authorization: Bearer <token>` header, compared in constant time (`hmac.compare_digest`). Two distinct tokens are mandatory: the **operator token** gates the control plane (`/config`, `/acknowledge_fault`, `/capital_flow`, `/register_sleeve`, `/start_canary`) and the **trader token** gates the data plane (`/health`, `/snapshot`, `/evaluate`, `/fill`, `/cancel`, `/seed_returns`). Authentication is checked *before* the body is parsed, so an unauthenticated or malformed request can never trip `fail_closed` or mutate core state. Tokens come from `--operator-token`/`--trader-token` or `RISK_OPERATOR_TOKEN`/`RISK_TRADER_TOKEN`. The server refuses to bind outside loopback (`127.0.0.1`, `::1`, `localhost`) without authentication and prints a TLS/reverse-proxy warning for any non-loopback bind. For throwaway local testing only, `--allow-insecure-local-dev` disables auth and is rejected on non-loopback hosts.

### 4. Wrap Any Existing Bot in 1 Line (`adapter_example.py`)
```python
from adapter_example import GuardedExchange
safe_ex = GuardedExchange(raw_exchange, risk_core, strategy_id="trend_A", venue="binance", collateral="USDT")
```

### 5. Run the Full 1-Year Dual-Sleeve Reference Bot & OOS Pipeline
```bash
python3 reference_bot.py
python3 pipeline_demo.py
```

### 5b. Path A — Real-Data Structural-Edge Research (Offline, Reproducible)
```bash
python3 research/fetch_public_data.py --clean    # fresh public snapshot + SHA-256 manifest
python3 research/strategy_research.py --clean    # 5-stage study on real Hyperliquid data
```
`research/` is separate from the frozen core (`v0.2.4`) and consumes it only through the `SidecarEngine` contract. Raw datasets are git-ignored; only the compact, dated summary in `reports/path_a_summary.json` is tracked. The current honest outcome: no trend candidate passed the in-sample gates (the edge is entirely top-3-driven), and the carry candidate that passed IS produced zero holdout trades, so it is blocked for lack of out-of-sample evidence. `research/test_research.py` runs the full harness twice on a deterministic synthetic fixture, so `run_all.py` stays offline with no committed data files.

### 6. Live Public-Data Paper Session (Read-Only, No Keys)
```bash
python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean
python3 forensics.py artifacts/live_latest/audit.jsonl
```
Raw run files (`ticks.jsonl`, `audit.jsonl`, `state.json`, `run.log`) are git-ignored and purged after verification; the compact, dated summary is tracked in `reports/live_paper_summary.json`.
`hyperliquid_paper.py` is a thin adapter edge for the public Hyperliquid `info` endpoint. It seeds volatility from recent daily candles, polls the live L2 book, computes the optional crypto stress multiplier from funding and open interest, and runs each decision through the real `SidecarEngine` / `RiskCore` / `Forensics` loop. Paper fills walk the displayed book, pay a taker fee on each side, and are executed on the next tick rather than at the decision mid. Normal exits measure slippage against the decision-tick mid; only exits delayed past `--stale-action-sec` refresh to the current book. Hourly funding is applied on each crossed UTC hour through both the paper broker and `/fill`, so the ledger gap stays meaningful. Volatility observations are sent only when a new UTC-day or symmetric intraday shock exists, so calm ticks never replay one return into `/snapshot`. An independent paper-broker cash ledger, updated only by fills, fees, funding, and injected drift, supplies reconciliation equity; it is never read back from `RiskCore.sleeves`. Entry and exit `levels_consumed` are persisted on trades. Earlier v1–v7 runs are retained only as compact metrics in `LIVE_AUDIT_REPORT.md`; the current live evidence is the fresh post-audit v8 session against the frozen `v0.2.4` core, summarised in `reports/live_paper_summary.json`. Receive time comes from a monotonic local clock so NTP step-backs cannot break a long session, and `exit_slippage_bps` is quantity-weighted across partial exits. No private keys, authenticated endpoints, or real orders are used. The included momentum probe exists to exercise the risk loop; it is not a claimed edge, and the run is not evidence of profitability or tail resilience.

---

## Documentation Suite

Read the complete deep-dive documentation in `docs/` (English) and `MANIFESTO.md` (Persian):

- [**01 — First Principles & Philosophy**](docs/01_FIRST_PRINCIPLES_AND_PHILOSOPHY.md) — Multiplicative growth, variance drag, Knightian uncertainty, endogenous risk, Statistical Fog, Lab Error, Smooth-Line Trap, Inverse Fragility, and the Numéraire Paradox.
- [**02 — Architecture & Design Tradeoffs**](docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md) — The 4 core design constraints, pruning 12 mechanisms, exact formulas, 6 hardened production traps, SHA-256 audit chains, and on-chain guard architecture.
- [**03 — Empirical Experiments & Findings**](docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md) — Monte Carlo results across the design studies, the Path A real-data study, and the live paper sessions, with an explicit label on which have executable code in this repository and which are historical design-study summaries.
- [**04 — Research, Execution & DeFi Playbook**](docs/04_RESEARCH_EXECUTION_AND_DEFI_PLAYBOOK.md) — Forced-flow structural edges, dark-forest microstructure survival, 5-stage anti-self-deception research loop, and DeFi systemic risk checklist.
- [**05 — API, CLI & Operations Guide**](docs/05_API_CLI_AND_OPERATIONS_GUIDE.md) — Full module map, `RiskConfig` parameters, Python API, Sidecar HTTP schema, CLI commands, operational runbook, and boundaries.
- [**Live Public-API Audit Report**](LIVE_AUDIT_REPORT.md) — Dated Hyperliquid BTC paper sessions (v1–v4 against `v0.2.0`, v5 against `v0.2.1`, v6 against `v0.2.2`, v7 against `v0.2.3`, and v8 against `v0.2.4`), ranked audit findings and tradeoffs, live metrics, SHA-256 chain verification, and explicit non-claims.
- [**MANIFESTO.md**](MANIFESTO.md) — Condensed first-principles manifesto in Persian.

---

## Disclaimer

This codebase is provided for research and engineering purposes under the MIT License. `ExAnteRiskGuard.sol` is a conceptual reference blueprint and has **not** been audited for mainnet deployment with real funds.
