# Recurring Audit Runs

## Pre-release verification

On 2026-12-01, a public Hyperliquid-data paper run on the pre-release working
tree ran for 1,860.181 seconds (09:56:02–10:27:02 UTC), with no real orders or
private keys. It recorded 930 ticks, eight completed simulated trades, 981 audit
events, and 1,087 successful public-data requests, with zero reported retries,
faults, or accounting discrepancies. Book-request latency was 406.0775 ms
median, 602.04155 ms p95, and 823.127 ms maximum. Initialized, peak and last
sampled RSS were 36,596, 37,404 and 37,404 KiB; the monitor's 24 KiB
pre-initialization sample is not a meaningful process baseline. This finite
observation is not a proof of bounded memory for arbitrary runs.

The final state was flat, with zero reservations and no fault. The audit chain
verified, its head matched the checkpoint, and its state hash matched the
canonical checkpoint content. The UTC-hour boundary was crossed while flat;
exchange/local clock skew and exposed-boundary behavior are covered by the
deterministic paper tests. An earlier run stopped safely at 10:00 UTC with an
open position and `FUNDING_SETTLEMENT_UNRESOLVED`; its chain verified, but it
was not a clean-shutdown soak. The final run's ignored artifacts are under
`artifacts/soak_release_final_v2/`; `RELEASE_AUDIT.md` records further details
and limitations. A hash chain alone is not authenticated or externally anchored.

The local operational harness runs with `python3 -m research.soak_release --output artifacts/soak_release_check`; it drives a loopback mock feed, the HTTP sidecar and paper session. Its output directory is ignored. A short `--smoke` invocation checks the harness only and is not a 30-minute soak. Record completed-run duration, counts, memory and forensic results from the run artifacts before making a release claim.

Runs 0002–0011 were 2026-11-30 UTC public-data simulations, not proof of execution, profitability or recovery. Artifacts are local and git-ignored. All ended flat with zero reported cash gap; 0004–0011 exited 0, 0003's exit was not independently captured, and 0002's was not stated.

| Run | 0002 | 0003 | 0004 | 0005 | 0006 | 0007 | 0008 | 0009 | 0010 | 0011 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Net USD | -18.48464515 | -20.82637808 | -21.56586701 | -18.06615475 | -15.16617257 | -24.07077829 | -30.78201130 | -15.61708203 | -14.43465608 | -11.01302005 |

Earlier assumptions differ: 0002 mixed pre/post-fill ticks; 0003–0004 exceeded later-observed precision, not proof of an earlier rule; 0004's funding credit was modeled, not verified. The `partial_exit_fills` count in 0005–0007 included all exits. Run 0007 injected no I/O fault; these runs do not establish restart recovery. Old 0011 audit/checkpoint copies produced `AUDIT_STATE_CONTENT_UNBOUND` on a newer sidecar.

For complete run identities, timestamps, counts, PnL, fees, caveats and later evidence: `git show ee186de:docs/audit_runs/INDEX.md`. Original filenames, commits, findings and heads: `git show 0435293:docs/audit_runs/INDEX.md`; original reports: `git show 6657109:docs/audit_runs/<filename>`. Later observations: `docs/PRODUCTION_READINESS_PLAN.md`.
