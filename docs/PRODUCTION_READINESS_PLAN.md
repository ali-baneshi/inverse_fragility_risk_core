# Production readiness execution

The paper runner is **not production-ready**. No later milestone is complete while an earlier one remains incomplete.

| Milestone | Status | Remaining work |
| --- | --- | --- |
| Core correctness and accounting | In progress | Close-fill replay protection, independent execution truth, wider financial verification. |
| State and fault tolerance | Pending | Atomic broker persistence, crash recovery and reconciliation, lifecycle fault injection. |
| Strict live-market paper trading | Pending | Feed integrity, realistic execution, funding uncertainty, margin and liquidation. |
| Fault injection and soak | Pending | Accelerated long-horizon test; 72-hour public-data run with restart and reconciliation. |
| Documentation and drift audit | Pending | Repository-wide interface, formula and operational audit; existing tests cover selected defaults and outputs. |

Runs through 0011: `docs/audit_runs/INDEX.md`; later local runs: ignored `artifacts/`. None satisfies the post-remediation soak. Earlier findings: `0c137f9:docs/PRODUCTION_READINESS_PLAN.md` and `db037a1:docs/PRODUCTION_READINESS_PLAN.md`.

## Current blockers

- A partial-close replay credited $50 twice to a $10,000 sleeve. Latest-only sequenced deduplication does not verify older events, producer changes, pre-upgrade history or external execution-ID mapping.
- The paper broker and core are not atomically persisted; crash recovery and resume are absent. Cleaning can destroy evidence.
- Displayed depth need not be executable; post-approval movement, queue, hidden liquidity, margin, liquidation, price/minimum-order rules and finalized funding are omitted. Size precision can change between polls.
- Tick, trade, equity and audit retention are unbounded. Shutdown diagnostics are incomplete; hashes cannot authenticate writers or prevent coordinated replacement/rollback. Writes or closes can be ambiguous; adapters do not verify venue truth. See `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.
- The 1,200,000-byte size gate leaves insufficient room for the durable store and verifier without safe consolidation.

## Verified fixes and boundaries

- Forensic CLIs reject empty or numerically incomplete logs; hash-valid legacy malformed records remain appendable. Assertion-based runners reject optimized Python.
- Tests cover accounting, risk, checkpoints, authentication and feeds, not venue truth, automatic reduction or atomic broker persistence. A six-second approval delay allowed entry on a five-second book; pre-fill freshness and funding guards now fail closed, subject to cancellation and fault-persistence I/O.
- `artifacts/readiness-freshness-yuQxgt8e` rejected an 8.985-second-old book with unrecorded latency. Rejection ticks now retain available latencies and concurrent context errors; older timing/cause remain unknown.
- Strict exposed funding crossings halt unbooked. Lot rounding, close retries, broker/core checks and pre-fill `execution.jsonl` do not prove executable depth, final funding or recovery. See `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.
- Foundry excludes ignored `artifacts/` test copies from execution; root discovery can still compile archived Solidity files.

## Observations

Earlier results, limitations and artifact identities are preserved at `git show 1ab581885f493a5c130d358257642ca0c3125d12:docs/PRODUCTION_READINESS_PLAN.md`; this requires that Git history. On 2026-12-01 UTC, an initial startup failed its TLS handshake. Three later sessions used a DNS override with TLS hostname verification; some overlapped. Local artifacts and independent review scripts are ignored.

| Source and local artifact | Duration / ticks / closed trades | Net USD |
| --- | --- | ---: |
| `5108ccc`, `artifacts/live-review-override-20261201-2eOaW1VB` | 1,801.076s / 899 / 11 | -25.994879935 |
| `d7dacab`, `artifacts/live-postfix-20261201-V89q2oim` | 1,800.742s / 901 / 11 | -33.65768776 |
| `c7244f2`, `artifacts/live-final-20261201-rQwV7Mot` | 1,800.827s / 901 / 7 | -21.67115614 |

All exited 0 and flat; local checks reconciled recorded fills, audit and marked ticks. The 04:00 UTC crossing was flat. None demonstrates venue execution, exposed funding, outages, partial exits or crash recovery. The final run's maximum hold was 124.007s versus the 120s target. These observations do not establish readiness or profitability.
