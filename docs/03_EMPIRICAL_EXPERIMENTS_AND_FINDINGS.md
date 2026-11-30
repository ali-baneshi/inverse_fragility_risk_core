# 03 — Empirical Experiments & Simulation Findings

These historical experiments record selected development observations, not proof of every architectural claim or of present production readiness. Their figures, model choices, and interpretations apply to the described historical code and data, not automatically to the current implementation or future markets.

> **Executable vs. historical.** `pipeline_demo.py`, `hyperliquid_paper.py`, and `research/strategy_research.py` can run analogous experiments, but changed code and market data do not reproduce historical results automatically. The Monte Carlo harnesses behind Experiments 1, 2, and 4–10 are not included. Some historical raw data and logs were purged, limiting independent verification. Tests cover selected invariants and failure paths, not every claim or market condition. Current limitations and subsequent observations are in `docs/PRODUCTION_READINESS_PLAN.md` and `docs/audit_runs/`.

---

## Experiment 1 — Floor vs. No-Floor vs. Canary Unlock (200 Monte Carlo Runs × 400 Trades)

Starting equity: `$10,000`. Comparing a fair fixed exposure (`0.6x`), `Two-Number No Floor`, `Two-Number Static Floor (80%)`, and `Two-Number + Time/Return-Gated Canary Unlock` (5% micro-size, unlock after ≥15 trades & `+12%` raw return).

| Scenario | Metric | Fixed `0.6x` | No Floor | Static Floor | Floor + Canary Unlock |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Healthy Trend** | Median Final / MaxDD | `$91,332` / `43.1%` | `$31,222` / `21.3%` | `$34,383` / `24.7%` | `$34,383` / `24.7%` |
| **Edge Death (dies @ t=120)** | Median Final / MaxDD | `$2,844` / `89.1%` | `$3,890` / `80.4%` | `$16,244` / `35.5%` | `$13,087` / `47.5%` |
| **-35% Crash + Vol Storm** | Median Final / MaxDD | `$19,105` / `42.6%` | `$19,573` / `32.9%` | `$9,371` / `31.9%` *(Cash-Locked!)* | `$19,081` / `33.8%` |
| **Severe Early DD -> Recovery** | Median Final / MaxDD | `$65,558` / `53.5%` | `$62,380` / `46.5%` | `$115,087` / `22.5%` | `$213,285` / `24.1%` |
| **Pure Noise (Zero Edge)** | Median Final / MaxDD | — | `$6,505` / `51.2%` | `$8,164` / `25.4%` | `$7,524` / `36.1%` |

*(Leveraged `2.0x` naive baseline suffered `90.8%–100%` median MaxDD across all scenarios and collapsed to `$33` on Edge Death.)*

**Key Findings:**
1. Without a `Floor`, even volatility-normalized sizing drops `-80.4%` when an edge permanently dies.
2. A static `Floor` saves you from Edge Death (`$16.2k`) but triggers **Cash-Lock** after a single `-35%` shock (`$9.4k`).
3. Adding **Canary Unlock** broke Cash-Lock (`$19.1k` recovery after `-35%` crash, `$213k` after early DD) while preserving zero interference on healthy trends (`$34.4k`, identical to static floor) and staying profitable through Edge Death (`$13.1k`).
4. Honest cost revealed: **False Unlocks** on dead/zero-edge strategies cause modest extra drag vs. a permanently locked floor (`$13.1k` vs `$16.2k`).

---

## Experiment 2 — Crypto Torture Tests (200 Runs Each, Start `$10,000`)

| Torture Test | Fragile / Shared Baseline | Hardened Isolated Model | Takeaway |
| :--- | :--- | :--- | :--- |
| **1. Short-Vol Tail Bomb** (97.5% `+1.5%`, 2.5% `-45%`) | `2x` naive: `$6` final, `85.5%` ruin (`<$1k`) | `vol_floor=4%`: `$11,874` final, **`0.0%` ruin** *(still `60.8%` med DD)* | In this finite historical simulation, the modeled floor and exposure reduced measured ruin; they do not guarantee survival. |
| **2. FTX Exchange Collapse** (100% loss on Venue A @ t=150) | Single venue (`100%`): **`$0`** (`100%` DD) | Bulkhead (`30%` max/venue): **`$18,253`** (`38.6%` DD) | In this historical model, the bulkhead reduced the loss from one venue's collapse. |
| **3. Multi-Strategy** (A Healthy, B Dies @ t=50) | Shared single Floor: `$10,107` (`32.6%` DD) | **Isolated Per-Strategy Floors:** **`$48,335`** (`20.6%` DD) | The historical model treated the sleeves independently; current virtual sleeves share global risk and fault gates and do not isolate venue custody. |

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

## Experiment 4 — Convex + Concave Pairing, Whipsaw Hell & The Blind Rebalance Trap

### 4A. Four-Regime Market Pairing (150 Runs × 400 Days: Chop -> Bull -> `-32%` Crash -> Recovery)
- **Concave Only (Funding Carry / Range):** `$31,117` median | `$24,583` p10 | `20.8%` MaxDD | `10.03x` Return/DD
- **Convex Only (Trend Following):** `$39,825` median | `$18,151` p10 | `19.8%` MaxDD | `14.94x` Return/DD
- **Paired Isolated Sleeves (50% Concave + 50% Convex):** **`$37,988` median | `$25,451` p10 | `10.8%` MaxDD | `25.83x` Return/DD**

Pairing heterogeneous forced-flow edges cut drawdown nearly in half and raised worst-10% outcomes above *both* standalone strategies.

### 4B. Violent High-Vol Whipsaw Hell (Both Convex & Concave Bleed Simultaneously, 250 Days)
- **Raw 50/50 (No RiskCore):** `$3,459` median (`$1,610` p10) | `73.1%` MaxDD
- **Isolated `RiskCore` Sleeves:** **`$8,208` median** (`$7,525` p10) | **`22.3%` MaxDD**

### 4C. The Blind Rebalance Trap (100 Runs × 400 Days; Strategy A Healthy, Strategy B Dies @ t=60)
- **Blind Monthly 50/50 Rebalance:** `$31,331` median (`$20,188` p10, `13.9%` DD) — *repeatedly drains winner profits into the dead strategy!*
- **Healthy-Only Rebalance (skip if Canary):** `$39,066` median (`$22,182` p10, `15.3%` DD)
- **No Rebalance (Pure Isolated Sleeves):** **`$53,174` median** (`$24,066` p10, `17.3%` DD)

**Key Finding:** Classical Shannon-Demon rebalancing assumes both sleeves stay alive and mean-reverting. Under strategy mortality, blind rebalancing feeds weeds by cutting flowers.

---

## Experiment 5 — Adverse Selection: Limit (Maker) vs. Market (Taker) Orders (200 Runs × 500 Trades)

The reported synthetic edge had a 45% win rate; simulated `Market` pays `0.16%` round-trip (`100%` fill), while simulated `Limit` pays `0.02%` (`8×` cheaper) with assumed fill rates of `55%` on winners and `98%` on losers. These fill assumptions have not been validated against live execution.

| Horizon | Simulated 0 Friction | Simulated `Market` (Taker `0.16%`) | Simulated `Limit` (Maker `0.02%` + Assumed Selection) |
| :--- | :---: | :---: | :---: |
| **Fast Scalp (~0.4% avg move)** | `$11,513` | `$7,717` *(killed by fees)* | `$8,454` *(killed by adverse selection)* |
| **Swing (~4.8% avg move)** | `$44,864` | **`$30,099`** | **`$1,804`** *(-82% loss!)* |

**Key Finding:** Trying to save `0.14%` in fees via passive Limit orders destroyed a `+200%` winning swing strategy into an `-82%` loss by filtering out winners and keeping losers.

---

## Experiment 6 — 70/30 Holdout Vault, Parameter Plateau & Top-3 Outlier Removal

On a 1,500-day synthetic multi-regime crypto series, a 120-trial indicator search produced a seductive needle peak: **`+8.71%`/trade** in-sample and **`+15.07%`/trade** even on the locked 30% Holdout Vault!
- **Parameter Plateau (+30% shift):** Dropped sharply from `+8.71%` to `+2.71%`.
- **Top-3 Trade Removal:** Stripping just the top 3 trades flipped Holdout mean from **`+15.07%`** to **`-12.96%`**.
- **X-Ray Audit:** Caught `t = 0.67 < noise_bar = 4.09` (for 120 trials) and `75%` ruin odds at `1.0x`, locking deployment to micro-size. This led directly to adding `LUCKY_OUTLIER_DEPENDENT` (`mean_without_top3`) into `xray.py`.

---

## Experiment 7 — 5-Year One-Way Cold Vault Sweep Under Catastrophe Risk (2,000 Runs × 1,000 Trades)

Healthy trading edge (`+0.35%` mean, `3.0%` std), starting at `$10,000`, varying annual unmodelable wipeout probability (exchange hack, exploit, fatal bug):

| Annual Wipeout Risk | `0%` Sweep (100% Compound) | `30%` One-Way Sweep | `50%` One-Way Sweep |
| :--- | :---: | :---: | :---: |
| **0% / yr (Ideal World)** | `$216,437` (finish `<10k`: `0.1%`) | `$123,365` (`0.1%`) | `$87,436` (`0.1%`) |
| **8% / yr (assumed)** | `$99,353` (`p10=$0`, `<10k`: `35.0%`) | `$70,684` (`p10=$2.7k`, `21.2%`) | `$57,186` (`p10=$4.3k`, **`17.9%`**) |
| **15% / yr (assumed)** | **`$0`** (`<10k`: `57.0%`) | `$26,162` (`36.6%`) | **`$29,839`** (`31.4%`) |

**Key Finding:** Under non-zero existential risk, 100% compounding experiences a phase transition to **`$0` median wealth**. One-way profit sweeping converts `$0` median into nearly `3×` initial capital.

---

## Experiment 8 — Observable Market Fragility (`market_stress.py`) with 50% False Alarms (150 Runs × 300 Days)

Four calm-surface leverage buildups (`OI/Spot`, funding, spread, liquidation wall proximity): 2 exploded into `-32%` crashes, 2 cooled down harmlessly (50% false-alarm cost).
- **Price-Vol Only (`1.0x`):** `$22,308` median | `$11,947` p10 | `20.4%` MaxDD
- **With Powder-Keg Stress (`1.0x–3.0x`):** `$21,959` median | **`$12,355` p10** | **`18.7%` MaxDD**

**Historical claim:** The reported synthetic outcomes improved `p10` and MaxDD under the assumed 50% false-alarm rate. The original harness is unavailable, so the claimed attribution of roughly 85% of protection to base invariants cannot be independently checked.

---

## Experiment 9 — DeFi AMM Loss-Versus-Rebalancing (LVR) Simulation (100 Runs × 1,000 Steps)

Exact constant-product ($x \cdot y = k$) pool with fee-elastic organic retail volume and profit-maximizing arbitrageurs during calm (`1.2%`) and storm (`4.5%`) volatility regimes:

| AMM Mechanism | LVR Stolen by Arbitrageurs | Net LP Alpha vs. Rebalancing |
| :--- | :---: | :---: |
| **Fixed Low Fee (`5 bps`)** | `-7.7%` | **`-2.1%`** *(net loss)* |
| **Vol-Matched Dynamic Fee** | `-4.3%` | **`0.0%`** *(high fee drives away retail)* |
| **Low Fee (`5 bps`) + Top-of-Block LVR Auction (75% rebate)** | **`-1.9%`** | **`+3.7%`** *(net profit!)* |

**Key Finding:** Raising swap fees uniformly faces a physical ceiling (deterring organic flow). Separating benign retail pricing (`5 bps`) from toxic arbitrageur extraction (auctioning top-of-block rights) unlocks positive LP alpha.

---

## Experiment 10 — DeFi Lending: Hard vs. Symmetric Soft vs. Asymmetric Hysteresis Liquidation

Initial position: `10 ETH @ $1,000 = $10,000` collateral, `$7,000` debt (**`$3,000` initial user equity**). Negative final equity = **Protocol Bad Debt**.

| Price Path | Hard Liquidation (`85%` LTV) | Symmetric Soft (`$920–$780`) | **Asymmetric Hysteresis Soft** (Fast-Down, Re-buy only `>$948`) |
| :--- | :---: | :---: | :---: |
| **1. Flash Crash (historically reported as `-21%` -> `$1,050`)** | `$544` *(liquidated)* | `$2,622` | **`$1,781`** |
| **2. 6× Band Sawtooth (`$910 <-> $830`)** | `$3,000` | **`-$722`** *(LVR wipeout!)* | **`$1,802`** |
| **3. True Deep Crash (`-45%` gap)** | **`-$1,606`** *(Bad Debt!)* | `$120` | **`$120`** |

**Historical claim and data inconsistency:** The reported asymmetric scenario had no bad debt in these three cases, not a general guarantee. A fall of 21% from the stated `$1,000` initial price is `$790`, not `$1,050`; the missing harness and data prevent identifying which historical figure was intended. Treat this table as unverified.

---

## Experiments 11–13 — Historical Public-Data Paper Sessions

The 2026-11-27 v1–v3 public-data sessions used simulated orders and a 5-bps-per-side fee assumption. The reported outcomes and durations are indexed in `LIVE_AUDIT_REPORT.md`; no private orders were placed. Raw logs were purged. Reported depth counts, VWAP, slippage, and reconciliation cannot now be independently reconstructed from those records.

The historical detailed tables and commands remain in `git show ae47806:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`. They are historical claims, not a current specification; purported committed depth telemetry is not retained, and the old `--clean` command must not be used on evidence to preserve.

---

## Experiment 14 — Path A: Five-Stage Structural-Edge Study on Real Hyperliquid Data

The methodology can be rerun with `python3 research/fetch_public_data.py` followed by `python3 research/strategy_research.py`; a fresh rolling dataset and current code do not reproduce the dated results below. The historical raw dataset is not retained in Git. Preserve existing evidence before fetching or using `--clean`, which removes matching files. `python3 research/test_research.py` checks a deterministic synthetic fixture; `run_all.py` remains offline.

**Dataset.** Public `POST https://api.hyperliquid.xyz/info` only. 2,001 daily candles per coin (2021-06-06 → 2026-11-27, 0 gaps) and 30,548 funding records per coin (common window 2023-05-12 → 2026-11-28). BTC is the study asset; ETH and SOL are unmodified transfer checks. 630 BTC candles (630 ETH, 636 SOL) are zero-volume pre-Hyperliquid backfill (`v=0`); they are kept for the trend price series and excluded from the carry funding window, which starts on the hourly-funding regime at 2023-06-08. Complete hourly-funding days: 1,266 per coin.

**Chronological splits (each sleeve on its own window).** Trend IS 2021-06-06 → 2025-04-05 (1,400 days), OOS 2025-04-06 → 2026-11-27 (601 days). Carry IS 2023-06-08 → 2025-11-11 (888 days), OOS 2025-11-12 → 2026-11-27 (381 days). Honest trial count `M = 18` (9 trend sets + 9 carry sets, all evaluated on IS before the holdout was touched).

**Friction.** Trend: 5 bps taker + 2 bps slippage per side, 2× stress. Carry: same per leg per side on both legs, plus a 10 bps exit basis shock, 2× stress. Stage 4 and Stage 5 use the identical `(fee + slippage)` cost.

**Plateau rule.** Every one of the eight ±30% neighbours must be positive. Neighbours outside the pre-registered 3×3 grid are probed at exactly ±30% as a robustness check (not an optimisation trial), so an edge cell can never be marked a plateau without its missing neighbour being evaluated. `M` stays 18.

### Stage 3 — in-sample gates (BTC only)

Trend (Donchian entry `N` / exit `M`), all returns in bps per trade:

| entry / exit | IS trades | IS mean | mean w/o top 3 | 2× friction mean | ETH | SOL | Plateau | Eligible |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| 14 / 7 | 26 | 305.7 | -182.7 | 291.4 | 214.3 | 1857.2 | yes | no |
| 14 / 10 | 23 | 290.8 | -191.3 | 276.6 | 99.3 | 1899.9 | yes | no |
| 14 / 13 | 20 | 536.9 | -182.4 | 522.5 | 142.9 | 2089.5 | yes | no |
| 20 / 7 | 21 | 500.0 | -79.6 | 485.7 | 259.0 | 2633.1 | yes | no |
| 20 / 10 | 20 | 416.7 | -116.3 | 402.4 | 161.3 | 2391.0 | yes | no |
| 20 / 13 | 17 | 746.5 | -58.6 | 732.0 | 162.8 | 2449.1 | yes | no |
| 26 / 7 | 19 | 402.1 | -232.8 | 387.8 | 409.0 | 3013.0 | yes | no |
| 26 / 10 | 18 | 309.8 | -278.8 | 295.5 | 320.7 | 2816.5 | yes | no |
| 26 / 13 | 15 | 656.0 | -216.6 | 641.5 | 336.3 | 2950.3 | yes | no |

Every trend cell is top-3-driven: the mean collapses to a large negative once the three best trades are removed. The trend sleeve is rejected on IS evidence, before any holdout read.

Carry (trailing 7-day entry / 3-day exit, annualized funding thresholds):

| entry / exit | IS trades | IS mean | mean w/o top 3 | 2× friction mean | ETH | SOL | Plateau | Eligible |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| 10.5% / 3.5% | 9 | 341.8 | 15.2 | 303.8 | 185.2 | 248.2 | yes | no (n<10) |
| 10.5% / 5.0% | 14 | 238.8 | 67.6 | 200.8 | 136.5 | 196.8 | yes | yes |
| 10.5% / 6.5% | 22 | 132.4 | 16.4 | 94.4 | 120.0 | 161.4 | yes | yes |
| 15.0% / 3.5% | 8 | 367.6 | 14.8 | 329.6 | 294.5 | 280.9 | yes | no (n<10) |
| 15.0% / 5.0% | 11 | 291.1 | 83.4 | 253.1 | 248.9 | 229.1 | yes | yes |
| 15.0% / 6.5% | 13 | 219.1 | 31.3 | 181.1 | 221.4 | 227.6 | yes | yes |
| 19.5% / 3.5% | 7 | 403.6 | 2.6 | 365.6 | 308.5 | 347.6 | yes | no (n<10) |
| **19.5% / 5.0%** | **10** | **305.2** | **81.3** | **267.2** | **287.7** | **335.6** | **yes** | **yes** |
| 19.5% / 6.5% | 11 | 248.6 | 31.5 | 210.6 | 287.3 | 333.7 | yes | yes |

Six carry cells pass every gate (the three `n<10` cells do not); the higher IS mean selects **19.5% entry / 5.0% exit**.

Basis-shock sensitivity for that candidate (IS, bps mean per trade):

| basis shock | IS trades | IS mean | mean w/o top 3 | max DD |
| :--- | ---: | ---: | ---: | ---: |
| 10 bps | 10 | 305.2 | 81.3 | 0.34% |
| 50 bps | 10 | 265.2 | 41.3 | 1.18% |
| 100 bps | 10 | 215.2 | -8.7 | 2.66% |

At 100 bps the edge is inside the noise once the top three trades are removed. Spot-perp basis, short-leg margin, and liquidation are **not** modeled; this table is the only basis proxy.

### Stage 4 — in-sample deployment plan, out-of-sample diagnostic

The deployment plan (`xray.run_xray` + `derive_deployment_plan`, `num_trials = M = 18`) is derived **only from in-sample trade returns**. The holdout X-Ray is recorded as a diagnostic and never feeds the Stage 5 `RiskConfig` or Canary state.

| Sleeve | Selection | IS trades | IS X-Ray | Plan | Holdout trades | Holdout mean | Holdout total | Holdout X-Ray |
| :--- | :--- | ---: | :--- | :--- | ---: | ---: | ---: | :--- |
| Trend 20/13 (diagnostic) | failed IS gates | 17 | `CAUTION` | `BLOCKED_IS_GATES_FAILED` (deploy false) | 9 | -1.23% | -13.88% | `DANGEROUS` |
| Carry 19.5%/5.0% | eligible | 10 | `CAUTION` | `DEPLOY_COLD_START_CANARY` (deploy true, Canary true) | 0 | — | — | `INSUFFICIENT_HOLDOUT_SAMPLE` |

A diagnostic cell that failed the pre-registered IS gates is never deployable, even when its IS X-Ray plan looks benign; the trend row therefore records `deploy=false`. The carry candidate passed every IS gate and its IS plan is deployable, but it produced **zero** holdout trades in the most recent 381 days, so Stage 5 has no out-of-sample evidence to replay. The `t-stat` uses the sample standard deviation, identical to `xray.py`.

### Stage 5 — holdout replay through frozen `RiskCore v0.2.4`

Each run uses its own fresh `SidecarEngine` and audit log. The intra-day clock is strictly monotonic, so two sleeves acting on the same day never collide. A same-day exit and re-entry emits a fresh snapshot after the exit settles, and the trailing volatility proxy is seeded with in-sample history.

| Run | Window | Raw total return | Protected total return | Raw max DD | Protected max DD | Trades | Evals | `clock_skew_rejects` / `recon_halts` |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| Trend diagnostic (protected) | trend OOS | -13.88% | -3.41% | 31.3% | 12.8% | 9 | 18 | 0 / 0 |
| Carry default (protected) | carry OOS | 0.00% | — | 0.0% | — | 0 | — | no OOS trades |
| Carry plan (protected) | carry OOS | 0.00% | — | 0.0% | — | 0 | — | `NO_OOS_TRADES` |
| Isolated dual-sleeve | shared carry OOS | — | trend +0.59%, carry 0.00% | — | 2.4% / 0.0% | 5 / 0 | 10 | 0 / 0 |

The protected trend replay cuts the damage through the structural cap (`CAPPED_BY_S_STRUCT` on eight of nine entries, `CAPPED_BY_S_PRICE` on one). The dual-sleeve run uses the carry plan's config (`min_s_price=44.56`, `vol_floor=3.7%`) and shares the global BTC/hyperliquid `S_struct` fault-key bulkhead; because carry had no OOS trades it is effectively trend-only in that window. The historical report recorded valid Stage 5 chains (`chain_valid=True`, head hashes `62306f1b…` and `9c397646…`), no clock-skew rejects or reconciliation halts, tamper-copy detection, and `metrics_sha256 = 58cec047a96cb5da…` across two runs of that dataset. The absent historical inputs prevent independent reproduction of those figures from a fresh fetch.

The `v0.2.4` replay feeds `RiskCore` the last completed close-to-close return, charges trend exit fees on exit notional, and seeds `_stress_proxy` with trailing in-sample history instead of defaulting to `1.0` on the first OOS days. The protected trend result is essentially unchanged (`-3.44%` → `-3.41%`), while the dual-sleeve trend sleeve falls from `+2.45%` to `+0.59%` and its max drawdown from `8.6%` to `2.4%`: the trailing history raises the stress multiplier on early OOS days, so the same structural cap binds at smaller size. That is a sizing change, not a new edge. The raw trend result is unchanged at `-13.88%`.

The earlier synthetic-zero defect is also gone: `_prior_completed_returns` aligns each bar with the last completed return (the last IS return for day 0, then `oos[i-1]/oos[i-2]-1`), and `_snapshot` omits `asset_daily_returns` when no prior bar exists. That is an honest null result for PnL, not evidence that the old indexing was harmless.

**Candid reading.** One 70/30 split of one window, 18 trials. The trend edge is entirely top-3-driven and fails the IS gate. The carry candidate passes IS but produced no holdout trades, so it cannot be validated OOS. This experiment demonstrates that the research harness and the frozen risk core behave as designed on real data; it does **not** establish a deployable edge.

## Experiments 15–18 — Historical Public-Data Paper Sessions

The 2026-11-28 v5–v8 sessions and recorded outcomes are indexed in `LIVE_AUDIT_REPORT.md`. Their public-data paper fills did not place real orders; raw logs were purged. The v8 compact summary remains at `reports/live_paper_summary.json`: it reports 5 round trips (3 `MAX_HOLD`, 1 `MOMENTUM_FLIP`, 1 `END_OF_RUN` close), one win, and net −$10.08. Its old `partial_exit_fills` count included all exit fills.

Detailed historical metrics, commands, truncated hashes, and interpretations remain in `git show ae47806:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`. They describe that code and those data, not current behavior. The old command used `--clean`, which deletes evidence, and the summaries cannot independently establish depth, venue settlement, profitability, tail resilience, or restart safety.
