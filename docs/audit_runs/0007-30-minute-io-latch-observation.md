# 0007 — Thirty-minute sidecar I/O observation

## Scope and provenance

The BTC public-data runner loaded commit `3a74324380b9894c3fe70d552ec679fd4f563ec0` and reported a session from 2026-11-30 09:09:38.172954 to 09:39:39.016075 UTC, lasting 1,800.843 seconds. The command was `python3 -u hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir artifacts/readiness-io-l2m1YlFf`; its wrapper recorded exit code `0`. No keys or real orders were used. Separate paper processes shared the public IP until 09:21:07 UTC and from 09:24:45 UTC; their state and output directories were independent.

This process exercised the I/O-latch implementation's successful-write path but did not inject an I/O failure. It did not load the later exit-count, zero-notional, or price-arithmetic fixes. Raw artifacts remain locally in the git-ignored output directory, not in the repository. This diagnostic is not the planned crash/restart/72-hour soak or a production acceptance test.

## Findings and limits

901 ticks, 951 audit events, eight trades, net −$24.07077829, and a flat final position with reported cash gap zero. Recorded quantities respected polled five-decimal precision. This exercised successful I/O only: no injected write fault occurred. No partial fill occurred; historical `partial_exit_fills` counted every exit fill.

The checkpoint matched audit head `89280b19f0d175a92f134076cb2544ee8155a5b186bc50715e17d12d3203874c`. The observation does not establish venue execution, unattended durability, or profitability. Hashes below describe locally retained, git-ignored evidence; an unkeyed hash does not authenticate its writer. The complete historical analysis, commands, and measurements remain in `git show 866b92b:docs/audit_runs/0007-30-minute-io-latch-observation.md`.

| Retained file | SHA-256 |
| --- | --- |
| `run-metadata.txt` | `e832673ff2768eb1b4af8c83f73dcf0cb0ca6dbf1ed0191980e5c69f7debe70c` |
| `exit-code.txt` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |
| `console.log` | `325bc322423e3a46a633a9570781855c437cee2128aebb5da16f8a56ded239ee` |
| `monitor.log` | `8302a779540b3349007b23750f0fbddb2988648dc398e4e16d411d5cd8207d99` |
| `ticks.jsonl` | `df1851f9affbcf028f2b5ddd873b280b87c0e48cdb55e0d7814832a0426afa30` |
| `audit.jsonl` | `db4dc6d9b02234b5586397a4a8102609e2f0d753f83c03b026016480ed56a29f` |
| `state.json` | `35a756ae6dfff01c72a4e1f382169ad5634fd6f5dda88bed909a0e1a69028200` |
| `live_run_summary.json` | `b8550eecb891631faa7f7ccf2b604ae59b2267174ba35e545901e472ad02ff04` |
