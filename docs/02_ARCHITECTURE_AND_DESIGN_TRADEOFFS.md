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
- $H$: Expected holding horizon in days (scales risk smoothly across intraday vs. multi-day swing horizons).
- $M_{\text{stress}} \ge 1.0$: Optional external market-fragility multiplier (default `1.0`; e.g., populated by `market_stress.py`).
- Before an asset has an observation, its daily base is `max(0.05, vol_floor)`. On the first observation, both estimates initialize to `max(abs(return), vol_floor)` rather than applying the recurrences above.

Volatility estimates use stripped, uppercased asset identities, matching structural asset identity. Snapshot return maps reject duplicate canonical identities. Legacy state aliases are merged at load by taking the maximum of each fast and slow estimate; this may temporarily restrict sizing but avoids discarding a higher stored estimate.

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
   This catches hidden DeFi composability overlap (e.g., `ETH_PERP` on Binance/USDT + `stETH` on a DEX/USDC sharing `root:ETH`). Before reserving a new entry, the core checks the unrounded post-decision ratio across all domains. An existing breach in an unrelated domain also blocks new entries; validated `reduce_only` intents still bypass the gate. Floating-point boundary cases can be rejected rather than resized.

---

## 4. Guards Against Six Failure Modes

| Failure Trap | What Goes Wrong in Real Bots | Defense Built Into `RiskCore` |
| :--- | :--- | :--- |
| **1. Burning-Building Trap** | Stale telemetry or breached caps block closing an existing position. | **Rule 0:** a validated `reduce_only` intent bypasses risk gates; exchange execution is not guaranteed. |
| **2. Concurrency Burst** | A bug fires 20 orders in 10ms before exchange confirms fills; risk engine thinks account is empty. | **In-Flight Reservation:** Approved orders immediately reserve capacity until `on_fill` or `on_cancel`. |
| **3. Split-Brain / Ledger Drift** | Unlogged funding, manual trades, or rogue bots cause virtual sleeves to diverge from exchange balance. | **Reconciliation Guard:** `on_snapshot` halts new entries (`RECONCILIATION_MISMATCH_HALT`) if drift exceeds `max_recon_drift` (default `2%`). The paper broker supplies an independently calculated model ledger, not exchange truth; a zero reported gap does not establish crash-safe recovery. |
| **4. Crash Amnesia** | Bot crashes mid-drawdown and restarts with fresh memory, forgetting `Floor` and `Canary`. | Sidecar checkpoint writes use a temporary file, `fsync`, and replacement; the core reloads with `last_snapshot_ts = None`. This does not atomically include the paper broker. |
| **5. NaN / Inf Poisoning** | Indicator divide-by-zero passes `NaN` notional; IEEE-754 comparisons evaluate `False`, bypassing gates! | **Finiteness Guard:** Numeric inputs are checked for finiteness and their applicable ranges. |
| **6. Operator Tilt & External Withdrawals** | Panicked operator loosens rules at 3 AM; or withdrawing profits triggers false drawdown/Canary. | **Ulysses Timelock** (immediate tightening; configurable loosening delay, 24h by default) + **`record_capital_flow`** (rescales `Floor`/`EMA` for external flows). |

Inputs are validated for finite values, ranges, identities and timestamps. Invalid snapshot, fill or capital-flow content, or authenticated and scoped malformed framing, attempts a sticky fault and rejection audit; authentication, scope and header-size failures occur earlier. Close, capital-flow and non-close cashflow streams deduplicate only their latest identical sequenced event; new producer identities can evade this boundary. A capital flow gates new risk pending reconciliation but cannot revoke already-approved venue orders: adapters must cancel and reconcile those orders and record actual fills.

Closing requires a recorded position and a snapshot accepted since startup; a close cannot consume an opening reservation, but other reservations may exist. A full close must exactly release leg and final sleeve marks; partial releases cannot cross zero. Adapters supply and reconcile execution truth. Backdated snapshots, new fills, capital flows and config requests fail the high-water check, but identical latest close and capital-flow retries return first; cashflow retries do not. Canary timing and pending-config activation use accepted snapshots. Price capacity first adds to the smaller side at `hedge_alpha * sigma` until sides meet, then at `sigma`.

Core total equity is `max(0, sum(equity + min(0, unrealized_pnl)))` without confirmed equity, or its nonnegative minimum with confirmed equity. Canary subtracts committed sleeve exposure, respects capacity, stamps entry using `max(last_snapshot_ts, fill_timestamp)`, and unlocks using snapshot time; unlock resets its floor to `max(canary_floor_ratio, initial_floor_ratio) * equity` and EMA to current positive equity. Reduce-only sizing preserves sub-cent dust without rounding above the request.

A sidecar audits before replacing the core checkpoint; I/O failure latches an integrity halt. It detects audit/checkpoint mismatch on restart, but an invisible failed write or a failure after publication remains ambiguous. These properties rely on functioning `fsync` and locking and do not atomically include the paper broker. An ordinary sticky fault requires acknowledgment; unresolved insolvency, unverified legacy equity or unconfirmed legacy close or capital history cannot be acknowledged away.

The paper adapter simulates displayed-depth fills and fees, not venue truth, queue position, liquidation or finalized funding. Clocks and venue timestamps must be trustworthy; an independent broker ledger is not atomic with the core. Verification drills do not establish unattended production readiness. Exact APIs, rejection details, recovery and model boundaries are in `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

---

## 5. Verifiable Proof-of-Risk & On-Chain Enforcement

### Off-Chain Tamper-Evident Audit Chain (`sidecar.py` + `forensics.py`)
Every new event persisted by `SidecarEngine` to `audit.jsonl` embeds `prev_hash`, a canonical SHA-256 `state_hash` of the core checkpoint content excluding `_sidecar`, and the event's canonical `SHA-256` digest (`hash`). Startup compares the last event's state digest and hash with the checkpoint. Prior audit histories without a state digest are readable by forensics but halt the sidecar rather than being silently migrated. An independently trusted external anchor could help detect modification or truncation before that anchor; this repository does not perform anchoring, and an unkeyed chain alone does not authenticate the writer or prevent coordinated history and state rewrites or rollback to an earlier matching pair.

The sidecar verifies the existing chain before it appends a new event and refuses to start against a tampered log. Forensics requires every non-empty record to contain a valid `hash` and `prev_hash`; missing hashes, malformed JSON, broken links, and modified bodies all mark the chain invalid. Audit serialization is strict JSON, with non-finite decision values such as the intentional `S_price = Infinity` on reduce-only exits represented as explicit strings rather than non-standard JSON literals.

### On-Chain Guard Blueprint (`ExAnteRiskGuard.sol`)
`ExAnteRiskGuard.sol` illustrates an **Off-Chain Secret Alpha + On-Chain Survival Gate** pattern; it does not close the root-bypass or exchange-truth gaps on its own:
- Strategy logic can remain off-chain, but calls and `TradeApproved` events disclose submitted trade parameters. The contract does not transfer custody; assigning the same address to owner and operator also grants that address owner privileges.
- `S_price`, `S_struct`, `reduceOnly`, `StaleOracle`, immutable `coldVault` destination, and the **48-hour Ulysses Timelock** are enforced in integer Solidity math on-chain.
- **Mainnet Production Caveats:** Before deploying real funds, `ExAnteRiskGuard.sol` must read equity/volatility directly from manipulation-resistant on-chain oracles (Chainlink/Pyth + TWAP) instead of operator-supplied arguments, verify post-transaction exposure deltas on `reduceOnly` calls, and undergo a full security audit with Foundry invariant tests.

The checked-in contract is narrower than the Python core. Its structural check covers only `venueExposure` and `assetExposure`; it does not implement collateral or `risk_roots` look-through. Its `totalEquity`, `oracleSigmaBps`, and timestamp arguments are operator-supplied. `requestVaultSweep` and `executeVaultSweep` update bookkeeping and emit events; neither transfers tokens. The `positionExposure` registry aggregates entry notional and entry dollar-vol by `(venue, asset, side)`. A partial reduction removes a proportionate amount of that recorded dollar-vol, rounded down; a full reduction removes the remainder, regardless of the supplied closing sigma. Existing recorded exposure is not revalued when volatility changes, and these aggregate records do not verify actual venue positions or individual lots. Solidity arithmetic, authorization, or invalid inputs can still make a reduction revert. These are blueprint limitations, not claims of trustless production enforcement. The audit hardening added owner-only `raiseSurvivalFloor` (immediate, tightening-only), `cancelVaultSweep` plus a `StaleVaultSweep` guard that refuses to execute a sweep queued against a since-ratcheted floor, a `reduceOnly` oversize revert, a configurable `hedgeAlphaBps` (loosening timelocked, tightening immediate), a timelocked `maxOracleAge` loosening path, a zero-address-rejecting `setVenueApproval` that emits `VenueApprovalUpdated`, and two-step `transferOwnership` / `acceptOwnership`. These changes do not replace on-chain oracle, execution, or custody work.
