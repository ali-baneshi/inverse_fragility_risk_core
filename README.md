# Inverse Fragility Risk Core

A standard-library research and engineering toolkit for modeled risk gates,
accounting, paper simulation and offline research. It is not a profit-generating
trading bot, a full order-management system, custody software or an exchange
execution adapter. Paper fills are simulations, not live executions. No result
here guarantees future performance or limits realized losses.

Start with the [documentation map](docs/README.md) for the architecture,
operator reference, research protocols and evidence. The [research decision](reports/RESEARCH_UPDATE.md)
is **not to promote a strategy**. [V3](reports/RESEARCH_UPDATE.md#matched-timing-v3)
met the five-of-six primary coverage rule with six usable pairs. V1 had
four and V2 had three. One six-hour pass does not establish reliability
across days or profitability.

## Module maturity and scope

| Module | Scope and maturity |
| --- | --- |
| Risk Core | Tested research kernel for sleeve limits, telemetry, reservations and accounting; depends on truthful caller inputs. |
| HTTP Sidecar | Serialized local integration, state checkpoint and audit chain; requires trusted clients and transport. |
| CLI | Offline X-Ray, initialization, evaluation and forensic tools; evaluation is not order management. |
| Forensics | Checks audit chain and reports metrics; an unkeyed chain cannot authenticate its writer. |
| Paper Runner | Public data, simulated broker, durable local checkpoints and post-run reconciliation; no real orders or automatic resume. |
| Synthetic research | Separates preflight participation from active sizing; conditional on simulated returns and costs. |
| Historical research | Immutable-by-convention snapshots and expanding development folds; no independent blind result. |
| Public observations | Read-only paired books, funding records and displayed-depth scenarios; no account or fill confirmation. |
| Solidity Blueprint | Unaudited conceptual guard: does not execute trades or independently verify off-chain exchange state. |

The Python core and tools use Python 3.10+ and only the standard library at
runtime; state ownership requires POSIX `fcntl`. Foundry is separately required
for Solidity tests. The repository contains `inverse_fragility/`, `examples/`,
`tests/`, `contracts/`, `research/`, `docs/` and `reports/`.

## Quickstart

From the repository root, without installing the package:

```bash
python3 run_all.py
python3 -O run_all.py
work=$(mktemp -d)
python3 -m inverse_fragility.cli xray examples/sample_trades.csv --column return --ruin-dd 0.25 --trials 5 --holding-period-days 1 --out "$work/plan.json"
python3 -m inverse_fragility.cli init --state "$work/state.json" --sleeve trend_A:10000
python3 -m inverse_fragility.cli eval --state "$work/state.json" \
  --snapshot '{"total_equity":10000,"positions":[],"asset_daily_returns":{"BTC":0.04}}' \
  --intent '{"strategy_id":"trend_A","asset":"BTC","venue":"example","collateral":"USDC","side":"long","desired_notional":8000}'
```

The sample initializes a separate default configuration because the X-Ray may
block its plan; `init --plan "$work/plan.json"` only accepts a deployable plan.
`eval` can persist a reservation but cannot fill or cancel it. Use disposable
state and never discard reservations while an order might execute. The 11-Suite
runner also invokes `forge test` when a usable Foundry installation is present.

Installable console commands include `inverse-fragility`,
`inverse-fragility-sidecar`, `inverse-fragility-forensics` and
`inverse-fragility-paper`. Installation is optional; `pip install -e .` installs
the package with no runtime dependencies.

For a public-data paper session, use a fresh output directory and network access:

```bash
mkdir -p artifacts
run_dir=$(mktemp -d artifacts/paper_XXXXXXXX)
python3 -m inverse_fragility.hyperliquid_paper --coin BTC --duration 900 --poll-sec 2 --out-dir "$run_dir" > "$run_dir/console.log" 2>&1
python3 -m inverse_fragility.forensics "$run_dir/audit.jsonl"
```

Inspect exit status and output; `--clean` deletes existing evidence. Logs and
temporary summary storage consume disk. The paper broker cannot resume after a
crash, and displayed depth, fees and funding are modeled rather than verified
executions. The full operator guide is `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

## Model and trust boundaries

The survival cushion is `max(0, realized equity + min(0, unrealized PnL) -
floor)`. `S_price` divides this cushion by modeled dollar volatility; `S_struct`
limits portfolio concentration in asset, venue, collateral and look-through
`root:ASSET` fault domains using supplied `risk_roots`. Canary controls probationary risk and unlocks only
after configured time, trade and return criteria. Recorded deposits, withdrawals
and vault sweeps update accounting but do not move assets. Ulysses configuration
timelocks delay loosening while tightening can apply immediately. See
`docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md` for formulas and assumptions.

`RiskCore.evaluate` trusts the caller's `reduce_only` flag. After syntactic
validation, it approves such an intent before checking the clock, whether the
sleeve is registered, or whether a position exists or would actually shrink.
The caller and venue adapter must verify that reduction; the sidecar can also
block evaluation during an integrity halt. An approval does not guarantee a
successful accounting fill or execution.

The sidecar requires `Authorization: Bearer` authentication by default, with
distinct operator token and trader token roles. Prefer environment-provided
tokens; plain HTTP needs a trusted loopback or authenticated TLS/mTLS proxy.
`/health` reports `audit_enabled` and readiness reasons. Its SHA-256 audit
chain is unkeyed and unanchored: it cannot authenticate a writer or detect a
coordinated rollback. Reconciliation and `/acknowledge_fault` are separate
operator steps. See `SECURITY.md` and the operations guide for recovery,
fault acknowledgement, schemas and exact configuration defaults.

## Research status

The [original synthetic study](reports/FINDINGS.md) is complete. All three
plans stayed in cash. That tests the screen, not active risk reduction.
The separate [active-risk comparison](research/ACTIVE_PROTOCOL.md) found
lower mean drawdown in simulation but did not establish preserved growth.
Neither historical sleeve qualified in the three development folds.

Use the [research guide](research/README.md) to distinguish offline replay,
new public-data collection and verification of retained evidence. A fresh
download is a new dataset. Some published results have tracked summaries
but require local inputs and manifests for full verification. The
[report inventory](reports/README.md) identifies those dependencies.

The [audit index](docs/audit_runs/INDEX.md) and [historical paper report](LIVE_AUDIT_REPORT.md)
describe earlier runs, including historical core v0.2.4, not current
certification. History retains author
metadata, archived data and raw logs;
review privacy and redistribution rights before sharing. `MANIFESTO.md` is in
Persian. Original contributions use the MIT License in `LICENSE`; maintainers
should confirm that choice before publishing.
