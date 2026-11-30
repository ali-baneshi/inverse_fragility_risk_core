# 0006 — Thirty-minute signal-aware observation

## Scope and provenance

The BTC public-data runner loaded commit `d9dea4a0223ffd812992c7fc7e412bf257adcecb` and reported a session from 2026-11-30 08:51:06.792358 to 09:21:07.348460 UTC, lasting 1,800.556 seconds. The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-signal-2soKB0CN`; its wrapper recorded exit code `0`. No keys or real orders were used. Separate paper processes shared the public IP during the first 18 minutes and the last 12 minutes; their state and output directories were independent.

No signal was sent in this observation, so it does not test signal handling. Later sidecar I/O latching, exit-count, and reference-simulation lifecycle changes were not loaded. Raw artifacts remain locally in the git-ignored output directory, not in the repository. This diagnostic is not the planned crash/restart/72-hour soak or a production acceptance test.

## Verified observations

- All 901 tick records parsed with contiguous sequence numbers: 900 normal ticks and one end-of-run close. No normal tick reported a book error, context error, or stale context; exchange timestamps did not repeat or move backward. Normal receive gaps ranged 0.641–3.345 seconds, and receive-minus-exchange time ranged 0.372–1.850 seconds, conditional on trustworthy clocks. The reported maximum accepted-book gap was 3.345 seconds.
- All 957 audit records parsed: one volatility seed, one registration, 919 snapshots, 18 evaluations, and 18 fills. The canonical SHA-256 chain was independently recomputed and `python3 forensics.py artifacts/readiness-signal-2soKB0CN/audit.jsonl` also verified it. The runner's modified-fill test detected tampering at line 324. The checkpoint matched final hash `a97b4d37754fa43538c5e9b6541a23d3b5e8a11d0f739042ba84e00738134e6b`; no position, reservation, or fault remained. The unkeyed chain has no independent anchor.
- Nine simulated entries and nine exits completed: eight `MAX_HOLD` and one `END_OF_RUN`. One trade won. Gross PnL was `11.81146000`, fees `26.97763258`, funding `0`, and net `-15.16617257` USD. Independently recomputing each trade's gross PnL and 5-bps fees from the recorded fills differed by at most `5.01e-9` USD per trade, allowing for serialized rounding. Audit fill PnL summed to `-15.166172570000736`; broker cash, confirmed equity, and core sleeve ended at `9984.83382743`, with zero reported ledger gap.
- All 18 recorded entry and exit quantities respected the polled BTC `szDecimals=5` step under decimal arithmetic. No partial fill occurred. All nine historical trades reported `partial_exit_fills: 1`, because that field counted every exit fill; a later change replaces it with separate total and partial counts. Size precision can change between polls and other venue order constraints are not enforced.
- On all 900 normal ticks, confirmed equity matched broker cash plus unrealized PnL within `1.01e-8` USD of serialized rounding. The session crossed a UTC funding boundary while flat and did not test funding on an open position. All 1,053 HTTP attempts returned valid JSON, with no reported retry or reconnect. Stress exceeded one on 330 ticks, reaching `1.3`.
- The 70-line console contained 57 progress lines and no traceback. All 60 JSON samples in the 424-line monitor matched their corresponding tick records; its 61 process samples ranged from 5,208 to 40,940 KiB RSS, including startup. All console and monitor lines were parsed or inspected; these sampled streams do not independently capture every tick.

## Limits

No signal, disconnect, stale/future book, partial fill, open-position funding settlement, liquidation, crash, or restart occurred. Displayed-depth fills used the same book as risk approval, with no post-approval latency or order-book withdrawal. The session cannot establish profitable trading, venue execution fidelity, bounded resource consumption, recoverability, or unattended readiness. The paper broker and core are not committed atomically, and the production milestones remain open in `docs/PRODUCTION_READINESS_PLAN.md`.

| Retained file | SHA-256 |
| --- | --- |
| `run-metadata.txt` | `63192ab41459070a3b42a6076046b21fa062a1dcdbece7d5a6b771faabcb3716` |
| `exit-code.txt` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |
| `console.log` | `d71d5ef13c0092570b4ab387b302a6e26f01e76c38cb7831611098a639acc139` |
| `monitor.log` | `514136af2de1d791322003f9c466dddd212d45f424abdce3cedd79a84b73d8f1` |
| `ticks.jsonl` | `382d70ecf089493edf2b12b1ed93b3c46d76363c83d22ffbb3f7c063d0067c63` |
| `audit.jsonl` | `e6b23be68e9c1a3c47d28321517ed18d00a76566f524926fcbd6b143469728bb` |
| `state.json` | `557aa77c2c6be0c3e75bfcef88288621153e162a970306429eae99eaa41ca7ab` |
| `live_run_summary.json` | `1f5c4858ee24c4810030c59b403872b3b4e62bb54ff539dbe378d42caa8292ae` |
