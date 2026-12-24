# Historical production readiness assessment

> **December 20, 2026 reading note:** The status table below has not been
> rescored. The current CLI checkpoints the simulated broker and offers
> [read-only reconciliation](05_API_CLI_AND_OPERATIONS_GUIDE.md). That
> addition does not make broker and core writes atomic or provide safe
> restart. Public observations and scenario studies are research evidence,
> not proof of external fills, margin safety or production readiness.
> See the [current evidence review](03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md).

This is a historical readiness assessment, not an active release plan. The
paper runner is **not production-ready**; the following work is deferred and is
outside the completed synthetic research scope. The table preserves its earlier
statuses and ordering, where no later milestone was complete while an earlier
one remained incomplete. See `research/PREREGISTRATION.md` and
`reports/FINDINGS.md` for the separate, narrow research closure.

## Current review gate

The operational review is recorded in [`SYSTEM_REVIEW.md`](SYSTEM_REVIEW.md).
The live V4-R1 collector was halted and its incomplete archive was preserved on
December 24, 2026. No new 72-hour collection is authorized until the review's
C6 acceptance gate passes and a separate authorization records the exact
source, protocol, host-continuity conditions, destination, interruption policy
and independent verification command. The deferred refactors listed below are
review work, not permission to expand the research system or resume collection.

| Milestone | Status | Remaining work |
| --- | --- | --- |
| Core correctness and accounting | In progress | Independent execution truth, durable venue identity mapping and wider financial verification. |
| State and fault tolerance | Pending | Atomic broker persistence, crash recovery and reconciliation, lifecycle fault injection. |
| Strict live-market paper trading | Pending | Feed integrity, realistic execution, funding uncertainty, margin and liquidation. |
| Fault injection and soak | In progress | Further long-horizon public-data and crash/restart testing with reconciliation. |
| Documentation and drift audit | In progress | Keep interfaces and claims synchronized as behavior changes; automated tests cover selected defaults and outputs. |

Runs through 0011: `docs/audit_runs/INDEX.md`; later local runs: ignored `artifacts/`. Earlier findings: `0c137f9:docs/PRODUCTION_READINESS_PLAN.md` and `db037a1:docs/PRODUCTION_READINESS_PLAN.md`. Refer to the audit index for the scope and evidence of any new soak; no paper test establishes live-money readiness.

## Recorded blockers

- Latest-only sequenced deduplication does not verify older events, producer changes, pre-upgrade history or external execution-ID mapping. An earlier unsequenced partial-close replay credited $50 twice to a $10,000 sleeve; the current core requires sequenced close identities.
- The paper broker and core are not atomically persisted; crash recovery and resume are absent. Cleaning can destroy evidence.
- Displayed depth need not be executable; post-approval movement, queue, hidden liquidity, margin, liquidation, price/minimum-order rules and finalized funding are omitted. Size precision can change between polls.
- Tick, trade, equity and audit data grow on disk; manage storage and retention. Shutdown diagnostics are incomplete; hashes cannot authenticate writers or prevent coordinated replacement/rollback. Writes or closes can be ambiguous; adapters do not verify venue truth. See `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

## Verified fixes and boundaries

- Forensic CLIs reject empty or numerically incomplete logs; hash-valid legacy malformed records remain appendable. Verification supports optimized Python as well as normal execution.
- Tests cover accounting, risk, checkpoints, authentication and feeds, not venue truth, automatic reduction or atomic broker persistence. A six-second approval delay allowed entry on a five-second book; pre-fill freshness and funding guards now fail closed, subject to cancellation and fault-persistence I/O.
- `artifacts/readiness-freshness-yuQxgt8e` rejected an 8.985-second-old book with unrecorded latency. Rejection ticks now retain available latencies and concurrent context errors; older timing/cause remain unknown.
- Strict exposed funding crossings halt unbooked. Lot rounding, close retries, broker/core checks and pre-fill `execution.jsonl` do not prove executable depth, final funding or recovery. See `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.
- Foundry now runs from `contracts/` with `src/` and `test/` separated from runtime artifacts.

## Observations

Earlier results, limitations and artifact identities are preserved at `git show 1ab581885f493a5c130d358257642ca0c3125d12:docs/PRODUCTION_READINESS_PLAN.md`; this requires that Git history. On 2026-12-01 UTC, an initial startup failed its TLS handshake. Three later sessions used a DNS override with TLS hostname verification; some overlapped. Local artifacts and independent review scripts are ignored.

| Source and local artifact | Duration / ticks / closed trades | Net USD |
| --- | --- | ---: |
| `5108ccc`, `artifacts/live-review-override-20261201-2eOaW1VB` | 1,801.076s / 899 / 11 | -25.994879935 |
| `d7dacab`, `artifacts/live-postfix-20261201-V89q2oim` | 1,800.742s / 901 / 11 | -33.65768776 |
| `c7244f2`, `artifacts/live-final-20261201-rQwV7Mot` | 1,800.827s / 901 / 7 | -21.67115614 |

All exited 0 and flat; local checks reconciled recorded fills, audit and marked ticks. The 04:00 UTC crossing was flat. None demonstrates venue execution, exposed funding, outages, partial exits or crash recovery. The final run's maximum hold was 124.007s versus the 120s target. These observations do not establish readiness or profitability.
