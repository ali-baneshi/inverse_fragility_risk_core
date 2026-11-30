# Production readiness execution

The paper runner is **not production-ready**. No later milestone is complete while an earlier one remains incomplete.

| Milestone | Status | Remaining work |
| --- | --- | --- |
| Core correctness and accounting | In progress | General close-fill replay protection, independent execution truth, and wider financial verification remain open. |
| State and fault tolerance | Pending | Atomically persist the broker, recover and reconcile after crashes, and inject lifecycle faults. |
| Strict live-market paper trading | Pending | Complete feed integrity, realistic execution, funding uncertainty, margin and liquidation models. |
| Fault injection and soak | Pending | An accelerated long-horizon test and a 72-hour public-data run with restart and reconciliation. |
| Documentation and drift audit | Pending | Complete the repository-wide interface, formula, and operational audit. Existing contract tests cover selected defaults and outputs. |

Historical 30-minute observations through run 0011, including artifact hashes and limitations, are indexed in `docs/audit_runs/INDEX.md`. Later local runs are retained under their git-ignored `artifacts/` directories. They do not satisfy the post-remediation soak. The detailed earlier finding narratives remain in Git at `0c137f9:docs/PRODUCTION_READINESS_PLAN.md`.

## Current blockers

- A reproduced partial-close replay on a $10,000 sleeve applied the same $50 credit twice, leaving $10,100 and no fault. Closing fills lack stable execution identity; never retry an ambiguous close as if it were idempotent.
- A crash between the separate core and paper-broker commits can lose the simulated position and restart without an integrity halt. The paper runner refuses session resume; core checkpoint recovery alone is not broker recovery.
- Funding deduplication covers only the latest identical, sequenced cashflow per producer. Changing producer identity, pre-upgrade history, and general closing-fill replay remain outside this protection.
- Displayed depth is not guaranteed executable. Post-approval movement, queue position, hidden liquidity, margin, liquidation, price/minimum-order rules, and finalized funding are omitted. Size precision can change between polls.
- Tick, trade, equity, and audit retention are unbounded. Momentum retains its window and preceding anchor; the streaming tamper check needs temporary disk.
- Unkeyed hashes cannot authenticate the writer or detect coordinated replacement or matching-pair rollback. A failed write can be invisible or follow publication; a failed close response is ambiguous.
- The example adapter is not a venue integration; supplied marks, quantities, PnL and positions are unverified.

## Verified fixes and boundaries

- Signed equity and adapter-supplied leg marks address reproduced offsetting-leg insolvency and clipped losses; venue marks remain unverified. Suspect positive legacy balances are quarantined.
- A zero-notional position authorized a fabricated $1 million close. Snapshots and version 5+ checkpoints now reject nonpositive notionals and flat-sleeve marks. Closes require a recorded position and post-start snapshot.
- Non-finite dollar volatility, cent-rounding overflow, unrounded survival and global structural boundaries, and unrepresentable timelock deadlines fail closed. Existing exposure is not automatically reduced.
- The X-Ray bridge now retains computed volatility and survival thresholds rather than rounding them down. Return dispersion remains an assumption, not a separate position cap.
- Audit/checkpoint I/O failures now latch a non-acknowledgeable runtime halt. New audit events bind core checkpoint content; unbound legacy histories halt rather than migrate. The broker is excluded.
- Sidecar `localhost` binds to IPv4 loopback and numeric IPv6 uses an IPv6 socket. Non-ASCII bearer values receive `401`; configured tokens require nonempty ASCII without surrounding whitespace. Token strength and transport confidentiality are not guaranteed.
- Stale, future, backward, frozen, duplicated or unordered books and ambiguous metadata are rejected. Clocks must be trustworthy; fresh-looking timestamps and aggregate depth can still be misleading.
- A six-second approval delay let a five-second book produce an entry. Before booking a fill, the runner now rechecks book age and funding-hour crossing; normal fills also check the feed gap and entries check context and signal age. Stale entry reservations are cancelled and the session faults; normal stale exits fault without a fabricated close, while shutdown can fetch a fresh book and retry. I/O faults can prevent cancellation or fault persistence, and later price movement is not modeled.
- Missing or stale funding context and multi-hour gaps with exposure fault without advancing the cursor. Polled rates are not finalized settlement; the cursor is not durable.
- A 60-second feed gap or degraded deadline faults if I/O returns and persistence succeeds. Exposure can remain; no independent watchdog exists.
- Size rounds down to polled `szDecimals`; an observed change while exposed faults. Fees are modeled; other venue constraints remain open.
- SIGINT/SIGTERM request a close between ticks; three incomplete shutdown attempts fault. Signals, storage failures, blocking calls, crashes and SIGKILL do not guarantee closure or a summary.
- Retry-After cooldowns persist across polls; attempts and valid JSON responses are separately counted. Bounded sanitized metadata can omit intermediate failures; cooldowns are process-local and crashes can prevent summaries.
- Covered client and test locks close explicitly. A zero broker/core gap proves neither venue truth nor crash safety.
- The Solidity blueprint releases recorded entry dollar-volatility proportionally on reduction; it does not revalue existing exposure or verify external execution.

A historical ten-minute public-data paper observation processed 301 ticks and three trades with modeled net PnL `-$9.39971377`, including `$8.99883044` fees, and ended flat with no recorded ledger gap. That observation is not evidence of production readiness. All numerical outcomes are simulated, not real orders or profitability claims.
