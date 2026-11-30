# 0003 — Thirty-minute post-fix observation

## Scope and provenance

The BTC public-data paper runner loaded code at commit `e3273d4`; later commits were made while its already-running process continued. It reported 2026-11-30 06:06:20.407006–06:36:21.508950 UTC, 1,801.102 seconds, with no session error. The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-candidate-8kYgVW`, with console output redirected there. No keys or real orders were used. The surrounding zsh wrapper attempted to assign its read-only `status` variable after Python finished, so the Python process exit status was **not independently captured**; the summary, logs, and final state are the evidence, not an observed zero exit code.

This is not a test of later rate-limit, client-lifecycle, candle, rounding, or spread-history changes, nor an acceptance test of the incomplete production plan. Raw artifacts remain locally in the git-ignored directory and are not portable with the repository.

## Verified observations

- All 901 tick records parsed with contiguous sequence numbers: 900 normal observations and one end-of-run close. There were no recorded book, context, or stale-context errors, backward or repeated exchange timestamps. Receive-minus-exchange time ranged 0.301–1.120 seconds, subject to the trustworthiness of both clocks. The separately sampled monitor contained 29 valid tick records, each matching its source record; the console and monitor were reviewed in full.
- The periodic console lines all displayed stress `1.000`, but 18 individual ticks had stress above one, peaking at `1.300` and `sigma_eff=0.039`. Thus sampling console output alone would have missed real transient behavior. None of the 11 ordinary entry/exit action ticks had stress above one; the final close tick did not record stress.
- Six entries and six exits completed, with no winning trade. Summed rounded trade gross PnL was `-2.84050876`, fees `17.98586930`, funding `0`, and net `-20.82637808` USD. Independent recomputation from each quantity, entry/exit price and 5-bps fees agreed within rounding. Audit fills summed to `-20.82637808365122`; final broker cash and core sleeve were `9979.17362192`, with zero reported gap and no remaining position or reservation.
- For all 900 regular ticks, `confirmed_equity` matched `broker_cash + unrealized_pnl` within approximately `1.1e-8` USD after serialized rounding. Eleven fill ticks had all three fields and met that check; the final close tick omitted `unrealized_pnl` but ended flat with cash equal to confirmed equity. This supports the post-fill telemetry fix for this run, not crash-safe accounting.
- All 939 audit events parsed: one seed, one registration, 913 snapshots, 12 evaluations, and 12 fills, with no backward audit timestamps. `python3 forensics.py artifacts/readiness-candidate-8kYgVW/audit.jsonl` verified the hash chain; the runner's modified-fill test reported detection at line 311. The chain is unkeyed and has no independent external anchor.
- A separate public metadata query at 06:40:02 UTC reported BTC `szDecimals=5`; every one of the six exit quantities in this session exceeded five decimal places. This nearby metadata observation does not prove that venue rules were unchanged throughout the run. Quantity precision is not enforced by the runner, and other order constraints remain unmodeled.
- The historical summary incorrectly labeled `spread_vs_normal` as a fixed neutral input and omitted funding from its broker-ledger description. The dynamic spread was actually used; subsequent code corrects the summary and prevents timestamp-rejected books from entering spread history. This observation predates those changes.

The runner recorded 1,053 successful JSON responses, zero retries and reconnects. Its old counter did not include failed attempts. Audit and tick files occupied 365,326 and 787,899 bytes; neither disk growth nor retained in-memory history is bounded.

## Evidence and limits

No UTC funding boundary, disconnect, stale/future book, partial fill, liquidation, process crash, or restart was exercised. A zero reconciliation gap checks the simulator's ledgers, not exchange truth. It cannot establish realistic fills, venue-rule compliance, finalized funding, recovery, or long-term profitability. `docs/PRODUCTION_READINESS_PLAN.md` remains open and the system is not ready for unattended strict paper trading.

| Retained file | SHA-256 |
| --- | --- |
| `audit.jsonl` | `915a30988a28c76acfda87f3caddcbdb17b189af00014ca572b5633d5afc9945` |
| `ticks.jsonl` | `c3997837cd84a334c22791e30f3c56b4babc4f5e40919f9b70a746faf2ce7d64` |
| `live_run_summary.json` | `9493cb878ed907e36a36c778d4fe07be776af3bdcb0c7d8e829790190bbddfcd` |
| `state.json` | `7b1c294fdba1e7e477ddb4faa5698374d18d755a763cc05d5bde462e2a1af9cd` |
| `console.log` | `823be4f74fbf227ecaa355c4a5a9cc758f60fe28f92abc2084fcd24651c2cce8` |
| `monitor.log` | `d421e34d9792a38e67ebe90ee1697d2926e952bad69c3cdaad4473816aac2b40` |
| `btc_meta_observation.json` | `c354eb7c6c610c32ee602d7b7d03bf84e6387e4b5552a55ac309e394b9e17cfe` |
