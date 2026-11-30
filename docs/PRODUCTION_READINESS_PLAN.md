# Production readiness execution

The current paper runner is **not production-ready**. These milestones are sequential; no later milestone is complete while an earlier milestone remains incomplete.

| Milestone | Status | Evidence / remaining work |
| --- | --- | --- |
| Core correctness and financial accounting | In progress | Signed cash, marked-equity insolvency, identified leg releases, finite aggregate equity, Canary survival sizing, and latest sequenced cashflow retries have targeted regressions. Legacy positive balances are quarantined. Closing fills require a recorded position and a post-start snapshot; close-fill replay and wider financial verification remain open. |
| Durable state and fault tolerance | Pending | Atomic paper ledger, restart reconciliation, lifecycle, and failure injection. |
| Strict live-market paper trading | Pending | Feed integrity, isolated margin, explicit funding uncertainty, bounded IOC simulation, and local strategy API. |
| Fault injection and soak verification | Pending | Accelerated long-horizon test and 72-hour public-data run, including restart and reconciliation. |
| Documentation and drift audit | Pending | Current warnings, configuration defaults, selected formulas, authentication, and Persian/English claims were checked against code. A config-default contract test was added. The complete repository-wide interface, formula, and operational drift audit remains open. |

Focused core-accounting, checkpoint, and health changes are tracked separately; no production milestone is complete. The legacy runner must not be treated as a strict, durable paper-trading system while this plan is incomplete.

The illustrative exchange adapter rejects missing or non-finite position marks and unconfirmed, partial, mismatched, or incomplete fill responses; ambiguous outcomes retain reservations and require reconciliation. It remains an in-memory example, not a venue integration. Opening reservations and absent positions can no longer authorize closing fills; adapter-supplied quantities and venue truth remain unverified. Cashflow identity depends on a correctly sequenced adapter; general close-fill replay and paper-session durability remain open.

Current regression evidence: `python3 -Wd -m unittest discover -v` passed 157 tests without reported resource warnings, and `python3 run_all.py` passed all 11 suites after the sequenced-cashflow change. An earlier `~/.foundry/bin/forge test` passed 46 tests; the default `forge` on this machine is a different program. These checks do not establish a clean long-running lifecycle or durable paper-broker recovery.

The 1,800.17-second public BTC baseline and its limitations are recorded in `docs/audit_runs/0002-30-minute-live-baseline.md`. It ran code loaded before the post-fill telemetry and documentation changes and does not satisfy the planned post-remediation soak.

A second 1,801.102-second public BTC observation is recorded in `docs/audit_runs/0003-30-minute-post-fix-observation.md`. It verified post-fill telemetry on that historical process, but found noncompliant size precision and misleading summary assumptions. It predates several subsequent fixes and is not the planned post-remediation soak.

A third 1,800.675-second observation at `631d90b` exited zero and included one modeled funding cashflow. It again exposed noncompliant quantity precision; details, independent reconciliation, artifact hashes, and later changes not exercised by the process are in `docs/audit_runs/0004-30-minute-feed-and-funding-observation.md`.

A 20.003-second BTC public-data smoke at `4c8acec` exited zero, processed 10 ticks with no trades or recorded feed errors, and verified its audit chain and tamper check. It does not test the later milestone requirements.

## Ten-minute review: 2026-11-30

A 600.81-second BTC live-data paper run processed 301 ticks and three trades, finished flat with zero broker/core reconciliation difference, and passed its audit hash check. Reported net PnL was -$9.39971377, including $8.99883044 in modeled fees. This short run is not a soak test or evidence that fills, margin, or recovery are realistic.

Separate fault injections and code review exposed unresolved production blockers:

- A losing leg triggered insolvency despite an offsetting profitable leg. In a reproduced $10,000 sleeve with -$15,000 and +$35,000 legs, the expected net equity was $30,000; the core reported $35,000 and permanently halted. Subsequent realized credits after clipping also inflated equity. Signed accounting and consistency checks for adapter-supplied per-leg marks now cover this reproduction; venue truth is still not independently verified.
- A crash after core entry commit but before broker commit can restart without the broker position or reservation and without an integrity halt; an empty snapshot can pass reconciliation. The legacy paper runner does not resume its session.
- Monotonically increasing books that were 600 seconds stale could produce trades. The runner now rejects old, future, backward, and frozen timestamps before normal and end-of-run fills; this relies on trustworthy clocks. A 2,601-second-old funding rate was also booked and its cursor advanced; missing or stale context and multi-hour gaps now fault without advancing that cursor, but finalized settlement and durable funding recovery remain unresolved.
- A session ending flat after nothing but rejected books or fetch errors previously reported success. Rejected feeds now degrade the session; a 60-second accepted-book gap or a still-degraded deadline faults and fails, subject to blocking requests returning and fault persistence succeeding. This is not an independent watchdog or a durable broker recovery mechanism.
- Some BTC paper quantities exceeded the live venue's observed five-decimal size precision. The earlier Canary price-floor bypass now has a targeted core regression.
- Previously unkeyed funding cashflows could be applied twice. Reservation-free non-close cashflows now require per-producer sequences and deduplicate only the latest identical retry, including after a core restart. Pre-upgrade history, changed producer identities, closing fills, and the non-atomic paper broker are not protected. The earlier multi-leg release defect has identified-leg regressions, but restart and external execution fidelity remain open.
- After three partial close attempts, a session could end with exposure remaining and no session error. Remaining exposure now marks a fault and makes the session fail. An earlier error can still skip close attempts altogether, and the paper broker is not durably recoverable.
- An insolvency halt previously left forensics at zero faults and health at `ok`. New audit-event fault-transition fields and global gate-readiness health distinguish this state; old audit logs and failures to write an audit event remain inherently incomplete evidence.
- Disk and memory growth are not globally bounded, and margin and liquidation are not modeled. Momentum history now discards observations older than the latest pre-window anchor, and the tamper-copy check streams rather than loading the entire audit file; tick, trade, equity and audit retention still grows with a run, and the temporary tamper copy uses disk. The reproduced extreme positive canary return overflow is now guarded by finite saturation.
- The HTTP client clamped long `Retry-After` values to its short backoff maximum and could retry again on the next poll; its request counter also omitted failed attempts. The client now retains server cooldowns across polls and separately reports attempts and valid JSON responses. Cooldowns are process-local and lost on restart.
- The runner did not explicitly close its public HTTP client on successful completion or startup/runtime errors. It now closes the connection in a `finally` block; this does not bound the tick, trade, or log growth.
- Volatility seeding accepted stale, duplicated, gapped, or wrong-instrument daily candles. The paper client now rejects those shapes and requires consecutive closed UTC days through the previous day; it still cannot independently verify venue prices. Rejected books previously contaminated later spread-stress estimates; the public client now records spreads after the session accepts a book.
- Cent rounding could exceed a structural cap just below one cent, while scaling very large finite approvals could overflow and raise. The risk gate now rounds down without an upward epsilon and rejects unrepresentable scaling before reserving exposure.
- The generated run summary incorrectly described the dynamic spread stress input as neutral and omitted funding from its broker-ledger description. Subsequent summaries report the actual model; historical summaries are unchanged.
- A later live baseline showed tick equity and unrealized PnL from before a fill alongside post-fill cash and exposure. Entry and partial-exit regressions reproduce the inconsistency; the runner now refreshes the account snapshot after an executed fill before recording the tick. This does not make the broker and core commits atomic.

The clipped-equity and per-leg release reproductions are addressed by signed accounting and adapter-supplied identified marks, respectively. These checks do not independently verify venue marks or filled quantities. Additional regressions identified and addressed incomplete single-position release, finite-input aggregate overflow, unsafe capital-flow scaling, and positive legacy balances that may conceal previously clipped losses. The legacy runner findings remain open, and these changes are a work-in-progress checkpoint rather than a completed production milestone.
