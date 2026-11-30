# 0008 — Thirty-minute exit-count observation

## Scope and provenance

The BTC public-data runner loaded commit `aaa9abe94428a89296cc15ecd89153e749c05f4d` and reported a session from 2026-11-30 09:24:47.198707 to 09:54:47.410986 UTC, lasting 1,800.212 seconds. The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-finalfix-MRZtyoVj`; its wrapper recorded exit code `0`. No keys or real orders were used. Separate paper processes shared the public IP until 09:39:39 UTC and from 09:43:26 UTC; their state and output directories were independent.

This process loaded the exit-count correction but not the later zero-notional, numerical-risk, or timelock fixes. Raw artifacts remain locally in the git-ignored output directory, not in the repository. This diagnostic is not the planned crash/restart/72-hour soak or a production acceptance test.

## Verified observations

- All 900 tick records parsed with contiguous sequence numbers; the session ended flat, so no end-of-run close was needed. No tick reported a book error, context error, or stale context; exchange timestamps did not repeat or move backward. Normal receive gaps ranged 0.756–3.168 seconds, and receive-minus-exchange time ranged 0.334–1.103 seconds, conditional on trustworthy clocks. The reported maximum accepted-book gap was 3.168 seconds.
- All 950 audit records parsed: one volatility seed, one registration, 916 snapshots, 16 evaluations, and 16 fills. The canonical SHA-256 chain was independently recomputed and `python3 forensics.py artifacts/readiness-finalfix-MRZtyoVj/audit.jsonl` also verified it. The runner's modified-fill test detected tampering at line 377. The checkpoint matched final hash `4b5a3bd11ab1d0543bf72036712d258f1262be0fbaf4ec22821756bb7908c948`; no position, reservation, or fault remained. The unkeyed chain has no independent anchor.
- Eight simulated entries and eight exits completed: five `MAX_HOLD` and three `MOMENTUM_FLIP`. None won. Gross PnL was `-6.81416000`, fees `23.96785132`, funding `0`, and net `-30.78201130` USD. Independently recomputing each trade's gross PnL and 5-bps fees from the recorded fills differed by at most `5.01e-9` USD per trade, allowing for serialized rounding. Audit fill PnL summed to `-30.78201130000036`; broker cash, confirmed equity, and core sleeve ended at `9969.21798870`, with zero reported ledger gap.
- All 16 recorded entry and exit quantities respected the polled BTC `szDecimals=5` step under decimal arithmetic. Each of the eight completed trades had one exit fill and correctly reported `exit_fill_count: 1` and `partial_exit_fill_count: 0`; the misleading historical field was absent. No partial exit occurred, so this run alone does not exercise multi-fill counts. Size precision can change between polls and other venue order constraints are not enforced.
- On all 900 ticks, confirmed equity matched broker cash plus unrealized PnL within `1.00e-8` USD of serialized rounding. The session did not cross a UTC funding boundary. All 1,052 HTTP attempts returned valid JSON, with no reported retry or reconnect. Stress exceeded one on six ticks, reaching `1.043`.
- The 70-line console contained 57 progress lines and no traceback. All 60 JSON samples in the 424-line monitor matched their corresponding tick records; its 61 process samples ranged from 492 to 40,816 KiB RSS, including startup. All console and monitor lines were parsed or inspected; these sampled streams do not independently capture every tick.

## Limits

No signal, disconnect, stale/future book, partial fill, open-position funding settlement, liquidation, crash, or restart occurred. Displayed-depth fills used the same book as risk approval, with no post-approval latency or order-book withdrawal. The session cannot establish profitable trading, venue execution fidelity, bounded resource consumption, recoverability, or unattended readiness. The paper broker and core are not committed atomically, and the production milestones remain open in `docs/PRODUCTION_READINESS_PLAN.md`.

| Retained file | SHA-256 |
| --- | --- |
| `run-metadata.txt` | `672bc59aaf4d2a79af62405c00592c1202d9740f709a5db03795af0b5468cbbc` |
| `exit-code.txt` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |
| `console.log` | `3eb498f010f796f4eb6850d909ddb42ec02b4a6842f74d7d7d793a5ad4f6685a` |
| `monitor.log` | `1182394dd6e72ccb8958edb4ec28bb70fb14dbb0a9cc18435795415bc21c8086` |
| `ticks.jsonl` | `798546388dfb0f9282d286c2e174cdff3865f03edf719f446e4c3405fe8e63b1` |
| `audit.jsonl` | `8bd9e8456316d06fd651c902ad5095956dd77af522179733a2861473c8256518` |
| `state.json` | `dd8bb39246a011eeea4a956fdf9b09912487ae9f4ebd690e2cf645d5adba7b31` |
| `live_run_summary.json` | `e74499ef87cc761d1a99079a6cfa8c924ab106f731759af07d4e43a74a00fc63` |
