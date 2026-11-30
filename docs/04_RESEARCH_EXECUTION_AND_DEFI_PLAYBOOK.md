# 04 — The Four-Pillar Playbook: Structural Edge, Microstructure, Research & DeFi

Risk management alone cannot create positive expectation ($\mu > 0$). Profitability requires four interlocking pillars working together.

This is a research playbook, not a verified trading strategy or deployment guarantee. Numeric rules and historical examples are hypotheses or heuristics, not claims that the current paper runner enforces them. Virtual sleeves do not isolate shared venues or global faults; see `docs/PRODUCTION_READINESS_PLAN.md` for current limitations.

---

## Pillar 1 — Non-Predictive Structural Edges ("Forced Flow")

**Forced flow** is one source of research hypotheses: counterparties may trade because leverage, mechanical rules, fear, or liquidity fragmentation compel them to transact. It does not by itself establish a durable or positive net edge:

1. **Leverage Rental (Funding Carry & Basis):** Spot/perpetual carry may collect positive funding, but funding can reverse and basis, execution, and venue costs can dominate it.
   - *Payoff Shape:* **Concave** (steady income; exposed to short-leg squeeze, negative funding, basis snap, exchange risk).
2. **Liquidation Cascade Reversion:** Forced liquidations may produce dislocations; a subsequent reversion is a hypothesis, not a guaranteed outcome.
   - *Risk:* A dislocation can persist or become an asset collapse rather than reverse.
3. **Behavioral Trend / Momentum:** Delayed capital and attention flows are a possible trend hypothesis; execution, gaps, and whipsaws can negate it.
   - *Payoff Shape:* Depends on the strategy and market; crisis profits are not guaranteed.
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
- **Adverse Selection on Passive Limit Orders:** Fill probability and subsequent returns can differ systematically between filled and unfilled signals (see Experiment 5).
- **Close-Price & Queue-Position Illusion:** Backtesting on candle closes ignores bid-ask spread and back-of-queue toxicity (being filled at the back of the queue usually means informed flow is breaking the level).
- **MEV Sandwiching & Stop Hunting:** Public mempool transactions get front-run/sandwiched up to your slippage tolerance; clustered retail stop/liquidation zones attract liquidity sweeps.

### Practical Survival Rules
1. **Time-Scale Separation:** Longer horizons may change the ratio of expected movement to costs, but neither magnitude nor net profitability is guaranteed.
2. **Friction Screen:** Compare mean per-trade returns with round-trip fees, spread, and slippage; a `5×–10×` threshold is a proposed heuristic, not a verified cutoff.
3. **Fill-Bias Audit:** Compare hypothetical returns of *unfilled* signals against *filled* trades, accounting for selection and execution costs. A difference can suggest adverse selection; it does not establish that market orders will improve results.
4. **Footprint Concealment:** Slice larger orders over time (TWAP) and route DeFi swaps through private / MEV-protected RPCs.

---

## Pillar 4 — The 5-Stage Anti-Self-Deception Research Loop

Never deploy a strategy without passing all five gates in order:

1. **Single-Sentence Causal Hypothesis (Before Touching Data):** State clearly *who* the counterparty is and *why* they are forced to pay this edge. No mechanism = no backtest.
2. **Lock the Holdout Vault (70/30 Split):** Seal the most recent 30% of history untouched. Conduct all exploration strictly on the first 70%, and honestly log the total trial count `M` (every failed variation counts).
3. **Plateau & Stress Survival (On the 70% In-Sample):**
   - Shift parameters `±30%` to examine sensitivity; a broad plateau is not proof of an edge.
   - Double fees & slippage (`2×` friction) — if PnL turns negative, kill the idea.
   - Test unmodified on 2 sibling assets.
   - Strip the top 3–5 best trades to assess concentration; a sign change is not by itself proof of luck.
4. **One-Shot Holdout + Pre-Flight X-Ray:** Run the frozen strategy **once** on the locked 30% vault and feed its returns plus honest `M` into `cli.py xray`. If it fails, **do not tweak and re-test on the same vault**.
5. **Cold-Start Canary & Forensics:** Consider the modeled Canary cap and inspect fills, bias, and `audit.jsonl` before increasing risk. Paper fills cannot measure real slippage, and `safe_left_f` is not a hard position cap.

---

## DeFi Systemic Risk Checklist

When deploying into DeFi (AMM pools, lending protocols, LST/LRT/yield legos):

1. **Estimate LVR and costs:** Simple continuous-market models can produce LVR terms proportional to variance, but range, price process, fees, arbitrage, and units matter. Neither a heuristic formula nor quoted fees establish profitable liquidity provision.
2. **Calculate Stacked Leverage:** Model the actual collateral and borrowing flows. Four factors of `1.8` multiply to about `10.5`, but not every lending loop has that structure.
3. **Measure Exit Liquidity:** Compare leveraged supply with executable liquidity under explicit simultaneous-exit scenarios; the result is not a forecast or a guaranteed loss bound.
4. **Tag Look-Through `risk_roots`:** Never evaluate `S_struct` on token tickers alone. Expand every lego into its underlying asset, protocol, collateral, and oracle roots inside `RiskCore`.
5. **Watch the Market Powder Keg (`market_stress.py`):** The function maps caller-supplied leverage, funding, spread, and liquidation-distance inputs to a stress multiplier (default range `1.0x–3.0x`). Data quality and predictive value are not guaranteed. The paper runner uses a fixed `0.15` liquidation-distance input and prior accepted-spread history; it does not observe liquidation walls. The multiplier influences new-risk checks but does not automatically reduce an existing position.
