# 0010 — Thirty-minute survival-boundary observation

## Scope and provenance

The BTC public-data runner loaded commit `8443bd7f2456f26129f634e573501addc00080ec` and reported 2026-11-30 09:55:12.261436–10:25:13.629119 UTC, or 1,801.368 seconds. It ran `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-current-M3OBMXoy`; the wrapper recorded exit `0`. Other paper processes overlapped on the same public IP with independent state and output directories. No keys or real orders were used.

This process loaded the unrounded survival check but predates stricter book parsing, checkpoint-content binding, and offline calibration changes. Its artifacts remain locally in the git-ignored directory. It is not a crash/restart/72-hour soak or a production acceptance test.

## Verified observations

- All 901 tick records parsed with contiguous sequence numbers: 900 ordinary ticks and one end-of-run close. No book, context, or stale-context errors were recorded. Ordinary receive gaps were 0.466–4.172 seconds and receive-minus-exchange time was 0.327–1.222 seconds. Exchange timestamps neither repeated nor moved backward; age measurements depend on trustworthy clocks.
- All 957 audit records parsed: one volatility seed, one registration, 919 snapshots, 18 evaluations, and 18 fills. Independent canonical SHA-256 recomputation and `python3 forensics.py artifacts/readiness-current-M3OBMXoy/audit.jsonl` verified the chain, whose head matched the checkpoint. A modified fill was detected at line 306. No position, reservation, or fault remained. This historical chain did not bind checkpoint content and has no external anchor.
- Nine simulated round trips completed, with two profitable: eight `MAX_HOLD` and one `END_OF_RUN`. Gross PnL was `+12.56110000`, fees `26.99575607`, funding `0`, and net `-14.43465608` USD. Independent per-trade gross, 5-bps fee, and net reconstruction differed by at most `5.01e-9` USD from serialized trade values. Audit fill PnL summed to `-14.434656070001076`; final broker cash and core sleeve were approximately `9985.56534393`, with zero reported ledger gap.
- All 18 recorded entry and exit quantities followed the observed `szDecimals=5` step. Each trade had one exit fill, `exit_fill_count: 1`, and `partial_exit_fill_count: 0`. No partial exit occurred. The 10:00 UTC funding boundary was crossed while flat. All 1,053 HTTP attempts returned valid JSON, with zero recorded retries or reconnects. Stress exceeded one on 30 ordinary ticks and reached `1.033`.
- On every ordinary tick, confirmed equity matched broker cash plus unrealized PnL within `1.55e-12` USD of the serialized values. The 71-line console contained 58 progress lines and no traceback. All 60 JSON samples in the 424-line monitor matched their tick records. Its 61 process samples ranged from 1,416 to 40,948 KiB RSS; all monitor lines were categorized.

## Limits

No signal, disconnect, stale/future book, partial fill, open-position funding settlement, liquidation, crash, or restart occurred. Displayed-depth fills used the same book as risk approval, without post-approval latency or book withdrawal. The observation cannot establish execution fidelity, a profitable strategy, bounded resources, or restart safety. The paper broker remains outside the atomic core checkpoint, and the production milestones remain open.

| Retained file | SHA-256 |
| --- | --- |
| `run-metadata.txt` | `085a86195be7ee9b681c0a7186270be6d4b551080fb66acc51377122ee47578e` |
| `exit-code.txt` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |
| `console.log` | `6316f3073794c63d44e37eea809ffe01af5e3ccd57a56f22a186fe763e737dfd` |
| `monitor.log` | `f25d3730585c9d1b20c1e9769e565b896fcff0af9efa11255295c365cd1c3b63` |
| `ticks.jsonl` | `1485fb740807918b3ac3c618e94f0143179ee0a4c3a4a04109786488cfe19435` |
| `audit.jsonl` | `d4caf997e729e0b65065f65bb755184fd8e4bea3b869d7cb489faf4121a6f5fa` |
| `state.json` | `b3361102e0c08ed1b930f7f2e400daa07b6907b7fffe9588b9d25717c90049c0` |
| `live_run_summary.json` | `6d56aae9fcf49f70d72665972715d97b4bbe9b30dd91e97ba80acf6a626f39a8` |
