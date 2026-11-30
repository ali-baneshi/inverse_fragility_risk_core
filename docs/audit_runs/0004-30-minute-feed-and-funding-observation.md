# 0004 — Thirty-minute feed and funding observation

## Scope and provenance

The BTC public-data runner loaded commit `631d90bd0a14409c852de6e117f4c5507cc8df7b` and ran from 2026-11-30 07:47:59.646931 to 08:18:00.321469 UTC, a reported 1,800.675 seconds. The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-review-BWucu6Pd`; console output was redirected to that directory. The wrapper independently captured exit code `0`. No keys or real orders were used.

Subsequent cashflow-sequencing and memory changes were committed while this process was running; it did not load or exercise them. Raw artifacts remain locally under the git-ignored output directory and are not portable with the repository. This is a diagnostic, not the planned restart/72-hour soak or a production acceptance test.

## Verified observations

- All 901 tick records parsed with contiguous sequence numbers: 900 normal ticks and one end-of-run close. No tick recorded a book error, context error, or stale context; venue timestamps did not repeat or move backward. Normal receive gaps ranged 0.464–3.601 seconds, and receive-minus-venue time ranged 0.367–1.145 seconds, subject to trustworthy clocks. The runner reported a maximum accepted-book gap of 3.601 seconds.
- All 964 audit records parsed: one volatility seed, one registration, 921 snapshots, 20 evaluations, and 21 fills. Audit timestamps did not move backward; `python3 forensics.py artifacts/readiness-review-BWucu6Pd/audit.jsonl` verified the chain, and the runner's modified-fill check detected tampering at line 252. The final state checkpoint matched the audit head; no position, reservation, or fault remained. This unkeyed chain has no independent anchor.
- Ten simulated entries and ten exits completed: seven `MAX_HOLD`, two `MOMENTUM_FLIP`, and one `END_OF_RUN`. Three trades won. Summed trade gross PnL was `8.38531684`, fees `29.96813433`, funding `0.01695047`, and net `-21.56586701` USD. Independently recomputing gross PnL and 5-bps fees from each recorded fill differed from the rounded trade fields by less than `5e-9` USD per trade. Audit fills summed to `-21.565867012323885`; broker cash, confirmed equity, and core sleeve ended at `9978.43413299`, with zero reported ledger gap.
- One UTC hour crossed while long. At 08:00:01.209468 UTC the logged position quantity, mid `59659.5`, and polled hourly rate `-0.0000056526` reproduce the positive funding cashflow `0.016950470196577465` before rounding. This verifies the implemented approximation, not finalized exchange settlement or atomic recovery.
- On all 900 normal ticks, confirmed equity matched broker cash plus unrealized PnL within `1.01e-8` USD of serialized rounding. The last end-of-run close record omitted unrealized PnL but was flat. A zero cross-check gap does not establish venue truth or crash-safe accounting.
- Of the regular ticks, 522 had stress above one, reaching `1.36`; the audit had no recorded reconciliation, clock, or fault halt. The sampled console contained 57 progress lines and no traceback. Thirty JSON samples in the 245-line monitor matched their corresponding tick records; its 31 process samples ranged from 5,808 to 40,416 KiB RSS, including startup. All console and monitor lines were parsed or inspected; neither stream alone captures every tick.
- A separate public `metaAndAssetCtxs` observation at 08:26:40 UTC returned BTC `szDecimals=5`. All ten recorded exit quantities exceeded five decimal places. This later observation does not establish that the rule was unchanged throughout the run; the observed runner did not enforce quantity precision or minimum order constraints. Displayed-depth fills used the same book as risk approval, without post-approval latency.

## Limits

No disconnect, stale/future book, partial fill, liquidation, process crash, or restart occurred. The run does not establish profitable trading, live-execution fidelity, bounded resource consumption, recoverability, or unattended readiness. The paper broker and core are not committed atomically, and current production milestones remain open in `docs/PRODUCTION_READINESS_PLAN.md`.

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
