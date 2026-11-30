# 0011 — Thirty-minute book-integrity observation

## Scope and provenance

The BTC public-data runner loaded commit `6e299fba5a19a80d7026826a341e3e6f85929f21` and reported 2026-11-30 10:07:26.033243–10:37:27.643128 UTC, or 1,801.610 seconds. It ran `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-bookfix-ZaUseeQl`; the wrapper recorded exit `0`. Other public paper sessions overlapped on the same IP with independent state and output. No private keys or real orders were used.

This process included stricter order-book parsing but predates checkpoint-content binding, the structural post-check, and the offline calibration fix. Its artifacts remain in the local git-ignored directory. It is not a crash/restart/72-hour soak or production acceptance test.

## Observation

898 ticks and 930 audit records, no book/context errors or retries, flat ending. Five simulated round trips: gross `+3.98546000`, fees `14.99848005`, funding `0`, net `-11.01302005` USD; cash approximately `9988.98697995`, reported ledger gap zero. Independent chain verification matched checkpoint; modified-fill tampering was detected. All exits were single fills; no funding boundary occurred. Loading copies of the historical audit and state into the newer sidecar yielded `AUDIT_STATE_CONTENT_UNBOUND`.

No crash, live restart, partial fill or open-position funding settlement was exercised. Simulated displayed-depth fills are not venue execution; this is not a production-readiness or profitability certificate. The original detailed analysis, including verification methods and all individual observations, is retained at `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/audit_runs/0011-30-minute-book-integrity-observation.md`. Raw artifacts remain local and git-ignored, not guaranteed retained.

| Retained file | SHA-256 |
| --- | --- |
| `run-metadata.txt` | `2413a683c5a1b22855007726549b1cac5cfd230681b3528fb9aa51be4c9a59be` |
| `exit-code.txt` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |
| `console.log` | `f0d648f32f7c0802ae74ce1624c7f4a0f709c79b1050af6b9cb1feac056739ad` |
| `monitor.log` | `f07872c4d6f769fe997cc223a3ddfb9553bef740ad39c3b74b1c694a2a702aae` |
| `ticks.jsonl` | `4961c1871688533d32aa5028d85ff68d1d88dab707c725e314db8c09e4ca7261` |
| `audit.jsonl` | `ade4fb1e21089b1c05f67a576113ea9ae807574e7cdd89275a1c13dc8be9da43` |
| `state.json` | `739a1553a238c73ac21bcbe40a295cb5cd86c3fb5acabe3dda0c56c0f11e7bae` |
| `live_run_summary.json` | `60c4448256ab6030cc144b792894bd79f63ab980472ec7544a46c185a5f79f14` |
