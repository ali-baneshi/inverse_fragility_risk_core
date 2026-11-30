# 04 — The Four-Pillar Playbook: Structural Edge, Microstructure, Research & DeFi

Risk management alone cannot create positive expectation ($\mu > 0$). Profitability requires four interlocking pillars working together.

This is a research playbook, not a verified trading strategy or deployment guarantee. Numeric rules and historical examples are hypotheses or heuristics, not claims that the current paper runner enforces them. Virtual sleeves do not isolate shared venues or global faults; see `docs/PRODUCTION_READINESS_PLAN.md` for current limitations.

---

## Pillar 1 — Non-Predictive Structural Edges ("Forced Flow")

**Forced flow** is one source of research hypotheses: counterparties may trade because leverage, mechanical rules, fear, or liquidity fragmentation compel them to transact. It does not by itself establish a durable or positive net edge:

1. **Leverage Rental (Funding Carry & Basis):** Retail traders pay `20%–100%+` annualized funding for leveraged longs in bull waves. Long spot + short perpetual harvests this rent.
   - *Payoff Shape:* **Concave** (steady income; exposed to short-leg squeeze, negative funding, basis snap, exchange risk).
2. **Liquidation Cascade Reversion:** Forced market liquidations push price temporarily beyond fundamental clearing levels; providing liquidity after exhaustion captures mean reversion.
   - *Payoff Shape:* **Concave** (fatal if you confuse a terminal asset collapse with a temporary cascade).
3. **Behavioral Trend / Momentum:** Capital and attention move in delayed waves (late FOMO and late capitulation). Trend following never predicts tops or bottoms; it pays small chop losses in exchange for large asymmetric moves.
   - *Payoff Shape:* **Convex** (thrives in crises and runaway trends; bleeds slowly during calm sideways chop).
4. **Fragmented Market Dislocations (CEX/DEX & Cross-Venue):** Crypto liquidity is fractured across venues and L2s, creating small-capacity mispricings invisible to multi-billion-dollar funds.
   - *Risk Profile:* Execution latency, inventory lockup, bridge risk, and MEV.

### The Convex + Concave Pairing Principle
Diversifying strategy styles may reduce some exposures but cannot guarantee independent returns or prevent simultaneous losses. `RiskCore` tracks virtual sleeves rather than isolating venue custody.

---

## Pillar 2 — Inverse Fragility Risk Engineering

Covered in full in `docs/01_FIRST_PRINCIPLES_AND_PHILOSOPHY.md` and `docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md`:
- **Pre-Flight (`xray.py`):** Expose tail bombs, lab overfitting, slippage fragility, lucky top-3 outlier dependence, and inverse-bootstrap `safe_left_f`.
- **In-Flight (`risk_core.py` + `sidecar.py`):** Evaluate modeled `S_price` and `S_struct` limits with the guards described in `docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md`. The authenticated operator and trader roles have distinct tokens; either role can read `/health`. The HTTP server binds to loopback by default.
- **Cold Separation:** `suggest_vault_sweep` advises an amount and `record_capital_flow` accounts for a transfer made externally. Neither controls custody or prevents later deposits.
- **Post-Flight (`forensics.py`):** Verify the `SHA-256` hash-chained `audit.jsonl` and audit risk shaved, infra alerts, and operator discipline.

---

## Pillar 3 — Surviving Adversarial Microstructure ("The Dark Forest")

Backtests treat the market as a passive wall. Live crypto orderbooks and mempools are populated by faster predators (HFT market makers and MEV bots).

### Key Failure Modes
- **Adverse Selection on Passive Limit Orders:** Limit orders save Maker fees, but winners tend to run away unfilled while losers always fill—silently turning profitable swing edges into deep losses (see Experiment 5).
- **Close-Price & Queue-Position Illusion:** Backtesting on candle closes ignores bid-ask spread and back-of-queue toxicity (being filled at the back of the queue usually means informed flow is breaking the level).
- **MEV Sandwiching & Stop Hunting:** Public mempool transactions get front-run/sandwiched up to your slippage tolerance; clustered retail stop/liquidation zones attract liquidity sweeps.

### Practical Survival Rules
1. **Time-Scale Separation:** Avoid competing on millisecond/minute timeframes where speed and queue position dominate. Operate on multi-hour to multi-day horizons where expected moves (`3%–15%`) dwarf taker fees (`0.15%`).
2. **The 10× Friction Rule:** Reject any directional strategy whose mean per-trade return is less than `5×–10×` total round-trip friction (fees + spread + slippage).
3. **Fill-Bias Audit:** In live trading, continuously compare hypothetical returns of *unfilled* signals against *filled* trades. If missed signals outperform filled trades, you are suffering Adverse Selection—switch to aggressive/Market execution.
4. **Footprint Concealment:** Slice larger orders over time (TWAP) and route DeFi swaps through private / MEV-protected RPCs.

---

## Pillar 4 — The 5-Stage Anti-Self-Deception Research Loop

Never deploy a strategy without passing all five gates in order:

1. **Single-Sentence Causal Hypothesis (Before Touching Data):** State clearly *who* the counterparty is and *why* they are forced to pay this edge. No mechanism = no backtest.
2. **Lock the Holdout Vault (70/30 Split):** Seal the most recent 30% of history untouched. Conduct all exploration strictly on the first 70%, and honestly log the total trial count `M` (every failed variation counts).
3. **Plateau & Stress Survival (On the 70% In-Sample):**
   - Shift all parameters `±30%` — real edges form a **broad plateau**, not a narrow needle peak.
   - Double fees & slippage (`2×` friction) — if PnL turns negative, kill the idea.
   - Test unmodified on 2 sibling assets.
   - Strip the top 3–5 best trades — if mean flips negative, it was luck.
4. **One-Shot Holdout + Pre-Flight X-Ray:** Run the frozen strategy **once** on the locked 30% vault and feed its returns plus honest `M` into `cli.py xray`. If it fails, **do not tweak and re-test on the same vault**.
5. **Cold-Start Canary & Live Forensics:** Launch in `RiskCore` at 5% real Canary micro-size. Audit real slippage, fill bias, and `audit.jsonl` via `forensics.py` before graduating to full `safe_left_f`.

---

## DeFi Systemic Risk Checklist

When deploying into DeFi (AMM pools, lending protocols, LST/LRT/yield legos):

1. **Check the LVR Inequality:** An AMM pool bleeds $\text{LVR} \approx \frac{1}{8}\sigma^2$ (full range) and scales up linearly with concentration (`±10%` range $\approx 10\times$ higher LVR). Only provide liquidity if $\text{Organic Fee APR} > \text{LVR}(\sigma_{\text{eff}}, \text{Range})$ or the venue recaptures LVR via top-of-block auctions.
2. **Calculate Stacked Leverage:** Multi-protocol yield loops multiply leverage rather than add it ($1.8^4 \approx 10.5\times$).
3. **Measure the Exit-Door Ratio:** Compare total leveraged/collateralized supply of any derivative token against immediate DEX liquidity within `2%` slippage. High ratios signal violent depeg cascades when only 2–5% of holders exit simultaneously.
4. **Tag Look-Through `risk_roots`:** Never evaluate `S_struct` on token tickers alone. Expand every lego into its underlying asset, protocol, collateral, and oracle roots inside `RiskCore`.
5. **Watch the Market Powder Keg (`market_stress.py`):** The function maps caller-supplied leverage, funding, spread, and liquidation-distance inputs to a stress multiplier (default range `1.0x–3.0x`). Data quality and predictive value are not guaranteed. The paper runner uses a fixed `0.15` liquidation-distance input and prior accepted-spread history; it does not observe liquidation walls. The multiplier influences new-risk checks but does not automatically reduce an existing position.
