# Production readiness execution

The paper runner is **not production-ready**. No later milestone is complete while an earlier one remains incomplete.

| Milestone | Status | Remaining work |
| --- | --- | --- |
| Core correctness and accounting | In progress | General close-fill replay protection, independent execution truth, and wider financial verification remain open. |
| State and fault tolerance | Pending | Atomically persist the broker, recover and reconcile after crashes, and inject lifecycle faults. |
| Strict live-market paper trading | Pending | Complete feed integrity, realistic execution, funding uncertainty, margin and liquidation models. |
| Fault injection and soak | Pending | An accelerated long-horizon test and a 72-hour public-data run with restart and reconciliation. |
| Documentation and drift audit | Pending | Complete the repository-wide interface, formula, and operational audit. Existing contract tests cover selected defaults and outputs. |

Historical 30-minute observations through run 0011 are indexed in `docs/audit_runs/INDEX.md`; later runs remain locally under git-ignored `artifacts/`. None satisfies the post-remediation soak. Detailed earlier findings remain in Git at `0c137f9:docs/PRODUCTION_READINESS_PLAN.md` and `db037a1:docs/PRODUCTION_READINESS_PLAN.md`.

## Current blockers

- A reproduced partial-close replay on a $10,000 sleeve applied the same $50 credit twice, leaving $10,100 and no fault. Closing fills lack stable execution identity; never retry an ambiguous close as if it were idempotent.
- A crash between the separate core and paper-broker commits can lose the simulated position and restart without an integrity halt. The paper runner refuses session resume; core checkpoint recovery alone is not broker recovery.
- Funding deduplication covers only the latest identical, sequenced cashflow per producer. Changing producer identity, pre-upgrade history, and general closing-fill replay remain outside this protection.
- Displayed depth is not guaranteed executable. Post-approval movement, queue position, hidden liquidity, margin, liquidation, price/minimum-order rules, and finalized funding are omitted. Size precision can change between polls.
- Tick, trade, equity, and audit retention are unbounded. Momentum retains its active window and anchor; tamper checks need disk.
- Shutdown close/error ticks omit book and context diagnostics, leaving latency distributions and some funding reconstructions incomplete.
- Unkeyed hashes cannot authenticate the writer or detect coordinated replacement or matching-pair rollback. A failed write can be invisible or follow publication; a failed close response is ambiguous.
- The example adapter does not verify venue marks, quantities, PnL or positions.

## Verified fixes and boundaries

- Targeted accounting, risk, checkpoint, authentication and feed regressions are described in `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`. They do not verify market truth, automatically reduce exposure, or make broker persistence atomic.
- A six-second approval delay let a five-second book produce an entry. Before booking a fill, the runner now rechecks book age and funding-hour crossing; normal fills also check the feed gap and entries check context and signal age. Stale entry reservations are cancelled and the session faults; normal stale exits fault without a fabricated close, while shutdown can fetch a fresh book and retry. I/O faults can prevent cancellation or fault persistence, and later price movement is not modeled.
- Run `artifacts/readiness-freshness-yuQxgt8e` rejected an 8.985-second-old book but omitted its request latency. Rejection ticks now retain available book/context latency and concurrent context errors; this cannot recover the older missing timing or prove the rejection's cause.
- By default, an exposed UTC-hour crossing faults as `FUNDING_SETTLEMENT_UNRESOLVED` without booking a cashflow or advancing the non-durable cursor. Estimated funding is only a programmatic, non-strict opt-in. Feed faults, shutdown and cancellation depend on I/O succeeding; exposure can remain open. Size rounds down to polled `szDecimals`, not all venue rules.
- Closing retries avoid ambiguous committed side effects, and the runner checks cash and marked-equity agreement at completed transitions. These checks do not make the broker durable or provide general close-fill replay protection.
- Execution attempts record bounded displayed depth in `execution.jsonl` before filling. Recorded depth still does not establish executable liquidity or post-approval prices.

A historical ten-minute paper observation processed 301 ticks and three trades, net `-$9.39971377` including `$8.99883044` fees, and ended flat with no recorded ledger gap. Simulated results do not prove readiness or profitability.

The 2026-11-30 30-minute run `artifacts/readiness-evidence-DsiMdtE3/analysis.md` records 901 ticks, 12 trades, net `-$27.95330038`, and one modeled funding event; it ended flat with internally reconciled cash. Its pre-boundary inputs and untested failure modes do not validate venue settlement or production readiness. Evidence is local and git-ignored.
