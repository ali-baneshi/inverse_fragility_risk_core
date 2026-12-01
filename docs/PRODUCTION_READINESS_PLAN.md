# Production readiness execution

The paper runner is **not production-ready**. No later milestone is complete while an earlier one remains incomplete.

| Milestone | Status | Remaining work |
| --- | --- | --- |
| Core correctness and accounting | In progress | Close-fill replay protection, independent execution truth, wider financial verification. |
| State and fault tolerance | Pending | Atomic broker persistence, crash recovery and reconciliation, lifecycle fault injection. |
| Strict live-market paper trading | Pending | Feed integrity, realistic execution, funding uncertainty, margin and liquidation. |
| Fault injection and soak | Pending | Accelerated long-horizon test; 72-hour public-data run with restart and reconciliation. |
| Documentation and drift audit | Pending | Repository-wide interface, formula and operational audit; existing tests cover selected defaults and outputs. |

Runs through 0011 are indexed in `docs/audit_runs/INDEX.md`; later runs are local under git-ignored `artifacts/`. None satisfies the post-remediation soak. Earlier findings: `0c137f9:docs/PRODUCTION_READINESS_PLAN.md` and `db037a1:docs/PRODUCTION_READINESS_PLAN.md`.

## Current blockers

- A reproduced partial-close replay previously credited $50 twice to a $10,000 sleeve. Current latest-only sequenced deduplication does not verify older events, producer changes, pre-upgrade history or external execution-ID mapping.
- The paper broker and core are not atomically persisted; crash recovery and resume are absent. Cleaning can destroy evidence.
- Displayed depth need not be executable; post-approval movement, queue, hidden liquidity, margin, liquidation, price/minimum-order rules and finalized funding are omitted. Size precision can change between polls.
- Tick, trade, equity and audit retention are unbounded. Shutdown diagnostics are incomplete; hashes do not authenticate writers or prevent coordinated replacement/rollback, and writes or closes can be ambiguous. Adapters do not verify venue truth. Details: `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.
- The 1,200,000-byte tracked-size gate leaves little headroom for the planned durable store and maintained verifier; further safe consolidation is required before those milestones can fit.

## Verified fixes and boundaries

- Forensic CLIs reject empty or numerically incomplete logs; hash-valid legacy malformed records remain appendable. Assertion-based runners reject optimized Python.
- Targeted checks cover accounting, risk, checkpoint, authentication and feed behavior, not venue truth, automatic reduction or atomic broker persistence. A six-second approval delay previously allowed entry on a five-second book; pre-fill freshness and funding guards now fail closed, with cancellation and fault persistence dependent on I/O.
- `artifacts/readiness-freshness-yuQxgt8e` rejected an 8.985-second-old book without request latency. Rejection ticks now retain available book/context latency and concurrent context errors; older timing/cause remain unknown.
- Strict exposed funding crossings halt without estimated settlement. Polled lot rounding, closing retries, broker/core agreement checks and pre-fill `execution.jsonl` improve diagnostics but do not prove executable depth, finalized funding or crash recovery. Exact behavior and exceptions: `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.
- Foundry excludes ignored `artifacts/` test copies from execution; root discovery can still compile archived Solidity files.

## Earlier observations

These results do not establish readiness or profitability. Artifacts are local and ignored; prior narratives: `git show ee186de:docs/PRODUCTION_READINESS_PLAN.md`.

| Run | Outcome |
| --- | --- |
| Ten-minute run | 301 ticks, three trades, net `-$9.39971377`, fees `$8.99883044`; flat, no recorded cash gap. |
| `artifacts/readiness-evidence-DsiMdtE3` | 901 ticks, 12 trades, net `-$27.95330038`, flat. Funding used pre-boundary inputs, not verified settlement. |
| `artifacts/readiness-review-W2ZPmy3t`, `2bd50f4` | 1,802.05 seconds, exit 0; 824 ticks, 11 trades, net `-$23.20073167`, flat. Two timeouts, two stale books, 147.182-second hold vs 120-second target. Reconstructed 22 fills and 890-event chain; no funding boundary, crash or restart. |
| `artifacts/readiness-final-OODOJGBy`, `4d11ea2` | Exit 1 after ~60 seconds in startup TLS handshake; no ticks or summary. Cause unestablished. |
| `artifacts/readiness-final-0TBLoAp7`, `d56f3ed` | 1,800.18 seconds, exit 0; 900 ticks, 13 trades, net `-$51.53108960`, flat cash `$9,948.46891040`. All 26 fills and 981-event chain reconciled. No funding boundary, crash, restart, partial exit, rate limit or outage was exercised. |
| `artifacts/live-review-20261201-3sF9YaVr`, `724f84a` | 2026-12-01 02:47–02:48 UTC, exit 1: TLS handshake timeout before startup status; no ticks, audit or summary. Not a 30-minute run. |

On 2026-11-30 UTC, both following sessions exited 0 with 900 ticks, 1,052 successful requests and no retries. Independent depth replays matched all fills, chain and checkpoint. Neither exercised funding, partial exits, outages or restart; their local analyses and verifiers are ignored artifacts.

- `artifacts/readiness-postfix-cH9E472r`, `535a588`, 16:12–16:42, 1,800.165 seconds: 11 trades, gross `+$0.94595`, fees `$32.954453695`, net `-$32.008503695`, flat cash `$9,967.9914963`; 22 fills, 969 audit events. It predates the repeated-depth fix; distinct fill timestamps did not exercise that bug.
- `artifacts/readiness-depth-yJYWLzpD`, `4afa9b6`, 17:00–17:30, 1,800.186 seconds: 10 trades, gross `+$12.52716`, fees `$29.96846157`, net `-$17.44130157`, flat cash `$9,982.55869843`; 20 fills, 963 audit events, 124.377-second maximum hold. It did not exercise repeated-depth deferral and predates audit-spoofing and config-activation fixes.
