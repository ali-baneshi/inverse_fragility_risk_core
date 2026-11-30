# 03 — Empirical Experiments & Simulation Findings

These historical experiments record selected development observations, not proof of every architectural claim or of present production readiness. Their figures, model choices, and interpretations apply to the described historical code and data, not automatically to the current implementation or future markets.

> **Executable vs. historical.** `pipeline_demo.py`, `hyperliquid_paper.py`, and `research/strategy_research.py` can run analogous experiments, but changed code and market data do not reproduce historical results automatically. The Monte Carlo harnesses behind Experiments 1, 2, and 4–10 are not included. Some historical raw data and logs were purged, limiting independent verification. Tests cover selected invariants and failure paths, not every claim or market condition. Current limitations and subsequent observations are in `docs/PRODUCTION_READINESS_PLAN.md` and `docs/audit_runs/`.

---

## Experiments 1–2 — Historical Floor and Bulkhead Studies

The unretained Monte Carlo harnesses compared floor, Canary, venue-bulkhead and virtual-sleeve models under synthetic edge death, shocks and venue failure. In one reported 200-run experiment, static floor and Canary ended at median $16,244 and $13,087 respectively after edge death; under a 35% shock they ended at $9,371 and $19,081. Another reported venue-loss scenario ended at $0 without and $18,253 with the modeled bulkhead. These are finite historical simulations, not evidence of venue isolation or survival. Complete original tables and assumptions are preserved at `git show 4d11ea2:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`.

---

## Experiment 3 — Synthetic `X-Ray -> RiskCore` Replay

**Verified in code:** `pipeline_demo.py` generates 250 synthetic in-sample returns and 100 separately seeded synthetic out-of-sample paths of 250 returns per case. It derives a `RiskConfig` with a 25% ruin boundary, then models long-only entries and closes without actual exchange orders. Only the preceding completed return is supplied to the next risk snapshot. The trend case has a simulated volatility spike and a 3% entry-slippage shock. Tail-bomb losses occur randomly with 4% probability per step, not exactly twice.

One observed `python3 pipeline_demo.py` run at `0e12ecb` produced:

| Synthetic case | X-Ray decision | Raw `1.0x` (median final / median max drawdown) | Protected (median final / median max drawdown) |
| :--- | :--- | :---: | :---: |
| Honest trend | `DEPLOY_ACTIVE` (`min_s_price≈6.91617`, `vol_floor≈5.8%`) | `$134,729` / `38.1%` | `$72,204` (`p10=$25,013`) / `29.7%` |
| Tail bomb | `BLOCKED_PRE_FLIGHT` (`DANGEROUS`) | `$2,378` (`p10=$398`) / `89.3%` | `$10,000` / `0.0%` |
| Negative-drift scalper | `DEPLOY_COLD_START_CANARY` (`0.15x` / 5% Canary) | `$5,954` / `44.5%` | `$9,744` / `2.9%` |

**Modeling assumption:** The synthetic protected replay uses the supplied returns and a one-step 3% entry-slippage shock; completed-trade return divides net PnL by actual entry notional. It has no live feed, venue execution, funding, margin, liquidation, or crash recovery. The demonstration explicitly uses `max_s_struct=0.90`; the configuration default is `0.30`, not a validated safety recommendation.

**Out of scope / not guaranteed:** These simulated outcomes do not demonstrate a real strategy edge or expected live loss. Earlier revisions reported `$27,872`, `$64,578`, and `$72,187` for protected trend; their inputs or implementation differed.

---

## Experiments 4–10 — Historical Synthetic Design Studies

The original harnesses and raw data are not retained. All following results are reported historical model outputs, not live or current-code guarantees. Full assumptions and tables are preserved at `git show 4d11ea2:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`.

- **4 — Pairing and rebalance:** In assumed regimes, pairing reduced reported drawdown; blind rebalancing into a dead strategy reduced terminal wealth versus no rebalancing. Current virtual sleeves do not isolate custody or shared faults.
- **5 — Adverse selection:** The synthetic 45% win-rate model assumed maker fills on 55% of winners and 98% of losers. In its swing scenario, median terminal wealth was $30,099 for the taker model versus $1,804 for the maker model. Neither fill assumption is validated against real execution.
- **6 — Holdout fragility:** Removing three top trades changed the reported holdout mean from +15.07% to −12.96%; parameter sensitivity and multiple testing were material.
- **7 — Sweeps:** With assumed 15% annual wipeout risk, median modeled wealth was $0 without sweeping versus $29,839 with a 50% sweep. The core records external transfers but cannot execute or protect custody.
- **8 — Stress multiplier:** Under assumed 50% false alarms, the reported model improved p10 wealth from $11,947 to $12,355 and reduced median maximum drawdown from 20.4% to 18.7%; the missing harness prevents verifying attribution.
- **9 — AMM LVR:** A synthetic constant-product model reported −2.1% LP alpha with a fixed low fee and +3.7% with an assumed 75% auction rebate. This is not evidence of an executable strategy.
- **10 — Lending:** A historical flash-crash table inconsistently labeled a change from $1,000 to $1,050 as −21%; −21% would instead yield $790. The absent data and harness prevent resolving the discrepancy, so its claimed liquidation outcomes remain unverified.

---

## Experiments 11–13 — Historical Public-Data Paper Sessions

The 2026-11-27 v1–v3 public-data sessions used simulated orders and a 5-bps-per-side fee assumption. The reported outcomes and durations are indexed in `LIVE_AUDIT_REPORT.md`; no private orders were placed. Raw logs were purged. Reported depth counts, VWAP, slippage, and reconciliation cannot now be independently reconstructed from those records.

The historical detailed tables and commands remain in `git show ae47806:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`. They are historical claims, not a current specification; purported committed depth telemetry is not retained, and the old `--clean` command must not be used on evidence to preserve.

---

## Experiment 14 — Historical Path A Real-Data Study

**Verified in retained evidence:** `reports/path_a_summary.json` is the compact historical result, not an automatically updated report. Historical raw market inputs are absent, so its numbers cannot be independently reconstructed from a fresh fetch. The full methodology, parameter tables, split dates, stage outputs and historical hashes are preserved at `git show 4d11ea2:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`. The current harness uses the checked-out core, not a frozen version; see `research/README.md` for commands and destructive-cleanup boundaries.

The recorded study used public BTC, ETH and SOL data, with chronological 70/30 splits and 18 in-sample trials. Trend used 2,001 daily candles per coin, including zero-volume pre-Hyperliquid backfill; carry used complete funding days beginning 2023-06-08. The model assumed taker fees and slippage on each leg, plus an exit basis shock for carry. Margin, liquidation and actual spot-perpetual basis were not modeled.

**Reported in-sample results:** Every trend candidate failed the outlier-removal gate. Six carry cells passed the modeled gates; 19.5% entry / 5.0% exit was selected on in-sample mean. At an assumed 100-bps basis shock its mean without the top three trades fell to −8.7 bps. The IS-derived plan was independent of the holdout diagnostic.

**Reported holdout results:** The diagnostic trend had nine trades and −13.88% raw return; its historical protected replay returned −3.41%, despite failing the IS gates. The selected carry candidate had zero holdout trades in 381 days, so it supplied no out-of-sample trade evidence. The historical shared-window dual-sleeve replay was effectively trend-only: trend returned +0.59%, carry 0.00%. These are modeled outcomes against the historical `v0.2.4` core and cannot establish a deployable edge.

**Out of scope / not guaranteed:** Historical chain verification and simulated accounting are not venue execution or settlement. A single split, absent inputs, trial selection, fees and simplifying assumptions limit interpretation; fresh data and current code will not reproduce the old result automatically.

---

## Experiments 15–18 — Historical Public-Data Paper Sessions

The 2026-11-28 v5–v8 sessions and recorded outcomes are indexed in `LIVE_AUDIT_REPORT.md`. Their public-data paper fills did not place real orders; raw logs were purged. The v8 compact summary remains at `reports/live_paper_summary.json`: it reports 5 round trips (3 `MAX_HOLD`, 1 `MOMENTUM_FLIP`, 1 `END_OF_RUN` close), one win, and net −$10.08. Its old `partial_exit_fills` count included all exit fills.

Detailed historical metrics, commands, truncated hashes, and interpretations remain in `git show ae47806:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`. They describe that code and those data, not current behavior. The old command used `--clean`, which deletes evidence, and the summaries cannot independently establish depth, venue settlement, profitability, tail resilience, or restart safety.
