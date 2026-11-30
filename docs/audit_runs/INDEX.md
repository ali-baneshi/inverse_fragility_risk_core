# Recurring Audit Runs

Runs 0002–0011 were 2026-11-30 UTC public-data simulations, not proof of execution, profitability or recovery. Artifacts are local and git-ignored. All ended flat with zero reported cash gap; 0004–0011 exited 0, 0003's exit was not independently captured, and 0002's was not stated.

| Run | 0002 | 0003 | 0004 | 0005 | 0006 | 0007 | 0008 | 0009 | 0010 | 0011 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Net USD | -18.48464515 | -20.82637808 | -21.56586701 | -18.06615475 | -15.16617257 | -24.07077829 | -30.78201130 | -15.61708203 | -14.43465608 | -11.01302005 |

Earlier assumptions differ: 0002 mixed pre/post-fill ticks; 0003–0004 exceeded later-observed precision, not proof of an earlier rule; 0004's funding credit was modeled, not verified. The `partial_exit_fills` count in 0005–0007 included all exits. Run 0007 injected no I/O fault; these runs do not establish restart recovery. Old 0011 audit/checkpoint copies produced `AUDIT_STATE_CONTENT_UNBOUND` on a newer sidecar.

For complete run identities, timestamps, counts, PnL, fees, caveats and later evidence: `git show ee186de:docs/audit_runs/INDEX.md`. Original filenames, commits, findings and heads: `git show 0435293:docs/audit_runs/INDEX.md`; original reports: `git show 6657109:docs/audit_runs/<filename>`. Later observations: `docs/PRODUCTION_READINESS_PLAN.md`.
