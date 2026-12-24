# 02 — Architecture, Design Tradeoffs & Evolution

This document describes implemented behavior and its limits. The
[readiness assessment](PRODUCTION_READINESS_PLAN.md) is historical.
For current operating constraints use the [operator guide](05_API_CLI_AND_OPERATIONS_GUIDE.md).
Modeled limits do not cap realized losses or prevent liquidation.

## Runtime architecture and trust boundaries

```text
CSV -> cli.py xray (xray.py + deployment.py) -> optional plan.json
deployable plan + initial sleeve balances -> cli.py init -> state
adapter -> sidecar HTTP -> SidecarEngine -> RiskCore -> decision/reservation
public HTTPS -> HyperliquidPublicClient -> PaperSession -> SidecarEngine/RiskCore
                                           |                |
                                    simulated broker   audit + checkpoint
                                           |                |
                                    ticks/fill evidence  forensics.py
```

**Verified in code:** These are alternative paths. CLI evaluation saves state without audit or fill/cancel. Sidecar serializes mutations, locks state/audit/commit paths, writes a durable `.commit` intent marker, then appends audit and publishes the checkpoint; paper calls it in-process with a separate broker. A sleeve needs a snapshot before new risk passes the lease. Approval reserves capacity until reported fill or cancellation; snapshots and flows update state. Sequenced event deduplication is bounded. Restart checks audit/checkpoint binding and refuses any remaining commit marker; ordinary faults need reconciliation and acknowledgement, while integrity faults restrict mutations. Contracts: `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

**Modeling assumption:** Adapters provide truthful data, identities and risk roots. Sample volatility may not represent future daily volatility; displayed depth may not be fillable.

**Out of scope / not guaranteed:** Core cannot verify venue truth or force execution. HTTP is plaintext, locks cover cooperating processes, and hashes cannot authenticate or prevent coordinated rollback. The commit marker makes ambiguous writes explicit and fail-closed, but it does not make the two files a distributed transaction or authenticate a writer. Changed identities can defeat deduplication. Paper broker/core recovery is not atomic, paper cannot resume, and funding, feed or shutdown failures can halt exposed. Logs and temporary summary storage grow on disk.

---

## Decision lifecycle

| Stage | Evidence created | What remains unknown |
| --- | --- | --- |
| Preflight | X-Ray diagnostics and a blocked, Canary or active plan | Whether a future opportunity has an edge |
| Admission | Decision and, for approved new risk, an in-flight reservation | Whether an external order exists or will fill |
| Settlement | Reported fill, cancellation, cashflow or close updates | Whether caller reports match a venue |
| Reconciliation | Snapshot, modeled exposures and discrepancy checks | Whether omitted external positions or orders exist |
| Recovery | Local state and audit linkage; paper broker checkpoint where available | Whether external execution can safely resume |

The example pipeline consumes the same deployment policy as the CLI;
production modules do not need to run the demo. A blocked plan can carry
default configuration values for serialization. Its `deploy` flag controls
eligibility; those values are not permission to trade. An explicitly
unscreened research policy is a diagnostic, never a substitute deployment.

Historical replay calls the sidecar in-process. Synthetic active-risk paths
exercise the kernel without a venue. The read-only collectors record public
observations without running a broker. The paper runner maintains its own
simulated cash and position ledger. Its `broker.json` checkpoint is separate
from the sidecar commit; a process crash can leave the two out of sync.

## Design constraints and tradeoffs

The core uses asymmetric volatility, price-survival and concentration checks, not a complete loss distribution. Same-side risk is aggregated; limited hedge credit may under-credit diversification. Reservations bridge approval and fill; a telemetry lease gates new risk. Reduce-only approval does not guarantee venue reduction.

Canary probation, trailing floors and asymmetric configuration timing do not guarantee edge. Paper fills do not measure real slippage. Automatic position TTL and allocation are outside the core; virtual sleeves do not isolate custody, global faults or venue exposure. Admission checks cannot bound losses or flatten positions.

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

**Out of scope / not guaranteed:** These are not continuous portfolio invariants: price moves, changed volatility or equity, stale or inaccurate inputs, execution slippage, and independently executed trades can breach them after approval. A `reduce_only` intent must match a recorded position by sleeve, asset, venue, collateral and opposing side, then bypasses ordinary core checks; a sidecar integrity halt still blocks unmatched reductions. The core neither controls exchange execution nor guarantees actual losses or liquidation distance.
1. **Price Survival Factor (per virtual strategy sleeve):**
   $$\text{Equity}_{\text{eff}} = \text{Equity}_{\text{realized}} + \min(0,\; \text{UnrealizedPnL})$$
   $$\text{Cushion} = \max\big(0,\; \text{Equity}_{\text{eff}} - \text{Floor}\big)$$
   $$S_{\text{price}} = \frac{\text{Cushion}}{V_{\text{portfolio}}} \;\ge\; S_{\text{price,min}}$$
   Notice the **conservative mark-to-market asymmetry**: negative unrealized PnL shrinks `Cushion` when a snapshot is accepted, whereas positive unrealized PnL does not inflate `Cushion`. Completed-trade fills outside Canary update `ema_equity = max(0, 0.97 * ema + 0.03 * equity)` and can raise the floor, unless adverse slippage first restarts Canary. Canary unlock and recorded capital flows can separately reset or rescale the floor; inputs remain adapter-supplied.

   If the floor exceeds effective equity, external deposits first repair that dollar deficit; only the excess contributes a new floor allocation. The ledger tracks recovery flows so withdrawing the deposit cannot erase the pre-existing floor. A vault sweep is an externally confirmed withdrawal, not an asset transfer performed by this software. Capital flows require reconciliation before new risk.

2. **Look-Through Structural Bulkhead (across the entire portfolio):**
   Every position expands into a set of fault-domain keys, including its implicit asset root:
   $$K(p) = \{\text{asset}:a,\; \text{venue}:v,\; \text{coll}:c,\;\text{root}:a\} \cup \{\text{root}:r \mid r \in p.\text{risk\_roots}\}$$
   $$S_{\text{struct}} = \max_{k} \left(\frac{\sum_{p:\, k \in K(p)} N_p}{\text{Total Equity}}\right) \;\le\; S_{\text{struct,max}}$$
   This catches hidden DeFi composability overlap (e.g., `ETH_PERP` on Binance/USDT + `stETH` on a DEX/USDC sharing `root:ETH`). See the core API reference for post-decision and floating-point boundary checks.

---

## 4. Capacity and operational guards

Price capacity first adds to the smaller side at `hedge_alpha * sigma` until sides meet, then at `sigma`; Canary subtracts committed sleeve exposure and respects capacity. Synchronization, clock and retry exceptions, reservation settlement, snapshot validation, reconciliation, timelocks, audit-before-checkpoint, persistence and paper-broker limitations are specified in `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`. These drills do not establish unattended readiness.

---

## 5. Verifiable Proof-of-Risk & On-Chain Enforcement

### Off-Chain Tamper-Evident Audit Chain (`sidecar.py` + `forensics.py`)
The sidecar verifies the chain at startup, not before each append; concurrent modifications may remain undetected until forensics or restart. A trusted external anchor could help detect earlier modification or truncation; none is provided. Audit JSON represents non-finite decisions such as reduce-only `S_price = Infinity` as strings. Chain validation, state binding and limitations: the sidecar reference.

### On-Chain Guard Blueprint (`ExAnteRiskGuard.sol`)
`ExAnteRiskGuard.sol` illustrates an **Off-Chain Secret Alpha + On-Chain Survival Gate** pattern; it does not close the root-bypass or exchange-truth gaps on its own:
- Strategy logic can remain off-chain, but calls and `TradeApproved` events disclose submitted trade parameters. The contract does not transfer custody; assigning the same address to owner and operator also grants that address owner privileges.
- `S_price`, `S_struct`, `reduceOnly`, `StaleOracle`, immutable `coldVault` destination, and the **48-hour Ulysses Timelock** are enforced in integer Solidity math on-chain.
- **Not deployment-ready:** Independent price/equity inputs, verified `reduceOnly` exposure changes and a security audit are necessary, not sufficient, for real funds.

The contract's structural check covers only `venueExposure` and `assetExposure`, not collateral or `risk_roots`. `totalEquity`, per-asset sigma and timestamps are operator-supplied. `requestVaultSweep` and `executeVaultSweep` only update bookkeeping and emit events. It tracks open long and short notional per asset and recalculates dollar-volatility from current marks and the current volatility floor; active marks must be fresh for new risk. Exposure and reductions do not verify venue positions or individual lots. The active asset and venue sets are bounded. Arithmetic, authorization or invalid inputs can still make reductions revert. The blueprint has owner-only immediate tightening via `raiseSurvivalFloor`, `cancelVaultSweep` and a `StaleVaultSweep` guard for a since-ratcheted floor, an oversized `reduceOnly` revert, configurable `hedgeAlphaBps` (loosening timelocked, tightening immediate), timelocked `maxOracleAge` loosening, zero-address-rejecting `setVenueApproval` with `VenueApprovalUpdated`, and two-step `transferOwnership` / `acceptOwnership`. None replaces oracle, execution or custody work.
