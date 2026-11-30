# 0009 — Thirty-minute risk-arithmetic observation

## Scope and provenance

The BTC public-data runner loaded commit `9a626af462bef1d258632aa610d2c6f9c879d978` and reported 2026-11-30 09:43:27.844302–10:13:28.559184 UTC, or 1,800.715 seconds. It ran `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-riskfix-xTL6KHAj`; the wrapper recorded exit `0`. Other paper processes overlapped on the same public IP but used independent state and output directories. No keys or real orders were used.

This process loaded the zero-notional and non-finite price-risk fixes, but not the later timelock, unrounded survival, stricter feed parsing, or checkpoint-content binding changes. Raw artifacts remain locally in the git-ignored directory. This is not the planned restart/72-hour soak or evidence of production readiness.

## Verified observations

- All 901 tick records parsed with contiguous sequence numbers: 900 ordinary ticks and one end-of-run close. There were no recorded book, context, or stale-context errors. Ordinary receive gaps were 0.680–3.400 seconds; receive-minus-exchange time was 0.317–1.200 seconds. Exchange timestamps neither repeated nor moved backward. These age checks rely on trustworthy clocks.
- All 951 audit records parsed: one volatility seed, one registration, 917 snapshots, 16 evaluations, and 16 fills. The canonical SHA-256 chain was independently recomputed and also verified by `python3 forensics.py artifacts/readiness-riskfix-xTL6KHAj/audit.jsonl`; its head matched the checkpoint. The runner detected a modified fill at line 156. The final state had no recorded position, reservation, or fault. This historical chain did not bind checkpoint content and has no external anchor.
- Eight simulated round trips completed, with one profitable: six `MAX_HOLD`, one `MOMENTUM_FLIP`, and one `END_OF_RUN`. Gross PnL was `+8.36105000`, modeled fees `23.97813201`, funding `0`, and net `-15.61708203` USD. Independently recomputing each trade's gross PnL, 5-bps fees, and net from recorded fills differed by at most `5.01e-9` USD per trade. The audit's fill cashflows summed to `-15.617082015001014`; final broker cash and core sleeve were both approximately `9984.38291798`, with zero reported ledger gap.
- All 16 entry and exit quantities were multiples of the observed `szDecimals=5` step. Each completed trade had one exit fill, `exit_fill_count: 1`, and `partial_exit_fill_count: 0`. No partial exit occurred. The 10:00 UTC funding boundary was crossed while flat; this run did not exercise a funding payment. All 1,053 HTTP attempts received valid JSON, with zero reported retries or reconnects. Stress exceeded one on 72 ordinary ticks and reached `1.3`.
- Confirmed equity matched broker cash plus unrealized PnL on every ordinary tick within `1.64e-12` USD of the serialized values. The 70-line console contained 57 progress lines and no traceback. All 60 JSON samples in the 424-line monitor matched the corresponding tick records. Its 61 process samples ranged from 4,732 to 40,888 KiB RSS; all monitor lines were categorized as timestamps, process samples, file counts, tick samples, or separators.

## Limits

No signal, disconnect, stale/future book, partial fill, open-position funding settlement, liquidation, crash, or restart occurred. Displayed-depth fills used the same book as risk approval, without post-approval latency or book withdrawal. Neither this session nor a zero ledger gap proves execution fidelity, profitability, bounded resources, or restart safety. The broker is not atomically persisted with the core, and the production milestones remain open.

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
