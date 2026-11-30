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

One observed `python3 pipeline_demo.py` run produced:

| Synthetic case | X-Ray decision | Raw `1.0x` (median final / median max drawdown) | Protected (median final / median max drawdown) |
| :--- | :--- | :---: | :---: |
| Honest trend | `DEPLOY_ACTIVE` (`min_s_price=6.92`, `vol_floor=5.8%`) | `$134,729` / `38.1%` | `$72,187` (`p10=$25,001`) / `29.7%` |
| Tail bomb | `BLOCKED_PRE_FLIGHT` (`DANGEROUS`) | `$2,378` (`p10=$398`) / `89.3%` | `$10,000` / `0.0%` |
| Negative-drift scalper | `DEPLOY_COLD_START_CANARY` (`0.15x` / 5% Canary) | `$5,954` / `44.5%` | `$9,744` / `2.9%` |

**Modeling assumption:** The synthetic protected replay uses the supplied returns and a one-step 3% entry-slippage shock; completed-trade return divides net PnL by actual entry notional. It has no live feed, venue execution, funding, margin, liquidation, or crash recovery. The demonstration explicitly uses `max_s_struct=0.90`; the configuration default is `0.30`, not a validated safety recommendation.

**Out of scope / not guaranteed:** These simulated outcomes do not demonstrate a real strategy edge or expected live loss. Earlier historical revisions reported `$27,872` and `$64,578` for protected trend; their inputs and implementation differed and should not be substituted for the observed current run.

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

## Experiment 11 — Live Public-Data Paper Session (Hyperliquid BTC, 15 Minutes)

**Date:** 2026-11-27, 12:32:03–12:47:05 local time (09:02:03–09:17:05 UTC).
**Data:** Public, unauthenticated Hyperliquid `info` endpoint. 130 closed daily candles seeded volatility; live L2 book polled every 2 seconds; funding and open interest refreshed every 10 seconds.
**Execution model:** Displayed-L2 VWAP on the tick after the decision, 5 bps taker fee per side, long entry/short exit at asks, short entry/long exit at bids. No mid-price fills. No private keys or real orders.

The probe was a 5-minute momentum signal entering when the move exceeded `2 * fee_bps + spread_bps`. It was a plumbing exercise, not a claimed edge.

| Result | Value |
| :--- | :--- |
| Book ticks / audit events | 448 / 461 |
| Trade evaluations | 6 (3 entries, 3 reduce-only exits) |
| Entry `S_price` | 19.51, 19.48, 19.47 (minimum 10.0) |
| Entry `S_struct` | 0.30, 0.30, 0.30 (cap 0.30) |
| `σ_eff` | 3.402%–3.420% daily |
| Seeded `σ_fast` / `σ_slow` | 0.981% / 1.713% |
| Spread | median 0.162 bps, max 4.048 bps |
| Book latency | median 688 ms, p95 939 ms |
| Stress multiplier | 1.134–1.140 |
| Requested → approved notional | $29,987 → $8,996 (70.0% shaved) |
| Trades | 3, 0 wins, gross −$2.67, fees $8.99, net −$11.67 |
| Max drawdown | 0.117% |
| Final equity / floor | $9,988.33 / $8,000.00 |
| Forensics | SHA-256 chain verified; modified fill detected at line 200 |

**Historical observation:** Every entry was reportedly resized from roughly the full sleeve to about $3,000 because `S_struct` reached 30%; `S_price` was about 19.5 at the approved size. All three simulated round trips lost money after observed spread and modeled fees; the second trade had positive gross PnL and still lost after the round trip. This is a plumbing and friction observation, not evidence of an edge. The 15-minute window contained no crash, the stress multiplier was stable near 1.14, and `σ_eff` was dominated by the 3% volatility floor rather than the measured daily candles. The run cannot establish profitability, tail resilience, or fill realism beyond displayed depth.


---

## Experiment 12 — Post-Remediation Live Public-Data Paper Session (Hyperliquid BTC, 15 Minutes)

**Date:** 2026-11-27, 15:16:16–15:31:18 local time (11:46:16–12:01:18 UTC).
**Data:** Public, unauthenticated Hyperliquid `info` endpoint. 130 closed daily candles seeded volatility through the audited `/seed_returns` route; the live L2 book was polled every 2 seconds; funding and open interest were refreshed every 10 seconds.
**Execution model:** Displayed-L2 VWAP on the tick after the decision, 5 bps taker fee per side, long entry and short exit at asks, short entry and long exit at bids. Exits walk by target quantity; partial exits stay pending across ticks. An independent paper-broker cash ledger supplies confirmed equity. No mid-price fills. No private keys or real orders.

The probe was the same 5-minute momentum signal used in Experiment 11: enter when the move exceeds `2 * fee_bps + spread_bps`. It is a plumbing exercise, not a claimed edge.

| Result | Value |
| :--- | :--- |
| Book ticks / audit events | 429 / 457 |
| Trade evaluations | 12 (6 entries, 6 reduce-only exits) |
| Entry `S_price` | 18.99–19.14, median 19.055 (minimum 10.0) |
| Entry `S_struct` | 0.30 on all six (cap 0.30) |
| `sigma_eff` | 3.480%–3.495% daily, median 3.486% |
| Seeded `sigma_fast` / `sigma_slow` | 0.981% / 1.713% |
| Spread | median 0.1625 bps, p95 0.1627 bps, max 1.952 bps |
| Book latency | median 456.2 ms, p95 1069.5 ms, max 1864.9 ms |
| Context latency | median 1759.9 ms, p95 2570.7 ms, max 4757.9 ms |
| Stress multiplier | 1.160–1.165, median 1.162 |
| Requested → approved notional | $59,944.95 → $17,983.48 (70.0% shaved) |
| Trades | 6, 0 wins, gross −$3.10, fees $17.98, net −$21.09 |
| Mean trade return | −0.117% |
| Max drawdown | 0.211% |
| Final equity / floor | $9,978.91 / $8,000.00 |
| Broker cash / core sleeve / gap | $9,978.914 / $9,978.914 / $0.00 |
| HTTP requests / retries / reconnects | 517 / 0 / 0 |
| Entry `levels_consumed` | 1, 1, 1, 1, 1, 2 |
| Exit `levels_consumed` | 1, 1, 1, 7, 1, 1 |
| Forensics | SHA-256 chain verified; modified fill detected at line 147 |

**Key Finding:** The structural cap bound every entry at 30%; `S_price` was about 19 at the approved size, so it was not binding. The fourth exit walked seven displayed levels, which is direct evidence that the fill-depth telemetry is backed by committed data rather than an assertion. The independent broker ledger matched the core sleeve to the cent, so `recon_halts=0` is now a genuine cross-check rather than a read-back of the core's own ledger. All six round trips lost money after fees: gross PnL was −$3.10 and fees were $17.98, so taker costs dominated the probe's small gross moves. The window contained no crash, no stale telemetry, no Canary event, and no reconciliation halt; those paths are covered by the deterministic fault-injection drill, not by this session. The run cannot establish profitability, tail resilience, or fill realism beyond displayed depth, and `sigma_eff` was dominated by the 3% volatility floor.

---

## Experiment 13 — Second-Round Remediation Live Public-Data Paper Session (Hyperliquid BTC, 15 Minutes)

**Date:** 2026-11-27, 16:38:31–16:53:31 local time (13:08:31–13:23:31 UTC).
**Data:** Public, unauthenticated Hyperliquid `info` endpoint. 130 closed daily candles seeded volatility through `/seed_returns`; the live L2 book was polled every 2 seconds; funding and open interest were refreshed every 10 seconds.
**Execution model:** Displayed-L2 VWAP on the tick after the decision, 5 bps taker fee per side, long entry and short exit at asks, short entry and long exit at bids. Exits walk by target quantity; partial exits stay pending across ticks. An independent paper-broker cash ledger supplies confirmed equity. Normal exits measure slippage against the decision-tick mid. The current runner also preserves that original reference for delayed exits while filling against the current book; see the current operations guide for its behavior. No mid-price fills. No private keys or real orders.

The probe was the same 5-minute momentum signal used in Experiments 11 and 12: enter when the move exceeds `2 * fee_bps + spread_bps`. It is a plumbing exercise, not a claimed edge.

| Result | Value |
| :--- | :--- |
| Book ticks / valid books / audit events | 451 / 450 / 470 |
| Trade evaluations | 8 (4 entries, 4 reduce-only exits) |
| Entry `S_price` | 19.11–19.14, median 19.13 (minimum 10.0) |
| Entry `S_struct` | 0.30 on all four (cap 0.30) |
| `S_struct` on decisions | n=8, median 0.15, max 0.30 |
| `sigma_eff` | 3.462%–3.501% daily, median 3.483% |
| Seeded `sigma_fast` / `sigma_slow` | 0.981% / 1.713% |
| Spread | median 0.162654 bps, p95 0.163128 bps, max 2.445486 bps |
| Book latency | median 431.99 ms, p95 567.20 ms, max 909.03 ms |
| Context latency | median 648.53 ms, p95 981.30 ms, max 1234.76 ms |
| Stress multiplier | 1.154–1.167, median 1.161 |
| Requested → approved notional | $39,983.81 → $11,995.13 (70.0% shaved) |
| Trades | 4, 0 wins, gross −$0.77, fees $11.99, net −$12.76 |
| Mean trade return | −0.1064% |
| Max drawdown | 0.1291% |
| Final equity / floor | $9,987.24 / $8,000.00 |
| Broker cash / core sleeve / gap | $9,987.23791104 / $9,987.23791104 / $0.00 |
| HTTP requests / retries / reconnects | 533 / 0 / 0 |
| Entry `levels_consumed` | 1, 1, 1, 2 |
| Exit `levels_consumed` | 1, 1, 1, 2 |
| `exit_slippage_bps` | −0.894825, −0.732702, −1.383497, +1.021480 |
| Forensics | SHA-256 chain verified; head `d06101128d97...`; tampered copy detected at line 217 |

**Key Finding:** The structural cap again bound every entry at 30%; `S_price` was about 19 at the approved size, so it was not binding. The four exit-slippage values vary with actual next-tick price movement and are no longer the flat half-spread `0.081 bps` that the v2 run showed after the stale-exit fix accidentally refreshed every exit to the current mid. Two trades walked two displayed levels on both entry and exit, which is direct evidence that `levels_consumed` is backed by committed telemetry. `summary.risk.s_struct_on_decisions.n` equals `forensics.total_evaluations` at 8, so the end-of-run decision is included in both. The independent broker ledger matched the core sleeve to the cent, so `recon_halts=0` is a genuine cross-check. All four round trips lost money after fees: gross PnL was −$0.77 and fees were $11.99, so taker costs dominated the probe's small gross moves. The window contained no crash, no stale telemetry, no Canary event, and no reconciliation halt; those paths are covered by the deterministic fault-injection drill, not by this session. The run cannot establish profitability, tail resilience, or fill realism beyond displayed depth, and `sigma_eff` was dominated by the 3% volatility floor.

---

## Experiment 14 — Path A: Five-Stage Structural-Edge Study on Real Hyperliquid Data

Reproducible from this repository: `python3 research/fetch_public_data.py --clean` then `python3 research/strategy_research.py` (offline, stdlib only, against the freshly fetched `research/data/` snapshot). `python3 research/test_research.py` runs the full harness twice on a deterministic synthetic fixture and checks a reproducible digest, so `run_all.py` stays offline with no committed data files.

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

The protected trend replay cuts the damage through the structural cap (`CAPPED_BY_S_STRUCT` on eight of nine entries, `CAPPED_BY_S_PRICE` on one). The dual-sleeve run uses the carry plan's config (`min_s_price=44.56`, `vol_floor=3.7%`) and shares the global BTC/hyperliquid `S_struct` fault-key bulkhead; because carry had no OOS trades it is effectively trend-only in that window. All Stage 5 chains verified (`chain_valid=True`, head hashes `62306f1b…` and `9c397646…`), `clock_skew_rejects = 0`, `recon_halts = 0`; tampered copies were detected with exit code 1. `metrics_sha256 = 58cec047a96cb5da…` is reproducible across two runs on the freshly fetched 2021-06-06 → 2026-11-27 dataset.

The `v0.2.4` replay feeds `RiskCore` the last completed close-to-close return, charges trend exit fees on exit notional, and seeds `_stress_proxy` with trailing in-sample history instead of defaulting to `1.0` on the first OOS days. The protected trend result is essentially unchanged (`-3.44%` → `-3.41%`), while the dual-sleeve trend sleeve falls from `+2.45%` to `+0.59%` and its max drawdown from `8.6%` to `2.4%`: the trailing history raises the stress multiplier on early OOS days, so the same structural cap binds at smaller size. That is a sizing change, not a new edge. The raw trend result is unchanged at `-13.88%`.

The earlier synthetic-zero defect is also gone: `_prior_completed_returns` aligns each bar with the last completed return (the last IS return for day 0, then `oos[i-1]/oos[i-2]-1`), and `_snapshot` omits `asset_daily_returns` when no prior bar exists. That is an honest null result for PnL, not evidence that the old indexing was harmless.

**Candid reading.** One 70/30 split of one window, 18 trials. The trend edge is entirely top-3-driven and fails the IS gate. The carry candidate passes IS but produced no holdout trades, so it cannot be validated OOS. This experiment demonstrates that the research harness and the frozen risk core behave as designed on real data; it does **not** establish a deployable edge.

## Experiment 15 — Fresh Live Public-Data Paper Session (`v0.2.1`, 2026-11-28)

Command: `python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean`. Public read-only `POST https://api.hyperliquid.xyz/info` only; no keys, no authenticated endpoints, no real orders. Raw run files are git-ignored and were purged after verification; the compact summary is `reports/live_paper_summary.json`.

| Metric | Value |
| :--- | :--- |
| Duration | 900.098 s (06:34:28 -> 06:49:29 local), 450 ticks / 450 valid books |
| Audit events / evaluations | 460 / 4 (`s_struct_on_decisions.n = 4`, match) |
| Actions | 2 `RESIZE` (`CAPPED_BY_S_STRUCT`), 2 `ALLOW` (`REDUCE_ONLY_ALWAYS_ALLOWED`) |
| Entry `S_price` | n=2, 22.18-22.22 |
| `S_struct` on decisions | n=4, median 0.15, max 0.30 |
| `sigma_eff` | 0.0300 (calm; 3% floor binding) |
| Spread | median 0.1668 bps, p95 0.1669 bps, max 1.5007 bps |
| Book latency | median 428 ms, p95 593 ms, max 821 ms |
| Context latency | median 888 ms, p95 1,038 ms, max 1,421 ms |
| Context age | median 4.5 s, max 9.96 s |
| Max inter-tick gap | 3.62 s (the old 33.89 s blind gap is gone; context is fetched before the book) |
| Trades | 2 round trips (`MAX_HOLD`), net -$7.9985, each exit `levels_consumed=1` |
| Exit `exit_slippage_bps` | 0.083378, 0.083410 |
| Broker cash / core sleeve / gap | $9,992.00145787 / $9,992.00145787 / $0.00 |
| HTTP | 527 requests, 0 retries, 0 reconnects, connection reuse on |
| Forensics | chain verified, head `6a745b30316fbb15…`; tampered copy detected at line 1 |
| `sha256sum` | audit `91d708952e2eacc0…`; ticks `4b59d91b8127dbf3…`; summary `784ebf159f267eb3…`; state `ab7a26b940874192…` |

Both exits were recomputed independently from `decision_mid` and `fill_price` and match to six decimals. They equal the half-spread because the mid did not move between the decision tick and the execution tick in this calm window. Genuine next-tick gap capture is proven by the deterministic `drill_normal_exit_gap_triggers_canary` (exit slippage > 900 bps) and by the historical v4 run (exit slippage 2.66 to -2.58 bps across 14 exits).

**What this run proves:** the frozen `v0.2.1` core, sidecar, forensics chain, monotonic receive clock, context-before-book ordering, and independent paper broker run end to end on live public data for 15 minutes without a stale reject, reconciliation halt, Canary event, expired pending action, or error; the structural cap binds entries at 30%; the audit chain verifies and detects tampering; and `s_struct_on_decisions.n` equals `forensics.total_evaluations`.

**What it does not prove:** the window was calm (stress 1.000, `sigma_eff` pinned to the 3% floor, no funding flip, no outage, no frozen book). Two round trips cannot establish an edge, tail resilience, or fill realism beyond displayed depth. Paper fills ignore queue position, hidden liquidity, intra-hour funding changes, cross-margin, and liquidation, and the momentum probe is a plumbing exercise rather than a strategy. Historical v1–v4 metrics are indexed in `LIVE_AUDIT_REPORT.md`; v1–v3 preceded the `v0.2.0` freeze, and their complete report is retained in Git. Raw logs were purged under the retention policy.

## Experiment 16 — Post-Audit Live Public-Data Paper Session (`v0.2.2`, 2026-11-28)

Command: `python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean`. Public read-only `POST https://api.hyperliquid.xyz/info` only; no keys, no authenticated endpoints, no real orders. Raw run files were verified, summarised into `reports/live_paper_summary.json`, and purged.

| Metric | Value |
| :--- | :--- |
| Duration | 901.174 s (08:18:51 → 08:33:52 local, 2026-11-28), 449 ticks / 449 valid books |
| Audit events / evaluations | 455 / 2 (`s_struct_on_decisions.n = 2`, match) |
| Actions | 1 `RESIZE` (`CAPPED_BY_S_STRUCT`), 1 `ALLOW` (`REDUCE_ONLY_ALWAYS_ALLOWED`) |
| Entry `S_price` | 22.22 (single entry) |
| `S_struct` on decisions | n=2, median 0.15, max 0.30 |
| `sigma_eff` | 0.0300 (calm; 3% floor binding) |
| Spread | median 0.1668 bps, p95 0.1669 bps, max 1.3349 bps |
| Book latency | median 422 ms, p95 896 ms, max 2,794 ms |
| Context latency | median 879 ms, p95 1,373 ms, max 2,086 ms |
| Context age | median 4.9 s, max 11.68 s |
| Max inter-tick gap | 4.22 s |
| Trades | 1 round trip (`MAX_HOLD`), net -$3.2002, entry and exit `levels_consumed=1` |
| Exit `exit_slippage_bps` | 0.083387 (decision mid 59,961.5 → fill 59,962.0; recomputed independently from `ticks.jsonl` and `audit.jsonl`) |
| Funding | 0 cashflows (no UTC hour boundary crossed while a position was open) |
| Broker cash / core sleeve / gap | $9,996.79975983 / $9,996.79975983 / $0.00 |
| HTTP | 526 requests, 4 retries, 4 reconnects, connection reuse on |
| Forensics | chain verified, head `e772616087be0aa0…`; tampered copy detected at line 241; `clock_skew_rejects=0`, `recon_halts=0`, `blank_lines=0` |
| `sha256sum` | audit `1e65857030eab8f0…`; ticks `bc4f254e649dba55…`; summary `e721a9ea8f2e1b9a…`; state `8dcce7bf10d55945…` |

This run exercises the `v0.2.2` paper-runner changes: the R-7 quantile fix yields ordered stats (`min <= median <= p95 <= max`), volatility seeding and the funding path are wired into the tick loop, and the ledger gap stays zero. The single trade is not evidence of an edge; fees dominated gross PnL. The calm window produced no funding boundary, no Canary event, and no outage, so those paths rest on the deterministic drills (`drill_funding_boundary_zero_gap`, `drill_normal_exit_gap_triggers_canary`).

## Experiment 17 — Fresh Live Public-Data Paper Session (`v0.2.3`, 2026-11-28)

Command: `python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean`. Public read-only `POST https://api.hyperliquid.xyz/info` only; no keys, no authenticated endpoints, no real orders. Raw run files were verified, summarised into `reports/live_paper_summary.json`, and purged.

| Metric | Value |
| :--- | :--- |
| Duration | 900.08 s (12:28:12 → 12:43:12 local, 2026-11-28), 450 ticks / 450 valid books |
| Audit events / evaluations | 456 / 2 (`s_struct_on_decisions.n = 2`, match) |
| Actions | 1 `RESIZE` (`CAPPED_BY_S_STRUCT`), 1 `ALLOW` (`REDUCE_ONLY_ALWAYS_ALLOWED`) |
| Entry `S_price` | 22.22 (single entry) |
| `S_struct` on decisions | n=2, median 0.15, max 0.30 |
| `sigma_eff` | 0.0300 at all 450 ticks (3% floor binding); `latest_daily_return = null`, so no return was replayed into `/snapshot` |
| Spread | median 0.167815 bps, p95 0.167956 bps, max 1.67774 bps |
| Book latency | median 412 ms, p95 596 ms, max 795 ms |
| Context latency | median 904 ms, p95 1,079 ms, max 1,272 ms (75 refreshes) |
| Context age | median 4.51 s, p95 9.53 s, max 9.93 s |
| Max inter-tick gap | 3.29 s |
| Trades | 1 round trip (`MAX_HOLD`, 123.8 s), entry 59,609.0 → exit VWAP 59,591.0, net -$3.9055; entry and exit `levels_consumed=1` |
| Exit `exit_slippage_bps` | 0.083905 (decision mid 59,591.5 → fill 59,591.0); recomputed independently from the trade's `exit_fills` and from the audit `/fill` record (audit side is the sell side, so its execution-side sign is -0.083905 bps; magnitudes match) |
| Funding | 0 cashflows (no UTC hour boundary crossed while a position was open) |
| Broker cash / core sleeve / gap | $9,996.09454948 / $9,996.09454948 / $0.00 |
| HTTP | 527 requests, 0 retries, 0 reconnects, connection reuse on |
| Forensics | chain verified, head `e894293086ff010e…`; tampered copy detected at line 234; `clock_skew_rejects=0`, `recon_halts=0`, `canary_fill_entries=0`, `blank_lines=0` |
| `sha256sum` | audit `a888a4bacf469f87…`; ticks `31433742eafea723…`; summary `4513c93db7d25ad3…`; state `9be6098416723b0b…` |

This run exercises the `v0.2.3` paper-runner changes. `sigma_eff` stays exactly at the 3% floor for all 450 ticks and `latest_daily_return` is `null`, confirming that calm ticks no longer replay one stale return into `/snapshot`; the symmetric shock path is covered by `test_paper_volatility_detects_upside_shock_under_stress`. The single trade is not evidence of an edge: gross PnL was -$0.91 and fees were $3.00. The calm window produced no funding boundary, no Canary event, and no outage, so those paths rest on the deterministic drills.

## Experiment 18 — Fresh Live Public-Data Paper Session (`v0.2.4`, 2026-11-28)

Command: `python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean`. Public read-only `POST https://api.hyperliquid.xyz/info` only; no keys, no authenticated endpoints, no real orders. Raw run files were verified, summarised into `reports/live_paper_summary.json`, and purged.

| Metric | Value |
| :--- | :--- |
| Duration | 900.611 s (16:52:49 → 17:07:50 local, 2026-11-28), 451 ticks / 451 valid books |
| Audit events / evaluations | 474 / 10 (`s_struct_on_decisions.n = 10`, match) |
| Actions | 5 `RESIZE` (`CAPPED_BY_S_STRUCT`), 5 `ALLOW` (`REDUCE_ONLY_ALWAYS_ALLOWED`) |
| Entry `S_price` | n=5, median 22.20, min 22.13, max 22.22 |
| `S_struct` on decisions | n=10, median 0.15, max 0.30 |
| `sigma_eff` | 0.0300 at all 450 observations (3% floor binding); `latest_daily_return = null`, so no return was replayed into `/snapshot` |
| Spread | median 0.168955 bps, p95 0.16918 bps, max 2.533591 bps |
| Book latency | median 399 ms, p95 547 ms, max 1,105 ms |
| Context latency | median 909 ms, p95 1,011 ms, max 1,084 ms (75 refreshes) |
| Context age | median 4.69 s, p95 9.58 s, max 10.05 s |
| Max inter-tick gap | 3.357 s |
| Trades | 5 round trips (3 `MAX_HOLD`, 1 `MOMENTUM_FLIP`, 1 `END_OF_RUN` close); 1 win; gross +$4.92, fees $14.99, net -$10.08 |
| Exit `exit_slippage_bps` | 0.084470, 0.084395, 0.084352, 0.084454, 0.084537; every value recomputed independently from `decision_mid` and `fill_price` in both `ticks.jsonl` and the audit `/fill` records |
| Funding | 0 cashflows (no UTC hour boundary crossed while a position was open) |
| Broker cash / core sleeve / gap | $9,989.9230229 / $9,989.9230229 / $0.00 |
| HTTP | 528 requests, 0 retries, 0 reconnects, connection reuse on |
| Forensics | chain verified, head `df7a94863af4…`; tampered copy detected at line 159 with exit code 1; `clock_skew_rejects=0`, `recon_halts=0`, `canary_fill_entries=0`, `blank_lines=0` |
| `sha256sum` | audit `4f2d707198adc77d…`; ticks `01b7f6fa9f1fe36a…`; summary `b3f747ed63d39d45…`; state `097ac26f093a6b83…` |

This run exercises the `v0.2.4` paper-runner changes: the sidecar shares the session's `LocalMonotonicClock`, stale context blocks new entries while reduce-only exits remain allowed, entry evaluation is skipped on non-positive sleeve equity, and the end-of-run close retries transient book failures, books crossed funding first, and preserves an already-pending exit reference. The final short position was closed by `END_OF_RUN` with `exit_slippage_bps = 0.084537`, so the hardened close path executed successfully in a live session. The archived summary's `partial_exit_fills` field counted all exit fills, not just partial fills; its values must not be interpreted as partial-exit counts. The single winning trade does not establish an edge: fees dominated gross PnL, and the calm window produced no funding boundary, no Canary event, no stale context, and no outage. Those paths rest on the deterministic drills.
