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

- Before close-stream protection, a reproduced partial-close replay on a $10,000 sleeve applied the same $50 credit twice, leaving $10,100 and no fault. The latest identical close can now be deduplicated under a stable producer, sequence and execution ID; external identity mapping and older events remain unverified.
- A crash between separate core and paper-broker commits can leave the simulated position unrecoverable. The runner refuses session resume; loading a standalone core checkpoint or starting a fresh/clean session does not restore or reconcile the broker, and cleaning can delete prior evidence.
- Cashflow and close deduplication cover only the latest identical sequenced event per producer. Changing producer identity, pre-upgrade history, and general closing-fill replay remain outside this protection.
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

The 2026-11-30 run `artifacts/readiness-review-W2ZPmy3t`, frozen at commit `2bd50f4`, completed 1,802.05 seconds with exit 0: 824 ticks, 11 simulated trades, gross `$9.76656`, fees `$32.96729166`, net `-$23.20073167`, two transport timeouts and two rejected stale books; it ended flat with internally reconciled cash. Independent reconstruction matched all 22 fills to captured depth and checked the 890-event hash chain. A short exit was simulated 20.958 seconds after its decision, with original decision-mid reference and +5.47433 bps price-change gap; its 147.182-second hold exceeded the 120-second target. A rejected 6.541-second-old book followed a tick with open exposure. At this checkpoint successful-retry latency excluded earlier attempts; newer code measures the full request interval. Forensics reported zero `stale_rejects` because that metric counts core lease-rejection events, not feed-rejected books. The run crossed no funding boundary, did not test a crash or restart, and predates subsequent code changes. Raw evidence and independent `analysis.json` are local and git-ignored.

The subsequent 2026-11-30 attempt `artifacts/readiness-final-OODOJGBy`, frozen at `4d11ea2`, exited 1 after approximately 60 seconds during the initial `exchangeStatus` request: its console records a TLS handshake timeout. It produced no session ticks or summary and is not a 30-minute observation. The traceback does not establish the cause of the network failure; its metadata and console are local and git-ignored.

The 2026-11-30 run `artifacts/readiness-final-0TBLoAp7`, frozen at `d56f3ed`, completed 1,800.18 seconds, 15:05:12–15:35:13 UTC, exit 0: 900 ticks, 13 simulated trades, three wins, gross `-$12.66138`, fees `$38.86970961`, net `-$51.53108960`, final flat cash `$9,948.46891040`. All 26 attempts matched tick actions, audit fills and independently reconstructed captured depth; the 981-event chain and checkpoint matched. The largest observed tick gap was 3.618 seconds; 1,052 public HTTP requests succeeded without recorded retries. Rounded tick fields differ from a recomputed equity identity by up to about `1e-8`; they cannot establish finer agreement. This run did not cross a funding hour or exercise crashes, restarts, partial exits, rate limits or outages, and predates subsequent accounting and capital-flow changes. Raw logs and independent `analysis.md` and `reconcile.py` are local and git-ignored.

Run `artifacts/readiness-postfix-cH9E472r`, source `535a588`, completed 1,800.165 seconds on 2026-11-30 at 16:12–16:42 UTC, exit 0: 900 ticks, 11 trades, gross `+$0.94595`, fees `$32.954453695`, net `-$32.008503695`, flat cash `$9,967.9914963`. Independent depth replay matched all 22 fills and the 969-event chain and checkpoint. Its 1,052 requests recorded no retries; it did not test funding, partial exits, outages or restart. It predates the repeated-depth fix; distinct observed fill timestamps did not exercise that bug. Local ignored artifacts include the full analysis and verifier.
