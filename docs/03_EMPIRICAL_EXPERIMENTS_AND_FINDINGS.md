# 03 — Empirical Experiments & Simulation Findings

These historical results are not proof of current readiness or future market behavior. `pipeline_demo.py`, `hyperliquid_paper.py`, and `research/strategy_research.py` can run analogous experiments, but changed code and data do not automatically reproduce them. Monte Carlo harnesses for Experiments 1, 2 and 4–10 and some raw data are absent. Tests cover selected paths, not every claim. See `docs/PRODUCTION_READINESS_PLAN.md` and `docs/audit_runs/` for current limitations and observations.

---

## Experiments 1–2 — Historical Floor and Bulkhead Studies

Historical unretained simulations compared floor, Canary and bulkhead models. In 200 reported runs, floor and Canary median wealth was $16,244 and $13,087 after edge death, versus $9,371 and $19,081 after a 35% shock. A modeled venue-loss scenario ended at $0 without and $18,253 with bulkheads. These results do not establish venue isolation or survival. Original tables and assumptions: `git show 4d11ea2:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`.

---

## Experiment 3 — Synthetic `X-Ray -> RiskCore` Replay

**Verified in code:** `pipeline_demo.py` generates 250 synthetic in-sample returns and 100 separately seeded 250-return out-of-sample paths per case. It derives `RiskConfig` using a 25% ruin boundary and models long-only trades without exchange orders. Only the preceding completed return reaches the next snapshot. Trend includes a volatility spike and 3% entry-slippage shock; tail-bomb losses occur randomly with 4% probability per step.

One observed `python3 pipeline_demo.py` run at `0e12ecb` produced:

| Synthetic case | X-Ray decision | Raw `1.0x` (median final / median max drawdown) | Protected (median final / median max drawdown) |
| :--- | :--- | :---: | :---: |
| Honest trend | `DEPLOY_ACTIVE` (`min_s_price≈6.91617`, `vol_floor≈5.8%`) | `$134,729` / `38.1%` | `$72,204` (`p10=$25,013`) / `29.7%` |
| Tail bomb | `BLOCKED_PRE_FLIGHT` (`DANGEROUS`) | `$2,378` (`p10=$398`) / `89.3%` | `$10,000` / `0.0%` |
| Negative-drift scalper | `DEPLOY_COLD_START_CANARY` (`0.15x` / 5% Canary) | `$5,954` / `44.5%` | `$9,744` / `2.9%` |

**Modeling assumption:** The synthetic protected replay uses the supplied returns and a one-step 3% entry-slippage shock; completed-trade return divides net PnL by actual entry notional. It has no live feed, venue execution, funding, margin, liquidation, or crash recovery. The demonstration explicitly uses `max_s_struct=0.90`; the configuration default is `0.30`, not a validated safety recommendation.

**Out of scope / not guaranteed:** Simulations do not demonstrate a real edge or expected live loss. Earlier protected-trend values `$27,872`, `$64,578`, and `$72,187` used different inputs or implementations.

---

## Experiments 4–10 — Historical Synthetic Design Studies

These reported simulations used harnesses and raw data that are no longer retained; none establishes live behavior. Full original assumptions, tables and figures are preserved at `git show 4d11ea2:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`.

- Pairing reduced modeled drawdown, but blind rebalancing into a dead strategy reduced terminal wealth. Virtual sleeves cannot isolate custody or shared faults.
- A 45%-win-rate adverse-selection model assumed 55% maker fills for winners and 98% for losers; those execution assumptions were not validated.
- Removing three top trades moved reported holdout mean from +15.07% to −12.96%; parameter sensitivity and multiple testing mattered.
- Assumed sweep, stress-multiplier and AMM-auction benefits do not prove custody protection, stress performance, or executable LP alpha.
- A flash-crash table labeled a change from $1,000 to $1,050 as −21%; −21% would instead produce $790. The missing data cannot resolve the discrepancy.

## Experiments 11–13 — Historical Public-Data Sessions

The 2026-11-27 v1–v3 sessions simulated orders with 5-bps-per-side fees. Their durations and reported outcomes are indexed in `LIVE_AUDIT_REPORT.md`; raw logs were purged, so depth, slippage and reconciliation cannot be independently reconstructed. Historical tables and commands are in `git show ae47806:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`; the old `--clean` command must not be used on evidence to preserve.

## Experiment 14 — Historical Path A Real-Data Study

`reports/path_a_summary.json` is a historical compact result, not automatically refreshed; absent raw inputs prevent independent reconstruction. Methodology, parameter tables, split dates, outputs and hashes are at `git show 4d11ea2:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`. Current code is not frozen; see `research/README.md` for commands and destructive-cleanup boundaries.

The study used BTC, ETH and SOL, chronological 70/30 splits, 18 in-sample trials, 2,001 daily trend candles including zero-volume backfill, and funding data from 2023-06-08. It assumed taker fees, slippage and a carry exit basis shock, but not margin, liquidation or actual spot-perpetual basis.

Every trend candidate failed an in-sample outlier-removal gate. Six carry cells passed the modeled gates; 19.5% entry / 5.0% exit was selected on in-sample mean. At an assumed 100-bps basis shock its mean without the top three trades fell to −8.7 bps. The in-sample-derived plan did not use holdout diagnostics. The trend diagnostic had nine holdout trades and −13.88% raw return, versus −3.41% for its historical protected replay. Carry had zero holdout trades in 381 days; the historical shared-window replay returned +0.59% trend and 0.00% carry. These modeled results do not establish deployable edge, venue settlement, or current behavior.

## Experiments 15–18 — Historical Public-Data Sessions

The 2026-11-28 v5–v8 sessions are indexed in `LIVE_AUDIT_REPORT.md`; raw logs were purged and no real orders were placed. The v8 `reports/live_paper_summary.json` reports 5 round trips (3 `MAX_HOLD`, 1 `MOMENTUM_FLIP`, 1 `END_OF_RUN` close), one win and net −$10.08; its `partial_exit_fills` counted all exit fills. Detailed historical metrics, commands and truncated hashes are in `git show ae47806:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`. They cannot prove profitability, venue settlement, depth, tail resilience or restart safety; the old `--clean` command deletes evidence.
