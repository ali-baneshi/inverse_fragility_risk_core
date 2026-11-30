# 0005 — Thirty-minute precision observation

## Scope and provenance

The BTC public-data runner loaded commit `d6d2cfa3714281dbf60de9c5f917a6a306436d9a` and reported a session from 2026-11-30 08:39:03.694277 to 09:09:04.832097 UTC, lasting 1,801.138 seconds. The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-final-jBmnifRH`; its wrapper captured exit code `0`. No keys or real orders were used. Another paper session used the same public IP from 08:51:05 UTC; the processes had separate state and output directories.

Later signal handling, sidecar I/O latching, and exit-count corrections were not loaded by this process. Raw artifacts remain locally in the git-ignored output directory, not in the repository. This is a diagnostic, not the planned restart/72-hour soak or a production acceptance test.

## Findings and limits

901 ticks, 945 audit events, seven trades, net −$18.06615475, and a flat final position with reported cash gap zero. All recorded fill quantities respected polled five-decimal precision. No partial fill occurred; historical `partial_exit_fills` counted every exit fill. The funding boundary occurred while flat.

The checkpoint matched audit head `e538ceb454dc35ed39aab9eb77f16df420ed03c9870f955d578c5ab5bce5f954`. The observation does not establish venue execution, unattended durability, or profitability. Hashes below describe locally retained, git-ignored evidence; an unkeyed hash does not authenticate its writer. The complete historical analysis, commands, and measurements remain in `git show 866b92b:docs/audit_runs/0005-30-minute-precision-observation.md`.

| Retained file | SHA-256 |
| --- | --- |
| `run-metadata.txt` | `d8901bef0d929051aa33a64f3936869a706268d0a1a9020e46ec622d988080eb` |
| `exit-code.txt` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |
| `console.log` | `b30e734e4295e4469d5a564e84dad393b9ba356009a721c2a4cde7c2fdcee41b` |
| `monitor.log` | `f38ccb13ecd79616fd33561b0bc202258d3972a23fdfb6689131532d7d189d6f` |
| `ticks.jsonl` | `833c2e6499ece7a3341b3d49e782948c488edbbe7172555b83e588474b42f0d2` |
| `audit.jsonl` | `44a28572868488ec9e0648f798b9888b60a450c84f6e789a10d8ce80652a3269` |
| `state.json` | `995ea2d46725f6ddae1ae52746cc7f378c935f5949781bbf8b67be9a1c9548ab` |
| `live_run_summary.json` | `31c4a6058a1efd1c4499ce7083a92eb0475bcb7fbedee6571718fef5d83a2f32` |
