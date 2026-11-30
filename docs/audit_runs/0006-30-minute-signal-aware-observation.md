# 0006 — Thirty-minute signal-aware observation

## Scope and provenance

The BTC public-data runner loaded commit `d9dea4a0223ffd812992c7fc7e412bf257adcecb` and reported a session from 2026-11-30 08:51:06.792358 to 09:21:07.348460 UTC, lasting 1,800.556 seconds. The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-signal-2soKB0CN`; its wrapper recorded exit code `0`. No keys or real orders were used. Separate paper processes shared the public IP during the first 18 minutes and the last 12 minutes; their state and output directories were independent.

No signal was sent in this observation, so it does not test signal handling. Later sidecar I/O latching, exit-count, and reference-simulation lifecycle changes were not loaded. Raw artifacts remain locally in the git-ignored output directory, not in the repository. This diagnostic is not the planned crash/restart/72-hour soak or a production acceptance test.

## Findings and limits

901 ticks, 957 audit events, nine trades, net −$15.16617257, and a flat final position with reported cash gap zero. Recorded quantities respected polled five-decimal precision. No signal or partial fill occurred; historical `partial_exit_fills` counted every exit fill. The funding boundary occurred while flat.

The checkpoint matched audit head `a97b4d37754fa43538c5e9b6541a23d3b5e8a11d0f739042ba84e00738134e6b`. The observation does not establish venue execution, unattended durability, or profitability. Hashes below describe locally retained, git-ignored evidence; an unkeyed hash does not authenticate its writer. The complete historical analysis, commands, and measurements remain in `git show 866b92b:docs/audit_runs/0006-30-minute-signal-aware-observation.md`.

| Retained file | SHA-256 |
| --- | --- |
| `run-metadata.txt` | `63192ab41459070a3b42a6076046b21fa062a1dcdbece7d5a6b771faabcb3716` |
| `exit-code.txt` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |
| `console.log` | `d71d5ef13c0092570b4ab387b302a6e26f01e76c38cb7831611098a639acc139` |
| `monitor.log` | `514136af2de1d791322003f9c466dddd212d45f424abdce3cedd79a84b73d8f1` |
| `ticks.jsonl` | `382d70ecf089493edf2b12b1ed93b3c46d76363c83d22ffbb3f7c063d0067c63` |
| `audit.jsonl` | `e6b23be68e9c1a3c47d28321517ed18d00a76566f524926fcbd6b143469728bb` |
| `state.json` | `557aa77c2c6be0c3e75bfcef88288621153e162a970306429eae99eaa41ca7ab` |
| `live_run_summary.json` | `1f5c4858ee24c4810030c59b403872b3b4e62bb54ff539dbe378d42caa8292ae` |
