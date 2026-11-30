# Recurring Audit Runs

Run 0001 remains here. Runs 0002–0011 were 2026-11-30 UTC public-data simulations, not proof of execution, profitability or recovery; raw artifacts are local and git-ignored. Full filenames, commits, findings and heads: `git show 0435293:docs/audit_runs/INDEX.md`; original reports: `git show 6657109:docs/audit_runs/<filename>`.

Artifacts are relative to `artifacts/`. All ended flat with zero reported cash gap. Exit 0: 0004–0011; 0003's exit was not independently captured; 0002's is not stated here.

| Run | Source | UTC start–end | Artifact | Ticks / audit / trades | Net USD |
| --- | --- | --- | --- | --- | ---: |
| 0002 | `afa9ecd` | 05:16:46–05:46:46 | `readiness-baseline-HxRAWU` | 900 / 930 / 7 | -18.48464515 |
| 0003 | `e3273d4` | 06:06:20–06:36:21 | `readiness-candidate-8kYgVW` | 901 / 939 / 6 | -20.82637808 |
| 0004 | `631d90b` | 07:47:59–08:18:00 | `readiness-review-BWucu6Pd` | 901 / 964 / 10 | -21.56586701 |
| 0005 | `d6d2cfa` | 08:39:03–09:09:04 | `readiness-final-jBmnifRH` | 901 / 945 / 7 | -18.06615475 |
| 0006 | `d9dea4a` | 08:51:06–09:21:07 | `readiness-signal-2soKB0CN` | 901 / 957 / 9 | -15.16617257 |
| 0007 | `3a74324` | 09:09:38–09:39:39 | `readiness-io-l2m1YlFf` | 901 / 951 / 8 | -24.07077829 |
| 0008 | `aaa9abe` | 09:24:47–09:54:47 | `readiness-finalfix-MRZtyoVj` | 900 / 950 / 8 | -30.78201130 |
| 0009 | `9a626af` | 09:43:27–10:13:28 | `readiness-riskfix-xTL6KHAj` | 901 / 951 / 8 | -15.61708203 |
| 0010 | `8443bd7` | 09:55:12–10:25:13 | `readiness-current-M3OBMXoy` | 901 / 957 / 9 | -14.43465608 |
| 0011 | `6e299fb` | 10:07:26–10:37:27 | `readiness-bookfix-ZaUseeQl` | 898 / 930 / 5 | -11.01302005 |

Boundaries: 0002 had 14 mixed pre/post-fill ticks and no funding boundary, partial fill, disconnect or restart observed. 0003 had stress above one on 18 ticks; 0003–0004 exceeded later-observed precision, not proof of an earlier venue rule. The 0004 exposed-boundary $0.01695047 funding credit was modeled, not verified. 0005–0006 followed observed five-decimal precision; 0005–0007's `partial_exit_fills` counted all exits. 0006 had no signal or partial fill; 0007 injected no I/O fault or partial fill. 0008–0011 exits were single fills. Funding boundaries were flat in 0005–0006 and 0009–0010; none occurred in 0008 or 0011. Old 0011 audit/checkpoint copies produced `AUDIT_STATE_CONTENT_UNBOUND` on a newer sidecar.

For 0008–0011 respectively, gross PnL was -$6.81416000, +$8.36105000, +$12.56110000, +$3.98546000; fees $23.96785132, $23.97813201, $26.99575607, $14.99848005. Original audit heads remain in Git.

Later `artifacts/readiness-evidence-DsiMdtE3`, source `3a2609e9a01cfc3a3be00104d8b9472f6dad729c`, 11:50:53.861418–12:20:54.748482 UTC: 901 ticks, 12 trades, net -$27.95330038, flat and internally reconciled. Raw data and `analysis.md` are git-ignored. Depth was not retained; funding used pre-boundary inputs. No crash, partial fill, restart or real order was observed. Git retains artifact hashes. Later observations and failed startup are in `docs/PRODUCTION_READINESS_PLAN.md`; none is a post-remediation soak.
