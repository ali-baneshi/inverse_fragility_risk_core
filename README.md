# Inverse Fragility Risk Core

**Research project, not production trading software.** This explores risk gates,
accounting and paper simulation. It is not an exchange, trading service,
recommendation, guarantee or custody system. Do not use it for live orders or
unattended strict paper trading.

## What it does

**Verified in code:** `xray.py` analyzes returns; `risk_core.py` gates intents
using modeled price, concentration, reservations and a telemetry lease.
`sidecar.py` serves HTTP and writes an audit analyzed by `forensics.py`.
`hyperliquid_paper.py` simulates fills on public data without keys or real
orders. `ExAnteRiskGuard.sol` is an unaudited blueprint.

**Modeling assumption:** Inputs describe positions, equity, volatility, returns
and executions truthfully. Sleeves are not separate accounts; examples and
defaults are not validated strategies or recommendations.

**Out of scope / not guaranteed:** The gate cannot verify venue truth, prevent
execution or liquidation, flatten positions, move assets or bound losses. Tests
cannot prove security or profitability. Reduce-only approval is
not a close; integrity halts can block sidecar calls.

## Important limitations

- **Paper:** Displayed L2, lot flooring and taker fees are simulated, not venue
  fills. Approval and execution share a book. Queue, hidden liquidity,
  post-approval movement, venue minimums, margin and liquidation are unmodeled.
  An hourly funding crossing with exposure halts the strict CLI unbooked.
- **Durability:** Paper broker/core persistence is not atomic; paper cannot
  resume after a crash. Exceptions or failed closes can leave exposure open.
  Tick, trade, equity and audit history are unbounded.
- **Integrity:** Unkeyed, unanchored hashes cannot authenticate writers, stop
  coordinated replacement or detect matching rollback. Event deduplication is
  bounded and identity-dependent. `adapter_example.py` is not production-ready.
- **Transport:** HTTP is plaintext; use authenticated TLS outside a trusted
  local environment. `/health` does not verify the feed, venue or broker.
  Feed checks cannot detect every stale or incorrect price.

Blockers: `docs/PRODUCTION_READINESS_PLAN.md`; architecture and formulas:
`docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md`; interfaces and limits:
`docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

## Offline quickstart

Python 3.10+ and POSIX `fcntl` are required; Python uses the standard library.
Separate Solidity tests require Foundry.

```bash
python3 run_all.py
```

The 11-Suite runner exercises offline scenarios and regressions, not readiness.
This example creates disposable files and submits no orders:

```bash
work=$(mktemp -d)
python3 cli.py xray sample_trades.csv --column return --ruin-dd 0.25 --trials 5 --out "$work/plan.json"
python3 cli.py init --state "$work/state.json" --plan "$work/plan.json" --sleeve trend_A:10000
python3 cli.py eval --state "$work/state.json" \
  --snapshot '{"total_equity":10000,"positions":[],"asset_daily_returns":{"BTC":0.04}}' \
  --intent '{"strategy_id":"trend_A","asset":"BTC","venue":"example","collateral":"USDC","side":"long","desired_notional":8000}'
```

`eval` can persist reservations but has no fill/cancel or audit. Never reset a
reservation while an order might execute. The guide covers operator token and
trader tokens, `Authorization: Bearer`, `/health`, `/acknowledge_fault`, locks
and recovery. `risk_roots` add `root:ASSET` look-through buckets.

## Public-data paper example

Network and system CA certificates are required. Use a fresh directory;
`--clean` deletes evidence, not resumes.

```bash
mkdir -p artifacts
run_dir=$(mktemp -d artifacts/paper_XXXXXXXX)
python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir "$run_dir" > "$run_dir/console.log" 2>&1 &&
python3 forensics.py "$run_dir/audit.jsonl"
```

Inspect exit status and artifacts; failures can prevent a summary. A short run
cannot establish edge, execution realism or recovery. See the guide for stop,
restart, output, funding, feed and shutdown boundaries.

## Research and sharing

`reference_bot.py` and `pipeline_demo.py` are synthetic. `research/README.md`
describes a historical-data study; fetching/research can overwrite data.
`reports/`, `LIVE_AUDIT_REPORT.md` and `docs/audit_runs/INDEX.md` summarize
past runs through core `v0.2.4` and later. `MANIFESTO.md` is in Persian.

Git history retains old data, logs and author metadata. Review history, privacy
and data rights before publishing; ignored files are not automatically safe.
A tree-only archive omits history, breaks historical `git show` references and
does not establish redistribution rights.

## License and disclaimer

Original contributions use the MIT License in `LICENSE`; third-party material
may have separate rights. No warranty is provided. Users are responsible for
independent validation, security, compliance and decisions or losses.
