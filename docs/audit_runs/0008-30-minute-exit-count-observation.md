# 0008 — Thirty-minute exit-count observation

## Scope and provenance

The BTC public-data runner loaded commit `aaa9abe94428a89296cc15ecd89153e749c05f4d` and reported a session from 2026-11-30 09:24:47.198707 to 09:54:47.410986 UTC, lasting 1,800.212 seconds. The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-finalfix-MRZtyoVj`; its wrapper recorded exit code `0`. No keys or real orders were used. Separate paper processes shared the public IP until 09:39:39 UTC and from 09:43:26 UTC; their state and output directories were independent.

This process loaded the exit-count correction but not the later zero-notional, numerical-risk, or timelock fixes. Raw artifacts remain locally in the git-ignored output directory, not in the repository. This diagnostic is not the planned crash/restart/72-hour soak or a production acceptance test.

## Observation

900 ticks, 950 audit records, no book/context errors, no retries, flat ending. Eight simulated round trips: gross `-6.81416000`, fees `23.96785132`, funding `0`, net `-30.78201130` USD; cash `9969.21798870`, reported ledger gap zero. Independent chain verification matched checkpoint head `4b5a3bd11ab1d0543bf72036712d258f1262be0fbaf4ec22821756bb7908c948`; modified-fill tampering was detected. Eight exits were single fills; no funding boundary or partial exit occurred.

No crash, live restart, partial fill or open-position funding settlement was exercised. Simulated displayed-depth fills are not venue execution; this is not a production-readiness or profitability certificate. The original detailed analysis, including verification methods and all individual observations, is retained at `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/audit_runs/0008-30-minute-exit-count-observation.md`. Raw artifacts remain local and git-ignored, not guaranteed retained.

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
