# 03 — Empirical Experiments & Simulation Findings

## Current evidence — December 21, 2026

**Decision: no strategy promotion.** The studies answer different questions.
Use the [detailed results](../reports/RESEARCH_UPDATE.md) for assumptions,
effect estimates and artifact digests. The [research guide](../research/README.md)
separates new experiments from verification of existing runs.

| Study | Unit of evidence | What the result supports |
| --- | --- | --- |
| Original synthetic closure | Three registered cases | All plans blocked; a cash outcome cannot establish active protection. |
| Active-risk confirmation | 30 calibration groups × 100 paired 252-day paths | Mean maximum drawdown was lower, but preserved growth was not established. This comparison bypasses preflight. |
| Expanding historical development | Three consecutive 90-day folds | Both strategies were blocked throughout. The reserved period is not independently blind. |
| Two-leg sensitivity | Three diagnostic opportunities, nine scenarios each | Results changed with assumed basis and margin. Repeated scenarios are not new trades. |
| Historical funding coverage | 72 BTC hourly boundaries | Both instruments had active minute bars in the selected buckets; trade times may differ. |
| Live book pairs | Two consecutive boundaries, four sizes each | All modeled quantities fit displayed depth. Costs exceeded 19 bp before funding in every scenario. No fills or credits were observed. |
| Matched timing V1 | Six scheduled hours, three paired durations per hour | Only 4/6 primary pairs were usable (5 required). The 10-minute mean was −0.0693 bp before funding. |
| Matched timing V2 | Six separate hours with request-stage timings | Only 3/6 primary pairs were usable (5 required); the mean was −0.2864 bp before funding. Neither run established collection feasibility. Do not pool them. |
| Matched timing V3 | Six new hours without market context | 6/6 primary pairs qualified; the mean was −0.6635 bp before funding. The run passed collection feasibility, not an economic test. |

### How to read the confirmation

The primary difference is the unscreened kernel minus a fixed fraction
matched on **training**, not evaluation, exposure. Drawdown uses daily marks.
The mean difference was −0.5616 percentage points (95% interval −0.7624
to −0.3190). The mean daily log-growth difference was +0.00000225
(−0.00000493 to +0.00001049). The growth interval includes negative values,
so the joint success criterion was not met. These are differences, not
annualized returns, loss bounds or predictions about a venue.

The bootstrap resampled calibration groups and then paired paths within
groups 10,000 times, using the same sampled indices for both endpoints.
Treating all 3,000 paths as independent calibrations would ignore their shared
training data. More bootstrap draws do not create additional markets. Five
of 30 confirmation calibrations passed the separate deployment screen; that
count does not describe participation by the unscreened kernel.

### What would change the interpretation?

Report exposure, participation and growth alongside losses. For observational
studies distinguish a price change from a fee, an indicative rate from a
settled rate, and a published rate from a credited payment. The matched
control follows the event, so differences can reflect time trends. The
[frozen design](../research/MATCHED_PROTOCOL.md) specifies how to handle
incomplete observations; do not substitute a later window or select the
best duration after inspection.

## Earlier numbered experiments

These records are not automatically reproduced by the current checkout.
Harnesses for Experiments 1, 2 and 4–10 and some raw data are absent.
Tests cover selected claims. Prior text: `git show 4afa9b6:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`.

## Experiments 1–2 — Historical Floor and Bulkhead Studies

Unretained floor, Canary and bulkhead simulations do not establish venue isolation or survival. See archived results and assumptions above.

## Experiment 3 — Synthetic `X-Ray -> RiskCore` Replay

**Verified in code:** `examples/pipeline_demo.py` generates 250 in-sample returns and 100 separately seeded 250-return out-of-sample paths per case. Reproduce the current synthetic replay from the repository root with `python3 -m examples.pipeline_demo`. `RiskConfig` uses a 25% ruin boundary; long-only trades place no orders. Only the preceding completed return reaches the next snapshot. Trend includes a volatility spike and 3% entry-slippage shock; tail-bomb losses have 4% probability per step.

At `0e12ecb`, `python3 pipeline_demo.py` produced an honest-trend `DEPLOY_ACTIVE` decision; protected median final/max drawdown was `$72,204` (`p10=$25,013`) / `29.7%`. Other cases and metrics are in the previous text.

With the current pre-flight gate, the synthetic trend is blocked and the no-trade protected result is `$10,000` (`p10=$10,000`) / `0.0%`; this describes the synthetic replay, not a trading result.

**Modeling assumption:** The protected replay uses supplied returns and a one-step 3% entry-slippage shock; trade return is net PnL divided by actual entry notional. It lacks live feed, venue execution, funding, margin, liquidation and crash recovery. The demo uses `max_s_struct=0.90`; the default `0.30` is not a validated safety recommendation.

**Out of scope / not guaranteed:** Simulations cannot establish a real edge or expected live loss. Earlier protected-trend values used different inputs or implementations.

## Experiments 4–10 — Historical Synthetic Studies

Unretained pairing, adverse-selection, holdout, sweep, stress, AMM and lending studies: `git show 4d11ea2:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`. Virtual sleeves do not isolate custody; maker fills are unvalidated. Holdout was sensitive to three trades; a flash-crash table incorrectly labeled $1,000 to $1,050 as −21% (which would yield $790).

## Experiments 11–13 — Historical Public-Data Sessions

2026-11-27 v1–v3 simulated 5-bps-per-side fees. Logs were removed from the current tree but remain in Git at `8ef1d59`. Results: `LIVE_AUDIT_REPORT.md`; old tables and commands: `git show ae47806:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`. The old `--clean` deletes evidence.

## Experiment 14 — Historical Path A Study

`reports/path_a_summary.json` is historical; inputs are absent, the core is not frozen, and no deployable edge is established. See `research/README.md`.

## Experiments 15–18 — Historical Public-Data Sessions

2026-11-28 v5–v8 are indexed in `LIVE_AUDIT_REPORT.md`; raw logs are not tracked in the current tree. V8 `reports/live_paper_summary.json` reports 5 round trips (3 `MAX_HOLD`, 1 `MOMENTUM_FLIP`, 1 `END_OF_RUN` close), one win and net −$10.08; `partial_exit_fills` counted all exits. Metrics, commands and hashes are in the old tables above. Execution realism, profitability and recovery are unproven.
