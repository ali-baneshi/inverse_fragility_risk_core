# 0003 — Thirty-minute post-fix observation

## Scope and provenance

The BTC public-data paper runner loaded code at commit `e3273d4`; later commits were made while its already-running process continued. It reported 2026-11-30 06:06:20.407006–06:36:21.508950 UTC, 1,801.102 seconds, with no session error. The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-candidate-8kYgVW`, with console output redirected there. No keys or real orders were used. The surrounding zsh wrapper attempted to assign its read-only `status` variable after Python finished, so the Python process exit status was **not independently captured**; the summary, logs, and final state are the evidence, not an observed zero exit code.

This is not a test of later rate-limit, client-lifecycle, candle, rounding, or spread-history changes, nor an acceptance test of the incomplete production plan. Raw artifacts remain locally in the git-ignored directory and are not portable with the repository.

## Findings and limits

901 ticks, 939 audit events, six trades, net −$20.82637808, and a flat final position with reported cash gap zero. Post-fill telemetry matched the broker ledger within serialized rounding. Stress exceeded one on 18 ticks despite sampled console values of one. A later metadata observation reported five quantity decimals, while recorded quantities exceeded that precision; the nearby observation does not establish the rule throughout the run.

The observation does not establish venue execution, unattended durability, or profitability. Hashes below describe locally retained, git-ignored evidence; an unkeyed hash does not authenticate its writer. The complete historical analysis, commands, and measurements remain in `git show 866b92b:docs/audit_runs/0003-30-minute-post-fix-observation.md`.

| Retained file | SHA-256 |
| --- | --- |
| `audit.jsonl` | `915a30988a28c76acfda87f3caddcbdb17b189af00014ca572b5633d5afc9945` |
| `ticks.jsonl` | `c3997837cd84a334c22791e30f3c56b4babc4f5e40919f9b70a746faf2ce7d64` |
| `live_run_summary.json` | `9493cb878ed907e36a36c778d4fe07be776af3bdcb0c7d8e829790190bbddfcd` |
| `state.json` | `7b1c294fdba1e7e477ddb4faa5698374d18d755a763cc05d5bde462e2a1af9cd` |
| `console.log` | `823be4f74fbf227ecaa355c4a5a9cc758f60fe28f92abc2084fcd24651c2cce8` |
| `monitor.log` | `d421e34d9792a38e67ebe90ee1697d2926e952bad69c3cdaad4473816aac2b40` |
| `btc_meta_observation.json` | `c354eb7c6c610c32ee602d7b7d03bf84e6387e4b5552a55ac309e394b9e17cfe` |
