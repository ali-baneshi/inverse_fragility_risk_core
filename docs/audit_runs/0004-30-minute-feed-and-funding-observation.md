# 0004 — Thirty-minute feed and funding observation

## Scope and provenance

The BTC public-data runner loaded commit `631d90bd0a14409c852de6e117f4c5507cc8df7b` and ran from 2026-11-30 07:47:59.646931 to 08:18:00.321469 UTC, a reported 1,800.675 seconds. The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-review-BWucu6Pd`; console output was redirected to that directory. The wrapper independently captured exit code `0`. No keys or real orders were used.

Subsequent cashflow-sequencing and memory changes were committed while this process was running; it did not load or exercise them. Raw artifacts remain locally under the git-ignored output directory and are not portable with the repository. This is a diagnostic, not the planned restart/72-hour soak or a production acceptance test.

## Findings and limits

901 ticks, 964 audit events, ten trades, net −$21.56586701, and a flat final position with reported cash gap zero. One exposed hourly boundary produced an internally reconstructed +$0.01695047 modeled funding cashflow; it did not establish finalized settlement. A later metadata observation reported five quantity decimals, while recorded quantities exceeded that precision; it does not establish the rule throughout the run.

The observation does not establish venue execution, unattended durability, or profitability. Hashes below describe locally retained, git-ignored evidence; an unkeyed hash does not authenticate its writer. The complete historical analysis, commands, and measurements remain in `git show 866b92b:docs/audit_runs/0004-30-minute-feed-and-funding-observation.md`.

| Retained file | SHA-256 |
| --- | --- |
| `run-metadata.txt` | `f819809f23ee8a352caf9b8f708e02ae4d7de3b26935338676eeef01bddf2a25` |
| `exit-code.txt` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |
| `console.log` | `5eeecde97d0618bb687cfd030567e2f3896951e9b9d69da8b5038da16956cd77` |
| `monitor.log` | `1256ec6668212610dddfabdc96a067600b9a65005f0b289256b2d4fda6c90aed` |
| `ticks.jsonl` | `36ea1d954aa0d3225e6c8665c00ec3e6b6b0cf8406e865e3c33115e719b731d6` |
| `audit.jsonl` | `31dd3d7c194e90922f57b840517eec019a893f8d7cce946175f87191b801d3f9` |
| `state.json` | `db0847defd3a019c67a7d104a3c34a3c816016c4f4a3c2a14ed52d2469cc8f56` |
| `live_run_summary.json` | `1b4dcbd21eb5f35c9022cc80acf8b69159c4ddc4971a8241c382eaac30b9db8a` |
| `btc_meta_observation.json` | `f7b8c874b045fe6da1b3979812d50d2c6fed06469943e1756a64f17f31496243` |
