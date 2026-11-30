# 0005 — Thirty-minute precision observation

## Scope and provenance

The BTC public-data runner loaded commit `d6d2cfa3714281dbf60de9c5f917a6a306436d9a` and reported a session from 2026-11-30 08:39:03.694277 to 09:09:04.832097 UTC, lasting 1,801.138 seconds. The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-final-jBmnifRH`; its wrapper captured exit code `0`. No keys or real orders were used. Another paper session used the same public IP from 08:51:05 UTC; the processes had separate state and output directories.

Later signal handling, sidecar I/O latching, and exit-count corrections were not loaded by this process. Raw artifacts remain locally in the git-ignored output directory, not in the repository. This is a diagnostic, not the planned restart/72-hour soak or a production acceptance test.

## Verified observations

- All 901 tick records parsed with contiguous sequence numbers: 900 normal ticks and one end-of-run close. No record reported a book error, context error, or stale context; exchange timestamps did not repeat or move backward. Normal receive gaps ranged 0.371–3.533 seconds and receive-minus-exchange time ranged 0.378–1.219 seconds, conditional on trustworthy clocks. The runner reported a maximum accepted-book gap of 3.533 seconds.
- All 945 audit records parsed: one volatility seed, one registration, 915 snapshots, 14 evaluations, and 14 fills. The canonical SHA-256 chain was independently recomputed and `python3 forensics.py artifacts/readiness-final-jBmnifRH/audit.jsonl` also verified it. The runner's modified-fill test detected tampering at line 226. The checkpoint matched the final audit hash `e538ceb454dc35ed39aab9eb77f16df420ed03c9870f955d578c5ab5bce5f954`; no position, reservation, or fault remained. The unkeyed chain has no independent anchor.
- Seven simulated entries and seven exits completed: six `MAX_HOLD` and one `END_OF_RUN`. One trade won. Gross PnL was `2.90983000`, fees `20.97598475`, funding `0`, and net `-18.06615475` USD. Independently recomputing each trade's gross PnL and 5-bps fees from the recorded fills differed by less than `5e-9` USD per trade, allowing for serialized rounding. Audit fill PnL summed to `-18.066154754999683`; broker cash, confirmed equity, and core sleeve ended at `9981.93384525`, with zero reported ledger gap.
- All 14 recorded entry and exit quantities respected the polled BTC `szDecimals=5` step when checked using decimal arithmetic. No partial fill occurred. Each historical trade nevertheless reported `partial_exit_fills: 1`, because that field counted all exit fills. Later summaries replace it with `exit_fill_count` and `partial_exit_fill_count`; historical artifacts retain the former meaning. Precision metadata can change between polls, and other venue constraints are not enforced.
- On all 900 normal ticks, confirmed equity matched broker cash plus unrealized PnL within `3e-8` USD of serialized rounding. The session crossed a UTC funding boundary while flat, so it did not test funding on an open position. All 1,053 HTTP attempts produced valid responses, with no reported retry or reconnect.
- The 70-line console contained 57 progress lines and no traceback. All 30 JSON samples in the 245-line monitor matched their corresponding tick records; its 31 process samples ranged from 6,040 to 40,712 KiB RSS, including startup. All console and monitor lines were parsed or inspected; these sampled streams do not independently capture every tick.

## Limits

No disconnect, stale/future book, partial fill, open-position funding settlement, liquidation, crash, or restart occurred. Displayed-depth fills used the same book as risk approval, with no post-approval latency or order-book withdrawal. The session cannot establish profitable trading, venue execution fidelity, bounded resource consumption, recoverability, or unattended readiness. The paper broker and core are not committed atomically, and the production milestones remain open in `docs/PRODUCTION_READINESS_PLAN.md`.

| Retained file | SHA-256 |
| --- | --- |
| `run-metadata.txt` | `d8901bef0d929051aa33a64f3936869a706268d0a1a9020e46ec622d988080eb` |
| `exit-code.txt` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |
| `console.log` | `b30e734e4295e4469d5a564e84dad393b9ba356009a721c2a4cde7c2fdcee41b` |
| `monitor.log` | `f38ccb13ecd79616fd33561b0bc202258d3972a23fdfb6689131532d7d189d6f` |
| `ticks.jsonl` | `833c2e6499ece7a3341b3d49e782948c488edbbe7172555b83e588474b42f0d2` |
| `audit.jsonl` | `44a28572868488ec9e0648f798b9888b60a450c84f6e789a10d8ce80652a3269` |
| `state.json` | `995ea2d46725f6ddae1ae52746cc7f378c935f5949781bbf8b67be9a1c9548ab` |
| `live_run_summary.json` | `31c4a6058a1efd1c4499ce7083a92eb0475bcb7fbedee6571718fef5d83a2f32` |
