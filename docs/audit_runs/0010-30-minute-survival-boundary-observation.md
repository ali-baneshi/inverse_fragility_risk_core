# 0010 — Thirty-minute survival-boundary observation

## Scope and provenance

The BTC public-data runner loaded commit `8443bd7f2456f26129f634e573501addc00080ec` and reported 2026-11-30 09:55:12.261436–10:25:13.629119 UTC, or 1,801.368 seconds. It ran `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-current-M3OBMXoy`; the wrapper recorded exit `0`. Other paper processes overlapped on the same public IP with independent state and output directories. No keys or real orders were used.

This process loaded the unrounded survival check but predates stricter book parsing, checkpoint-content binding, and offline calibration changes. Its artifacts remain locally in the git-ignored directory. It is not a crash/restart/72-hour soak or a production acceptance test.

## Observation

901 ticks and 957 audit records, no book/context errors or retries, flat ending. Nine simulated round trips: gross `+12.56110000`, fees `26.99575607`, funding `0`, net `-14.43465608` USD; cash approximately `9985.56534393`, reported ledger gap zero. Independent chain verification matched checkpoint; modified-fill tampering was detected. All exits were single fills; the UTC-hour boundary was crossed while flat.

No crash, live restart, partial fill or open-position funding settlement was exercised. Simulated displayed-depth fills are not venue execution; this is not a production-readiness or profitability certificate. The original detailed analysis, including verification methods and all individual observations, is retained at `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/audit_runs/0010-30-minute-survival-boundary-observation.md`. Raw artifacts remain local and git-ignored, not guaranteed retained.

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
