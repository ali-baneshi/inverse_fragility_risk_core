# 02 — Architecture, Design Tradeoffs & Evolution

This document records the design and its evolution. It is not a production certification: runtime gaps and current verification status are in `docs/PRODUCTION_READINESS_PLAN.md`. The modeled factors do not guarantee limits on losses, prevent venue liquidations, or guarantee strategy outcomes.

---

## 1–2. Design constraints and tradeoffs

The core uses asymmetric volatility, price-survival and structural-concentration checks rather than a complete loss distribution. Same-side risk is aggregated conservatively; limited opposite-side hedge credit may under-credit diversification. Reservations bridge approval and fill; a telemetry lease gates new risk. Reduce-only approval does not guarantee venue reduction.

Canary probation, trailing floors and asymmetric configuration timing do not guarantee edge preservation. Paper fills do not measure real slippage. Automatic position TTL and allocation are outside the core; virtual sleeves do not isolate custody, global faults or venue exposure. Admission checks cannot bound losses or automatically flatten positions.

The original design exploration is preserved at `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md`.

---

## 3. Core Mathematical Specification (`risk_core.py`)

### 3.1 Fast-Attack, Slow-Release Volatility ($\sigma_{\text{eff}}$)
For each asset $a$, after observing daily absolute return $r_t = |R_{a,t}|$:
$$\sigma_{\text{fast}} \leftarrow 0.40\,r_t + 0.60\,\sigma_{\text{fast}}$$
$$\sigma_{\text{slow}} \leftarrow 0.05\,r_t + 0.95\,\sigma_{\text{slow}}$$
$$\sigma_{\text{eff}}(a, H) = \max\big(\sigma_{\text{fast}},\; \sigma_{\text{slow}},\; \sigma_{\text{floor}}\big) \times M_{\text{stress}} \times \sqrt{\max(H,10^{-4})}$$
- $H$: Positive, finite, non-boolean holding horizon in days; `sigma_eff` floors values below `1e-4` to that value.
- $M_{\text{stress}} \ge 1.0$: Optional external market-fragility multiplier (default `1.0`; e.g., populated by `market_stress.py`).
- Before an asset has an observation, its daily base is `max(0.05, vol_floor)`. On the first observation, both estimates initialize to `max(abs(return), vol_floor)` rather than applying the recurrences above.

Volatility estimates use canonical asset identities; legacy alias merging and duplicate rejection are specified in the core API reference in `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`. Maximum-based merging can temporarily restrict sizing.

### 3.2 Heuristic Portfolio Dollar-Volatility Aggregation
$$V_{\text{long}} = \sum_{i \in \text{Long}} N_i\,\sigma_{\text{eff}}(a_i, H_i), \qquad V_{\text{short}} = \sum_{j \in \text{Short}} N_j\,\sigma_{\text{eff}}(a_j, H_j)$$
$$V_{\text{portfolio}} = \max(V_{\text{long}}, V_{\text{short}}) + \alpha \cdot \min(V_{\text{long}}, V_{\text{short}}) \qquad (\alpha_{\text{default}} = 0.25)$$

### 3.3 The Two Entry Checks

**Verified in code:** For a new-risk evaluation with a valid snapshot and no blocking fault, the gate calculates capacity using these modeled bounds and reserves the approved amount. Existing positions and reservations participate in the calculation. The thresholds and hedge weight are configurable.

**Modeling assumption:** The price factor aggregates same-side dollar-volatility and applies a configurable residual weight to the smaller opposite-side bucket; it is not a full joint return or liquidation model.

**Out of scope / not guaranteed:** These are not continuous portfolio invariants: price moves, changed volatility or equity, stale or inaccurate inputs, execution slippage, and independently executed trades can breach them after approval. Validated `reduce_only` intents bypass these core checks, but a sidecar integrity halt blocks evaluation. The core neither controls exchange execution nor guarantees actual losses or liquidation distance.
1. **Price Survival Factor (per virtual strategy sleeve):**
   $$\text{Equity}_{\text{eff}} = \text{Equity}_{\text{realized}} + \min(0,\; \text{UnrealizedPnL})$$
   $$\text{Cushion} = \max\big(0,\; \text{Equity}_{\text{eff}} - \text{Floor}\big)$$
   $$S_{\text{price}} = \frac{\text{Cushion}}{V_{\text{portfolio}}} \;\ge\; S_{\text{price,min}}$$
   Notice the **conservative mark-to-market asymmetry**: negative unrealized PnL shrinks `Cushion` when a snapshot is accepted, whereas positive unrealized PnL does not inflate `Cushion`. Completed-trade fills outside Canary update `ema_equity = max(0, 0.97 * ema + 0.03 * equity)` and can raise the floor, unless adverse slippage first restarts Canary. Canary unlock and recorded capital flows can separately reset or rescale the floor; inputs remain adapter-supplied.

2. **Look-Through Structural Bulkhead (across the entire portfolio):**
   Every position expands into a set of fault-domain keys, including its implicit asset root:
   $$K(p) = \{\text{asset}:a,\; \text{venue}:v,\; \text{coll}:c,\;\text{root}:a\} \cup \{\text{root}:r \mid r \in p.\text{risk\_roots}\}$$
   $$S_{\text{struct}} = \max_{k} \left(\frac{\sum_{p:\, k \in K(p)} N_p}{\text{Total Equity}}\right) \;\le\; S_{\text{struct,max}}$$
   This catches hidden DeFi composability overlap (e.g., `ETH_PERP` on Binance/USDT + `stETH` on a DEX/USDC sharing `root:ETH`). See the core API reference for post-decision and floating-point boundary checks.

---

## 4. Guards Against Six Failure Modes

Price capacity first adds to the smaller side at `hedge_alpha * sigma` until sides meet, then at `sigma`; Canary subtracts committed sleeve exposure and respects capacity. Synchronization, clock and retry exceptions, reservation settlement, snapshot validation, reconciliation, timelocks, audit-before-checkpoint, persistence and paper-broker limitations are specified in `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`. These drills do not establish unattended readiness.

---

## 5. Verifiable Proof-of-Risk & On-Chain Enforcement

### Off-Chain Tamper-Evident Audit Chain (`sidecar.py` + `forensics.py`)
The sidecar verifies the existing chain at startup, not before each append; concurrent modifications may remain undetected until forensics or restart. An independently trusted external anchor could help detect modification or truncation before that anchor; none is provided. Audit JSON represents non-finite decisions such as reduce-only `S_price = Infinity` as strings. Chain validation, state binding and limitations: the sidecar reference.

### On-Chain Guard Blueprint (`ExAnteRiskGuard.sol`)
`ExAnteRiskGuard.sol` illustrates an **Off-Chain Secret Alpha + On-Chain Survival Gate** pattern; it does not close the root-bypass or exchange-truth gaps on its own:
- Strategy logic can remain off-chain, but calls and `TradeApproved` events disclose submitted trade parameters. The contract does not transfer custody; assigning the same address to owner and operator also grants that address owner privileges.
- `S_price`, `S_struct`, `reduceOnly`, `StaleOracle`, immutable `coldVault` destination, and the **48-hour Ulysses Timelock** are enforced in integer Solidity math on-chain.
- **Mainnet Production Caveats:** Before deploying real funds, `ExAnteRiskGuard.sol` must read equity/volatility directly from manipulation-resistant on-chain oracles (Chainlink/Pyth + TWAP) instead of operator-supplied arguments, verify post-transaction exposure deltas on `reduceOnly` calls, and undergo a full security audit with Foundry invariant tests.

The contract's structural check covers only `venueExposure` and `assetExposure`, not collateral or `risk_roots`. `totalEquity`, `oracleSigmaBps` and timestamps are operator-supplied. `requestVaultSweep` and `executeVaultSweep` only update bookkeeping and emit events. `positionExposure` aggregates entry notional and dollar-vol by `(venue, asset, side)`. A partial reduction removes proportional recorded dollar-vol rounded down; a full reduction removes the remainder regardless of closing sigma. Exposure is not revalued with volatility and does not verify venue positions or individual lots. Arithmetic, authorization or invalid inputs can still make reductions revert. The blueprint has owner-only immediate tightening via `raiseSurvivalFloor`, `cancelVaultSweep` and a `StaleVaultSweep` guard for a since-ratcheted floor, an oversized `reduceOnly` revert, configurable `hedgeAlphaBps` (loosening timelocked, tightening immediate), timelocked `maxOracleAge` loosening, zero-address-rejecting `setVenueApproval` with `VenueApprovalUpdated`, and two-step `transferOwnership` / `acceptOwnership`. None replaces oracle, execution or custody work.
