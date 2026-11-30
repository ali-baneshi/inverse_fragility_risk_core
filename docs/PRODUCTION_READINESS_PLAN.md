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

- Before close-stream protection, a reproduced partial-close replay applied a $50 credit twice to a $10,000 sleeve, leaving $10,100 without fault. Cashflow and close deduplication now cover only the latest identical sequenced event per stable producer; external execution-ID mapping, producer changes, pre-upgrade history and older close replays remain unverified.
- A crash between core and paper-broker commits can make the position unrecoverable. The runner refuses resume; a standalone core checkpoint or fresh/clean session does not restore or reconcile the broker. Cleaning can delete evidence.
- Displayed depth is not guaranteed executable. Post-approval movement, queue position, hidden liquidity, margin, liquidation, price/minimum-order rules, and finalized funding are omitted. Size precision can change between polls.
- Tick, trade, equity and audit retention are unbounded. Momentum retains its active window and anchor; tamper checks need disk.
- Shutdown close/error ticks omit book and context diagnostics, limiting latency and funding reconstruction.
- Unkeyed hashes cannot authenticate writers or detect coordinated replacement or matching-pair rollback. Failed writes can be invisible or follow publication; failed close responses are ambiguous.
- The adapter does not verify venue marks, quantities, PnL or positions.

## Verified fixes and boundaries

- Targeted accounting, risk, checkpoint, authentication and feed regressions: `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`. They do not verify market truth, automatically reduce exposure or make broker persistence atomic.
- A six-second approval delay allowed an entry on a five-second book. Before fills, the runner now rechecks book age and funding-hour crossing; normal fills check feed gaps and entries check context and signal age. Stale entry reservations are cancelled and the session faults; stale normal exits fault without fabricated closes, while shutdown can fetch a fresh book and retry. I/O faults can prevent cancellation or fault persistence; later price movement is not modeled.
- `artifacts/readiness-freshness-yuQxgt8e` rejected an 8.985-second-old book without request latency. Rejection ticks now retain available book/context latency and concurrent context errors; older timing/cause remain unknown.
- By default, an exposed UTC-hour crossing faults as `FUNDING_SETTLEMENT_UNRESOLVED`, without booking cashflow or advancing the non-durable cursor. Estimated funding requires programmatic non-strict opt-in. Feed faults, shutdown and cancellation depend on I/O; exposure can remain open. Size rounds down to polled `szDecimals`, not all venue rules.
- Closing retries avoid ambiguous committed side effects; completed transitions check cash and marked-equity agreement. Broker durability and general close-fill replay protection remain absent.
- `execution.jsonl` records bounded depth before fills, not proof of executable liquidity or post-approval prices.
- Foundry excludes ignored `artifacts/` test copies from execution; root source discovery can still compile archived Solidity files.

## Earlier observations

These results do not establish readiness or profitability. Artifacts and analysis are local and git-ignored; prior narratives: `git show ee186de:docs/PRODUCTION_READINESS_PLAN.md`.

| Run | Outcome |
| --- | --- |
| Ten-minute run | 301 ticks, three trades, net `-$9.39971377`, fees `$8.99883044`; flat, no recorded cash gap. |
| `artifacts/readiness-evidence-DsiMdtE3` | 901 ticks, 12 trades, net `-$27.95330038`, flat. Funding used pre-boundary inputs, not verified settlement. |
| `artifacts/readiness-review-W2ZPmy3t`, `2bd50f4` | 1,802.05 seconds, exit 0; 824 ticks, 11 trades, net `-$23.20073167`, flat. Two timeouts, two stale books, 147.182-second hold vs 120-second target. Reconstructed 22 fills and 890-event chain; no funding boundary, crash or restart. |
| `artifacts/readiness-final-OODOJGBy`, `4d11ea2` | Exit 1 after ~60 seconds during startup TLS handshake; no ticks or summary. Cause unestablished; not a 30-minute run. |
| `artifacts/readiness-final-0TBLoAp7`, `d56f3ed` | 1,800.18 seconds, exit 0; 900 ticks, 13 trades, net `-$51.53108960`, flat cash `$9,948.46891040`. All 26 fills and 981-event chain reconciled. No funding boundary, crash, restart, partial exit, rate limit or outage was exercised. |

`artifacts/readiness-postfix-cH9E472r`, source `535a588`, ran 1,800.165 seconds on 2026-11-30 at 16:12–16:42 UTC, exit 0: 900 ticks, 11 trades, gross `+$0.94595`, fees `$32.954453695`, net `-$32.008503695`, flat cash `$9,967.9914963`. Independent depth replay matched 22 fills and the 969-event chain and checkpoint. Its 1,052 requests had no retries; funding, partial exits, outages and restart were untested. It predates the repeated-depth fix; distinct fill timestamps did not exercise that bug. Full analysis and verifier are local, ignored artifacts.

`artifacts/readiness-depth-yJYWLzpD`, source `4afa9b6`, ran 1,800.186 seconds on 2026-11-30 at 17:00–17:30 UTC, exit 0: 900 ticks, 10 trades, gross `+$12.52716`, fees `$29.96846157`, net `-$17.44130157`, flat cash `$9,982.55869843`. Independent replay matched 20 fills and the 963-event chain and checkpoint; 1,052 requests succeeded with no retries. Maximum hold was 124.377 seconds. Funding, partials, repeated-depth deferral, outages and restart were untested. This source predates the audit-spoofing and config-activation fixes. Local ignored artifacts include analysis and verifier.
