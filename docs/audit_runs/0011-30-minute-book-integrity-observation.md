# 0011 — Thirty-minute book-integrity observation

## Scope and provenance

The BTC public-data runner loaded commit `6e299fba5a19a80d7026826a341e3e6f85929f21` and reported 2026-11-30 10:07:26.033243–10:37:27.643128 UTC, or 1,801.610 seconds. It ran `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-bookfix-ZaUseeQl`; the wrapper recorded exit `0`. Other public paper sessions overlapped on the same IP with independent state and output. No private keys or real orders were used.

This process included stricter order-book parsing but predates checkpoint-content binding, the structural post-check, and the offline calibration fix. Its artifacts remain in the local git-ignored directory. It is not a crash/restart/72-hour soak or production acceptance test.

## Verified observations

- All 898 tick records parsed with contiguous sequence numbers. No book, context, or stale-context errors were recorded. Ordinary receive gaps were 0.473–5.442 seconds and receive-minus-exchange time was 0.330–1.382 seconds. Exchange timestamps neither repeated nor moved backward; age measurements assume trustworthy clocks.
- All 930 audit records parsed: one volatility seed, one registration, 908 snapshots, 10 evaluations, and 10 fills. Independent canonical SHA-256 recomputation and `python3 forensics.py artifacts/readiness-bookfix-ZaUseeQl/audit.jsonl` verified the chain, whose head matched the checkpoint. The runner detected a modified fill at line 156. No position, reservation, or fault remained.
- This historical audit has no checkpoint-content digest. Opening copies of its audit and state with the current sidecar produced `AUDIT_STATE_CONTENT_UNBOUND` and a halted health response; this is not paper-broker recovery. The original files were not modified.
- Five simulated round trips completed, with one profitable: four `MAX_HOLD` and one `MOMENTUM_FLIP`. Gross PnL was `+3.98546000`, fees `14.99848005`, funding `0`, and net `-11.01302005` USD. Independent per-trade gross, 5-bps fee, and net reconstruction differed by at most `2.78e-16` USD from serialized trade values. Audit fill PnL summed to `-11.01302005`; final broker cash and core sleeve were approximately `9988.98697995`, with zero reported ledger gap.
- All 10 recorded entry and exit quantities followed the observed `szDecimals=5` step. Each trade had one exit fill and zero partial exit fills. No UTC-hour boundary occurred during the run. All 1,050 HTTP attempts returned valid JSON, with zero recorded retries or reconnects. Stress exceeded one on 12 ticks and reached `1.3`.
- On every tick, confirmed equity matched broker cash plus unrealized PnL within `1.66e-12` USD of serialized values. The 71-line console contained 58 progress lines and no traceback. All 60 JSON samples in the 363-line monitor matched their tick records. Its 61 process samples ranged from 232 to 40,956 KiB RSS; all monitor lines were categorized.

## Limits

No signal, disconnect, rejected malformed book, partial fill, funding settlement, liquidation, crash, or running-session restart occurred. Displayed-depth fills used the same book as risk approval, without post-approval latency or book withdrawal. The observation cannot establish execution fidelity, profitability, bounded resources, or restart safety. The paper broker remains outside the core checkpoint, and the production milestones remain open.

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
