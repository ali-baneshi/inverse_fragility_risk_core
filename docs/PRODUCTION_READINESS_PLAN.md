# Production readiness execution

The current paper runner is **not production-ready**. These milestones are sequential; no later milestone is complete while an earlier milestone remains incomplete.

| Milestone | Status | Evidence / remaining work |
| --- | --- | --- |
| Core correctness and financial accounting | In progress | Short-trade returns, single-position mark releases, and an insolvency halt have targeted regressions, but the insolvency accounting is incorrect for offsetting legs. Paper-ledger accounting and replay safety remain unresolved. |
| Durable state and fault tolerance | Pending | Atomic paper ledger, restart reconciliation, lifecycle, and failure injection. |
| Strict live-market paper trading | Pending | Feed integrity, isolated margin, explicit funding uncertainty, bounded IOC simulation, and local strategy API. |
| Fault injection and soak verification | Pending | Accelerated long-horizon test and 72-hour public-data run, including restart and reconciliation. |
| Documentation and drift audit | Pending | Code-grounded operator documentation, assumption boundaries, and final drift checks. |

No milestone commit has been made. The legacy runner must not be treated as a strict, durable paper-trading system while this plan is incomplete.

Current regression evidence: `python3 -m unittest -v test_production_core` passed eight tests, `python3 run_all.py` passed 11 suites, and Foundry `forge test` passed 46 tests. The existing completed-trade tests emitted file-handle `ResourceWarning`s; these are not evidence of a clean long-running lifecycle.

## Ten-minute review: 2026-11-30

A 600.81-second BTC live-data paper run processed 301 ticks and three trades, finished flat with zero broker/core reconciliation difference, and passed its audit hash check. Reported net PnL was -$9.39971377, including $8.99883044 in modeled fees. This short run is not a soak test or evidence that fills, margin, or recovery are realistic.

Separate fault injections and code review exposed unresolved production blockers:

- A losing leg can trigger insolvency despite an offsetting profitable leg. In a reproduced $10,000 sleeve with -$15,000 and +$35,000 legs, the expected net equity was $30,000; the core reported $35,000 and permanently halted. Subsequent realized credits after clipping can also inflate equity.
- A crash after core entry commit but before broker commit can restart without the broker position or reservation and without an integrity halt; an empty snapshot can pass reconciliation. The legacy paper runner does not resume its session.
- Monotonically increasing books that are 600 seconds stale can still produce trades. A 2,601-second-old funding rate was booked and its cursor advanced without a halt.
- Some BTC paper quantities exceeded the live venue's observed five-decimal size precision. The canary path also bypasses the strict paper price floor.
- Unkeyed funding cashflows can be applied twice. Multi-leg releases with zero or negative net marks can reject an otherwise positive explicit leg release.
- After three partial close attempts, a session can end with exposure remaining and no session error; an error exit can skip close attempts altogether.
- An insolvency halt is not recorded as `fault_marked`; forensics can report zero faults and health can remain `ok` despite the halt.
- Disk and memory growth are unbounded, and margin and liquidation are not modeled. Extreme finite canary returns can overflow and prevent checkpointing.

These findings remain open. The targeted regressions do not cover all of these paths, and the accounting changes are a work-in-progress checkpoint rather than a completed milestone.
