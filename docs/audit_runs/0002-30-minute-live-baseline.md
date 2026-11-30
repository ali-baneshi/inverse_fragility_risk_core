# 0002 — Thirty-minute public-data baseline

## Scope and provenance

On 2026-11-30 the public BTC paper runner loaded at commit `afa9ecd` ran from 05:16:46.201766 UTC to 05:46:46.371309 UTC, for 1,800.17 seconds. It used public read-only market data, no API keys, and no real orders. Code was subsequently changed during the run; this is a pre-remediation baseline, not a run of the final working tree or a production-readiness certification.

The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-baseline-HxRAWU`, with console output redirected to that directory. A separate process sampled process status, counts, and the latest tick approximately once per minute beginning at 05:20:30 UTC. The complete raw files remain locally in the git-ignored directory; they are not automatically retained or portable with the repository.

## Findings and limits

900 ticks, 930 audit events, seven completed trades, net −$18.48464515, and a flat final position with reported cash gap zero. Fourteen fill ticks mixed pre-fill and post-fill accounting; `ded98ed` changed subsequent snapshots. Recorded quantities were not checked against instrument precision. No funding boundary, partial fill, disconnection, or restart was observed.

The observation does not establish venue execution, unattended durability, or profitability. Hashes below describe locally retained, git-ignored evidence; an unkeyed hash does not authenticate its writer. The complete historical analysis, commands, and measurements remain in `git show 866b92b:docs/audit_runs/0002-30-minute-live-baseline.md`.

| File | SHA-256 |
| --- | --- |
| `audit.jsonl` | `2d7a070d15745a4d69c6156a0e98b4d8a7ed7129fefa07757611ada934781013` |
| `ticks.jsonl` | `eff1f5fe530efb6b471611700b0ee76b61a926bab7f76eaecb0384b38f3bdaac` |
| `live_run_summary.json` | `ab1b4adc0fa095342961358305c2247c4fc8de6658a6f31bb6dcfa42d87baa7f` |
| `state.json` | `1f2975fdcd011223b66b3ffbbb4bc04490e3b9c1fd6ab7a656ed7e89c031e63b` |
| `console.log` | `2b0edf7608d8794fdae10c3cbb081c56f9a3f5048883498b1bb88d413669aa8d` |
| `monitor.log` | `155638efe79ea5c1107f710282521847ab14ae2a78cb47d5da280993572a8081` |
