# 0009 — Thirty-minute risk-arithmetic observation

## Scope and provenance

The BTC public-data runner loaded commit `9a626af462bef1d258632aa610d2c6f9c879d978` and reported 2026-11-30 09:43:27.844302–10:13:28.559184 UTC, or 1,800.715 seconds. It ran `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-riskfix-xTL6KHAj`; the wrapper recorded exit `0`. Other paper processes overlapped on the same public IP but used independent state and output directories. No keys or real orders were used.

This process loaded the zero-notional and non-finite price-risk fixes, but not the later timelock, unrounded survival, stricter feed parsing, or checkpoint-content binding changes. Raw artifacts remain locally in the git-ignored directory. This is not the planned restart/72-hour soak or evidence of production readiness.

## Observation

901 ticks and 951 audit records, no book/context errors or retries, flat ending. Eight simulated round trips: gross `+8.36105000`, fees `23.97813201`, funding `0`, net `-15.61708203` USD; cash approximately `9984.38291798`, reported ledger gap zero. Independent chain verification matched checkpoint; modified-fill tampering was detected. All exits were single fills; the UTC-hour boundary was crossed while flat.

No crash, live restart, partial fill or open-position funding settlement was exercised. Simulated displayed-depth fills are not venue execution; this is not a production-readiness or profitability certificate. The original detailed analysis, including verification methods and all individual observations, is retained at `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/audit_runs/0009-30-minute-risk-arithmetic-observation.md`. Raw artifacts remain local and git-ignored, not guaranteed retained.

| Retained file | SHA-256 |
| --- | --- |
| `run-metadata.txt` | `f60b878e788b106563a3f8a2d95f370032f3c502e70259f8f70b5d9f995afe90` |
| `exit-code.txt` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |
| `console.log` | `6cc5b60df7b474caf7c598f1db5262a8d701c036b0e0ec29fa856600e8cfbd8d` |
| `monitor.log` | `0c0343548866ca8754be8921e8418590ce039563522924a4d83eee57714c83ff` |
| `ticks.jsonl` | `57c6ec966a7e377cc694c15bf2c0e7dc586fc1e4f6e38deb66d9cdad7174098d` |
| `audit.jsonl` | `4d8605eee31e39bdeaffdaf1d4d491ebfc750fd67d8e6dde5ae818b982a97980` |
| `state.json` | `234180d88f31aacf0683b742a218be7aa1df5be9d7055a0703daedc836f8959d` |
| `live_run_summary.json` | `255b0980508c14fb379a3b1d37da3b13ea0a8d7c263dddbfb1282588fa6` |
