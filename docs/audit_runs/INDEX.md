# Recurring Audit Runs

| Run ID | Date | Title / Slug | Area | Status | Commit Subject |
| --- | --- | --- | --- | --- | --- |
| 0001 | 2026-11-29 | canonical-volatility-identity | Risk sizing and persistence | Fixed; existing hygiene failure recorded in report | `fix(risk): canonicalize volatility asset identity` |
| 0002 | 2026-11-30 | 30-minute-live-baseline | Public feed, accounting, and telemetry | Baseline reviewed; post-fill telemetry fixed, readiness blockers remain | `fix(paper): snapshot account after simulated fills` |
| 0003 | 2026-11-30 | 30-minute-post-fix-observation | Public feed, stress, accounting, and telemetry | Reviewed; exchange size precision and readiness blockers remain | `fix(paper): exclude rejected books from stress history` |
| 0004 | 2026-11-30 | 30-minute-feed-and-funding-observation | Public feed, funding, accounting, and telemetry | Reviewed; quantity precision and readiness blockers remain | `fix(paper): fail sessions on sustained or terminal feed outages` |
| 0005 | 2026-11-30 | 30-minute-precision-observation | Public feed, precision, accounting, and telemetry | Reviewed; misleading exit-count telemetry fixed, readiness blockers remain | `fix(paper): enforce observed instrument size precision` |
| 0006 | 2026-11-30 | 30-minute-signal-aware-observation | Public feed, accounting, and telemetry | Reviewed; no signal sent, readiness blockers remain | `fix(paper): request orderly shutdown on termination signals` |
| 0007 | 2026-11-30 | 30-minute-io-latch-observation | Public feed, sidecar writes, and accounting | Reviewed; no I/O failure injected, readiness blockers remain | `fix(sidecar): latch ambiguous audit and checkpoint failures` |
| 0008 | 2026-11-30 | 30-minute-exit-count-observation | Public feed, fill telemetry, and accounting | Reviewed; single-fill exit counts match, readiness blockers remain | `fix(lifecycle): release simulation and test resources` |
| 0009 | 2026-11-30 | 30-minute-risk-arithmetic-observation | Public feed, risk sizing, and accounting | Reviewed; no funding exposure or restart, readiness blockers remain | `fix(risk): reject nonfinite price-risk calculations` |
| 0010 | 2026-11-30 | 30-minute-survival-boundary-observation | Public feed, risk sizing, and accounting | Reviewed; no partial fills or restart, readiness blockers remain | `fix(risk): verify unrounded survival before reservation` |
| 0011 | 2026-11-30 | 30-minute-book-integrity-observation | Public feed, book parsing, and accounting | Reviewed; old unbound checkpoint halts under current integrity rules, readiness blockers remain | `fix(paper): reject ambiguous public order book depth` |

Earlier subsequent local observation: `artifacts/readiness-evidence-DsiMdtE3`,
runtime `3a2609e9a01cfc3a3be00104d8b9472f6dad729c`, 2026-11-30
11:50:53.861418–12:20:54.748482 UTC; 901 ticks, 12 trades, net
−$27.95330038, final flat and internally reconciled. Raw data and `analysis.md`
are git-ignored, not portable evidence. SHA-256: audit
`1c10803a50df4cfa3074c5a2ba8568c7cc2e322a194d83acf5ba49bc9159d7f6`, ticks
`83cd28e9a05a2a57ee2d844110130701c45e4b4fd45da250daf665873676fdf1`, summary
`3cf7d3d76b39370dcd7bccbbfbba6d62c68a00917a5fa6a6e896304312935d79`.
Depth sizes were not retained; funding used pre-boundary inputs. No crash,
partial fill, restart, or real order was observed.

The later completed `artifacts/readiness-review-W2ZPmy3t` observation and failed
`artifacts/readiness-final-OODOJGBy` startup attempt are summarized separately
in `docs/PRODUCTION_READINESS_PLAN.md`; neither is a post-remediation soak.
