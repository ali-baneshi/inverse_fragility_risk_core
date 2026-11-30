# 02 — Architecture, Design Tradeoffs & Evolution

This document records the design and its evolution. It is not a production certification: runtime gaps and current verification status are in `docs/PRODUCTION_READINESS_PLAN.md`. The modeled factors do not guarantee limits on losses, prevent venue liquidations, or guarantee strategy outcomes.

---

## 1–2. Design constraints and tradeoffs

The core uses asymmetric volatility, price-survival and structural-concentration checks rather than predicting a complete loss distribution. Same-side risk is aggregated conservatively and opposite-side hedge credit is limited; this may under-credit diversification. In-flight reservations bridge approval and fill; a telemetry lease blocks new risk when supplied state expires. Reduce-only intent approval does not guarantee that a venue actually reduces a position.

Canary probation, a trailing floor and asymmetric configuration timing limit modeled risk without guaranteeing strategy-edge preservation. Paper fills do not measure real slippage. Automatic position TTL and strategy allocation are deliberately outside the agnostic core; virtual sleeves do not isolate custody, global faults or venue exposure. These admission checks do not guarantee bounded losses or automatically flatten existing positions.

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

Valid `reduce_only` bypasses core risk and clock gates, not sidecar integrity halts or exchange execution. Approved orders reserve capacity until `on_fill` or `on_cancel`; direct `RiskCore` access requires external synchronization, and `SidecarEngine` serializes only cooperating calls through that engine. Reconciliation mismatch gates entries with `RECONCILIATION_MISMATCH_HALT`. Sidecar checkpoints use temporary-file replacement and `fsync`; reload clears `last_snapshot_ts`, and the paper broker is not included atomically. Intent and snapshot numeric fields are range- and finiteness-checked. Tightening applies immediately, loosening is timelocked (24h default), and `record_capital_flow` rescales floor/EMA. See the API reference for exact validation and recovery boundaries.

Backdated snapshots, new fills, capital flows and config requests fail the high-water check, subject to the retry exceptions in the API reference. Price capacity first adds to the smaller side at `hedge_alpha * sigma` until sides meet, then at `sigma`; Canary subtracts committed sleeve exposure and respects capacity. The sidecar audits before replacing the checkpoint. Verification drills do not establish unattended production readiness. Exact APIs, identity and clock boundaries, accounting, recovery and paper assumptions are in `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

---

## 5. Verifiable Proof-of-Risk & On-Chain Enforcement

### Off-Chain Tamper-Evident Audit Chain (`sidecar.py` + `forensics.py`)
The sidecar verifies the existing chain at startup, not before each append, so concurrent modifications may remain undetected until forensics or restart. Forensics requires valid `hash` and `prev_hash` on every nonempty record and rejects malformed or modified records. Audit JSON represents non-finite decisions such as reduce-only `S_price = Infinity` as strings. An independently trusted external anchor could help detect modification or truncation before that anchor; the repository does not provide one. See the sidecar reference for state binding, migration, failure ambiguity and the limits of unkeyed hashes.

### On-Chain Guard Blueprint (`ExAnteRiskGuard.sol`)
`ExAnteRiskGuard.sol` illustrates an **Off-Chain Secret Alpha + On-Chain Survival Gate** pattern; it does not close the root-bypass or exchange-truth gaps on its own:
- Strategy logic can remain off-chain, but calls and `TradeApproved` events disclose submitted trade parameters. The contract does not transfer custody; assigning the same address to owner and operator also grants that address owner privileges.
- `S_price`, `S_struct`, `reduceOnly`, `StaleOracle`, immutable `coldVault` destination, and the **48-hour Ulysses Timelock** are enforced in integer Solidity math on-chain.
- **Mainnet Production Caveats:** Before deploying real funds, `ExAnteRiskGuard.sol` must read equity/volatility directly from manipulation-resistant on-chain oracles (Chainlink/Pyth + TWAP) instead of operator-supplied arguments, verify post-transaction exposure deltas on `reduceOnly` calls, and undergo a full security audit with Foundry invariant tests.

The checked-in contract is narrower than the Python core. Its structural check covers only `venueExposure` and `assetExposure`; it does not implement collateral or `risk_roots` look-through. Its `totalEquity`, `oracleSigmaBps`, and timestamp arguments are operator-supplied. `requestVaultSweep` and `executeVaultSweep` update bookkeeping and emit events; neither transfers tokens. The `positionExposure` registry aggregates entry notional and entry dollar-vol by `(venue, asset, side)`. A partial reduction removes a proportionate amount of that recorded dollar-vol, rounded down; a full reduction removes the remainder, regardless of the supplied closing sigma. Existing recorded exposure is not revalued when volatility changes, and these aggregate records do not verify actual venue positions or individual lots. Solidity arithmetic, authorization, or invalid inputs can still make a reduction revert. These are blueprint limitations, not claims of trustless production enforcement. The audit hardening added owner-only `raiseSurvivalFloor` (immediate, tightening-only), `cancelVaultSweep` plus a `StaleVaultSweep` guard that refuses to execute a sweep queued against a since-ratcheted floor, a `reduceOnly` oversize revert, a configurable `hedgeAlphaBps` (loosening timelocked, tightening immediate), a timelocked `maxOracleAge` loosening path, a zero-address-rejecting `setVenueApproval` that emits `VenueApprovalUpdated`, and two-step `transferOwnership` / `acceptOwnership`. These changes do not replace on-chain oracle, execution, or custody work.
