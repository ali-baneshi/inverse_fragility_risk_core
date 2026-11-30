# 0002 — Thirty-minute public-data baseline

## Scope and provenance

On 2026-11-30 the public BTC paper runner loaded at commit `afa9ecd` ran from 05:16:46.201766 UTC to 05:46:46.371309 UTC, for 1,800.17 seconds. It used public read-only market data, no API keys, and no real orders. Code was subsequently changed during the run; this is a pre-remediation baseline, not a run of the final working tree or a production-readiness certification.

The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-baseline-HxRAWU`, with console output redirected to that directory. A separate process sampled process status, counts, and the latest tick approximately once per minute beginning at 05:20:30 UTC. The complete raw files remain locally in the git-ignored directory; they are not automatically retained or portable with the repository.

## Verified observations

- All 900 tick records parsed, had contiguous sequence numbers, and reported no book-fetch errors, out-of-order books, context errors, or stale-context flags. Exchange timestamps advanced on every tick. Local receive time minus the venue timestamp ranged from 0.335 to 1.132 seconds; this comparison depends on both clocks and is not proof that a timestamp is truthful.
- There were 1,052 public requests, zero recorded retries or reconnects, seven simulated entries, and seven completed simulated exits. One trade won. The runner ended flat with no session error. No UTC funding boundary occurred during the run.
- Summing the seven rounded trade records produced gross PnL `2.50180825`, fees `20.98645338`, funding `0`, and net PnL `-18.48464515` USD. The independently summed audit fill cashflows were `-18.484645139729757`; broker cash finished at `9981.51535486`, with zero reported broker/core cash gap. Small differences reflect rounding of individual trade records.
- All 930 audit records parsed; an independent event count found 900 snapshots, 14 evaluations, and 14 fills. `python3 forensics.py artifacts/readiness-baseline-HxRAWU/audit.jsonl` verified the hash chain. The runner's modification test reported detection at audit line 308. An unkeyed chain cannot authenticate the writer or detect a complete rewrite without a trusted external anchor.
- Every one of the 14 fill ticks mixed pre-fill confirmed equity and unrealized PnL with post-fill broker cash or exposure. Entry discrepancies included the entry fee; exit discrepancies reflected the executed close. `ded98ed` changes subsequent runs to snapshot after simulated fills, with targeted entry, partial-exit, and full-exit regressions. This run predates that fix.
- All seven reported exit quantities had more precision than a `0.00001` quantity step. The runner did not query or enforce the venue's quantity rules, so this observation alone does not independently establish the applicable rule or a valid exchange order.

The raw audit and tick files were approximately 355 KiB and 770 KiB respectively for this half-hour. Retention and in-memory growth are unbounded; extrapolating those rates is illustrative only, not a measured long-run capacity estimate.

## Boundaries and unresolved problems

This calm session did not exercise reconnects, stale or future market data, an open position across an hourly funding boundary, partial exits, liquidation, a crash, or restart continuity. Its zero gap and successful audit do not prove realistic execution, funding accuracy, atomic broker recovery, venue-rule compliance, or bounded disk and memory use. The displayed-book fill assumption is not a guaranteed executable price. The tracked production plan remains incomplete and the runner remains unsuitable for unattended strict paper trading.

The reviewed raw artifacts had these SHA-256 digests:

| File | SHA-256 |
| --- | --- |
| `audit.jsonl` | `2d7a070d15745a4d69c6156a0e98b4d8a7ed7129fefa07757611ada934781013` |
| `ticks.jsonl` | `eff1f5fe530efb6b471611700b0ee76b61a926bab7f76eaecb0384b38f3bdaac` |
| `live_run_summary.json` | `ab1b4adc0fa095342961358305c2247c4fc8de6658a6f31bb6dcfa42d87baa7f` |
| `state.json` | `1f2975fdcd011223b66b3ffbbb4bc04490e3b9c1fd6ab7a656ed7e89c031e63b` |
| `console.log` | `2b0edf7608d8794fdae10c3cbb081c56f9a3f5048883498b1bb88d413669aa8d` |
| `monitor.log` | `155638efe79ea5c1107f710282521847ab14ae2a78cb47d5da280993572a8081` |
