# Historical Live Public-API Audit

Historical observations, not a current specification or readiness certificate. The complete pre-consolidation index is `git show 0435293:LIVE_AUDIT_REPORT.md`; the original dated report, commands and hashes are `git show 792c1c9:LIVE_AUDIT_REPORT.md`. Runs used public Hyperliquid data and simulated orders, without private keys or authenticated orders. V1–v4 raw logs were removed from the current tree but remain in Git history at `8ef1d59`; v5–v8 raw logs are not tracked in the current tree. Dates are Asia/Tehran.

These results predate the package reorganization and pre-release changes. To run a new public-data simulation, use the current command in `README.md`; it will use new market data and cannot reproduce the original ticks.

| Run | Date | Duration seconds | Ticks / audit / closed trades | Net USD |
| --- | --- | ---: | --- | ---: |
| v1 | 2026-11-27 | 901.9 | 448 / 461 / 3 | -11.67 |
| v2 | 2026-11-27 | 901.955 | 429 / 457 / 6 | -21.09 |
| v3 | 2026-11-27 | 900.545 | 451 / 470 / 4 | -12.76 |
| v4 | 2026-11-27 | 1801.6 | 781 / 840 / 14 | -51.94 |
| v5 | 2026-11-28 | 900.098 | 450 / 460 / 2 | -7.9985 |
| v6 | 2026-11-28 | 901.174 | 449 / 455 / 1 | -3.2002 |
| v7 | 2026-11-28 | 900.08 | 450 / 456 / 1 | -3.9055 |
| v8 | 2026-11-28 | 900.611 | 451 / 474 / 5 | -10.08 |

The report associates v4–v8 with frozen cores `v0.2.0`–`v0.2.4`; v1–v3 preceded the freeze. `reports/live_paper_summary.json` contains v8; `docs/audit_runs/INDEX.md` indexes later runs. Fees, depth fills and funding models varied. Reconciliation does not prove exchange truth, realistic fills, settlement, liquidation protection, profitability or recovery. An unkeyed chain cannot detect truncation without a retained expected head. Blockers: `docs/PRODUCTION_READINESS_PLAN.md`.
