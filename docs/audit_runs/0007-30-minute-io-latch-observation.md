# 0007 — Thirty-minute sidecar I/O observation

## Scope and provenance

The BTC public-data runner loaded commit `3a74324380b9894c3fe70d552ec679fd4f563ec0` and reported a session from 2026-11-30 09:09:38.172954 to 09:39:39.016075 UTC, lasting 1,800.843 seconds. The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-io-l2m1YlFf`; its wrapper recorded exit code `0`. No keys or real orders were used. Separate paper processes shared the public IP until 09:21:07 UTC and from 09:24:45 UTC; their state and output directories were independent.

This process exercised the I/O-latch implementation's successful-write path but did not inject an I/O failure. It did not load the later exit-count, zero-notional, or price-arithmetic fixes. Raw artifacts remain locally in the git-ignored output directory, not in the repository. This diagnostic is not the planned crash/restart/72-hour soak or a production acceptance test.

## Verified observations

- All 901 tick records parsed with contiguous sequence numbers: 900 normal ticks and one end-of-run close. No tick reported a book error, context error, or stale context; exchange timestamps did not repeat or move backward. Normal receive gaps ranged 0.791–3.800 seconds, and receive-minus-exchange time ranged 0.337–1.149 seconds, conditional on trustworthy clocks. The reported maximum accepted-book gap was 3.800 seconds.
- All 951 audit records parsed: one volatility seed, one registration, 917 snapshots, 16 evaluations, and 16 fills. The canonical SHA-256 chain was independently recomputed and `python3 forensics.py artifacts/readiness-io-l2m1YlFf/audit.jsonl` also verified it. The runner's modified-fill test detected tampering at line 158. The checkpoint matched final hash `89280b19f0d175a92f134076cb2544ee8155a5b186bc50715e17d12d3203874c`; no position, reservation, or fault remained. The unkeyed chain has no independent anchor.
- Eight simulated entries and eight exits completed: five `MAX_HOLD`, two `MOMENTUM_FLIP`, and one `END_OF_RUN`. One trade won. Summed gross PnL was `-0.09863000`, fees `23.97214830`, funding `0`, and net `-24.07077829` USD. Independently recomputing each trade's gross PnL and 5-bps fees from the recorded fills differed by at most `5.01e-9` USD per trade, allowing for serialized rounding. Audit fill PnL summed to `-24.070778295`; broker cash, confirmed equity, and core sleeve ended at `9975.92922170`, with zero reported ledger gap.
- All 16 recorded entry and exit quantities respected the polled BTC `szDecimals=5` step under decimal arithmetic. No partial fill occurred. All eight historical trades reported `partial_exit_fills: 1`, because that field counted every exit fill; a later change replaces it with separate total and partial counts. Size precision can change between polls and other venue order constraints are not enforced.
- On all 900 normal ticks, confirmed equity matched broker cash plus unrealized PnL within `1.01e-8` USD of serialized rounding. The session did not cross a UTC funding boundary. All 1,053 HTTP attempts returned valid JSON, with no reported retry or reconnect. Stress exceeded one on 30 ticks, reaching `1.3`.
- The 70-line console contained 57 progress lines and no traceback. All 60 JSON samples in the 424-line monitor matched their corresponding tick records; its 61 process samples ranged from 1,484 to 40,912 KiB RSS, including startup. All console and monitor lines were parsed or inspected; these sampled streams do not independently capture every tick.

## Limits

No injected I/O failure, signal, disconnect, stale/future book, partial fill, open-position funding settlement, liquidation, crash, or restart occurred. Displayed-depth fills used the same book as risk approval, with no post-approval latency or order-book withdrawal. The session cannot establish profitable trading, venue execution fidelity, bounded resource consumption, recoverability, or unattended readiness. The paper broker and core are not committed atomically, and the production milestones remain open in `docs/PRODUCTION_READINESS_PLAN.md`.

| Retained file | SHA-256 |
| --- | --- |
| `run-metadata.txt` | `e832673ff2768eb1b4af8c83f73dcf0cb0ca6dbf1ed0191980e5c69f7debe70c` |
| `exit-code.txt` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |
| `console.log` | `325bc322423e3a46a633a9570781855c437cee2128aebb5da16f8a56ded239ee` |
| `monitor.log` | `8302a779540b3349007b23750f0fbddb2988648dc398e4e16d411d5cd8207d99` |
| `ticks.jsonl` | `df1851f9affbcf028f2b5ddd873b280b87c0e48cdb55e0d7814832a0426afa30` |
| `audit.jsonl` | `db4dc6d9b02234b5586397a4a8102609e2f0d753f83c03b026016480ed56a29f` |
| `state.json` | `35a756ae6dfff01c72a4e1f382169ad5634fd6f5dda88bed909a0e1a69028200` |
| `live_run_summary.json` | `b8550eecb891631faa7f7ccf2b604ae59b2267174ba35e545901e472ad02ff04` |
