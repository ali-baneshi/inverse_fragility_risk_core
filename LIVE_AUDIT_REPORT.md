# Historical Live Public-API Audit

This is an index of historical observations, not a current specification or a
production-readiness claim. The full, unchanged report, including its dated
defect tables, commands, historical assumptions, forensic heads, and artifact
hashes, is preserved in Git: `git show 792c1c9:LIVE_AUDIT_REPORT.md`. The
index in `docs/06_IMPLEMENTATION_LOG.md` links the archived chronological
implementation record. Section numbers in that record refer to the archived
report, not this index.

## Verified in Code / Evidence

These are the observations recorded at the time, not independent re-runs of
old code. All used public Hyperliquid market data and simulated orders; no
private keys or authenticated orders were used. Raw v1–v8 logs were purged
after the historical reports were prepared, so they cannot now be checked
against the retained summaries. Dates below are local Asia/Tehran dates.

| Run | Date | Recorded duration | Ticks / audit events | Closed trades | Reported net PnL |
| --- | --- | ---: | ---: | ---: | ---: |
| v1 | 2026-11-27 | 901.9 s | 448 / 461 | 3 | -$11.67 |
| v2 | 2026-11-27 | 901.955 s | 429 / 457 | 6 | -$21.09 |
| v3 | 2026-11-27 | 900.545 s | 451 / 470 | 4 | -$12.76 |
| v4 | 2026-11-27 | 1,801.6 s | 781 / 840 | 14 | -$51.94 |
| v5 | 2026-11-28 | 900.098 s | 450 / 460 | 2 | -$7.9985 |
| v6 | 2026-11-28 | 901.174 s | 449 / 455 | 1 | -$3.2002 |
| v7 | 2026-11-28 | 900.08 s | 450 / 456 | 1 | -$3.9055 |
| v8 | 2026-11-28 | 900.611 s | 451 / 474 | 5 | -$10.08 |

The historical report associates v4–v8 respectively with frozen cores
`v0.2.0`–`v0.2.4`; v1–v3 preceded the v0.2.0 freeze. The v8 compact results
are in `reports/live_paper_summary.json`. Research results are in
`reports/path_a_summary.json` and `docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`.
Observations through 0011 are indexed in `docs/audit_runs/INDEX.md`; later raw
artifacts are local and git-ignored. `docs/PRODUCTION_READINESS_PLAN.md`
records current blockers and verification status.

## Modeling Assumptions

The historical sessions exercised a short momentum probe against a simulated
broker. Their fees, displayed-depth execution and funding assumptions varied
with the version; consult the archived report for the particular run. Broker
and risk-core agreement is internal model reconciliation, not exchange truth.

## Out of Scope / Not Guaranteed

These small, historical samples establish neither a profitable strategy nor
realistic venue fills, exchange settlement, liquidation protection, continuous
operation, or restart safety. An unkeyed hash chain detects changes to retained
records but cannot detect a valid truncated prefix without an independently
retained expected head. The current runner remains subject to the limitations
and open milestones in `docs/PRODUCTION_READINESS_PLAN.md`.
