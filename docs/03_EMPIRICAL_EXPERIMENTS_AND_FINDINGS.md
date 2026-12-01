# 03 — Empirical Experiments & Simulation Findings

Historical results do not prove readiness or future performance and are not automatically reproduced with changed code/data. Harnesses for Experiments 1, 2 and 4–10 and some raw data are absent; tests cover selected claims. Current limitations: `docs/PRODUCTION_READINESS_PLAN.md`. Prior text: `git show 4afa9b6:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`.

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
