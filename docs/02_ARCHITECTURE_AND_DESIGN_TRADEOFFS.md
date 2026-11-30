# 02 — Architecture, Design Tradeoffs & Evolution

This document records the design and its evolution. It is not a production certification: runtime gaps and current verification status are in `docs/PRODUCTION_READINESS_PLAN.md`. The modeled factors do not guarantee limits on losses, prevent venue liquidations, or guarantee strategy outcomes.

---

## 1. The Four Fundamental Design Problems & Constraints

Before writing a single line of code, we dissected four core problems and locked explicit constraints around their tradeoffs:

| Problem | Core Failure Mode of Naive Solutions | Constraint Locked | Tradeoff Accepted |
| :--- | :--- | :--- | :--- |
| **1. Universal Unit of Risk** | Stop-loss distance can be gamed with tight stops and fails on gaps; raw vol triggers Minsky traps in calm markets; VaR has window cliffs. | Use asymmetric vol $\sigma_{\text{eff}} = \max(\sigma_{\text{fast}}, \sigma_{\text{slow}}, \sigma_{\text{floor}})$ scaled by $\sqrt{\text{horizon}}$ + model-free structural caps. | Conservative capital utilization during quiet bull markets; no native Black-Scholes Greeks inside core. |
| **2. Drawdown Control vs. Whipsaw** | Continuous CPPI throttling causes Cash-Lock (Zeno's paradox); statistical decay tests fail on low trade count $N$. | Anchor `S_price` to a slowly trailing realized `Floor`, plus **Time-Gated Canary Probation** (5% real micro-size) to unlock safely without blind time-refills. | Slight re-entry lag after sudden V-shaped recoveries; accepts tiny false-unlock drag on dead strategies. |
| **3. Crisis Correlation Convergence** | Sample covariance lags crises, explodes in high dimensions ($N/T$), and is blind to exchange/collateral risk. | Drop covariance matrices entirely! Assume worst-case correlation `= 1.0` on same-side positions, partial hedge credit ($\alpha = 0.25$) on opposite sides, and explicit **Look-Through Bulkheads** (`risk_roots`). | Under-credits genuine cross-asset diversification during calm markets. |
| **4. Runtime State & Execution Reality** | Binary kill-switches liquidate at flash-crash bottoms; split-brain assumes unconfirmed orders succeeded; auto-restarts create death spirals. | **Ex-Ante gatekeeping** + confirmed-state reconciliation + `In-Flight` order reservation + always-allow `reduce_only` exits + `Fail-Closed` telemetry lease. | No automatic emergency flattening baked into core; exit policy remains the strategy/operator's explicit choice. |

---

## 2. Pruning 12 First-Principles Mechanisms Down to a Minimal Core

During exploration, we drew 12 cross-disciplinary mechanisms (networking, audio engineering, SRE, aviation, naval architecture, signal processing, biology, cryptography):

1. Risk Reservoir / Token Bucket
2. Fast-Attack, Slow-Release Audio Limiter ($\sigma_{\text{eff}}$)
3. Shadow / Canary Probation
4. Dead-Man's Telemetry Lease & Reality-Gap Slippage Brake
5. Naval Watertight Bulkheads & Worst-Case Blast Radius
6. Slew-Rate Limited Equity Base (Slow-Up, Fast-Down)
7. Time-at-Risk Position TTL
8. TCP Exponential Backoff & Friction Burn Cap
9. Structural Liquidation Safety Factor
10. Pre-Trade Friction-to-Range Gate
11. Slow Darwinian Multi-Strategy Allocation
12. Governance / Ulysses Asymmetric Timelock

### Four Hidden Conflicts Discovered When Combining Them
1. **Over-Braking Conflict:** Multiplying throttling factors ($0.5 \times 0.5 \times 0.5 = 0.125$) suffocates healthy strategies. *Fix:* Enforce constraints via `min` caps inside two orthogonal invariants (`S_price`, `S_struct`) rather than stacked multipliers.
2. **Paper-Shadow vs. Reality-Gap Conflict:** A zero-size paper shadow cannot measure realized execution slippage. Canary caps approved exposure at 5% by default, but a paper fill remains simulated and cannot establish real slippage.
3. **TTL vs. Churn Conflict:** Force-closing stale trades while the strategy still holds an entry signal creates fee-burning re-entry loops. *Fix:* Remove TTL from the agnostic core (strategy-specific).
4. **Multi-Strategy Optimizer Bloat:** Complex portfolio allocation formulas add parameters and fragility. The core tracks per-strategy `SleeveState` (`equity`, `floor`, `canary`) without an allocator; global faults and shared venue exposures are not isolated by these virtual sleeves.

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

### 3.2 Portfolio $1\sigma$ Dollar Volatility (Zero Covariance Matrix)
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
   Notice the **conservative mark-to-market asymmetry**: negative unrealized PnL shrinks `Cushion` when a snapshot is accepted, whereas positive unrealized PnL does not inflate `Cushion`. Outside Canary, completed-trade fills update `ema_equity = 0.97 * ema + 0.03 * equity` and can raise the floor. Canary unlock and recorded capital flows can separately reset or rescale the floor; inputs remain adapter-supplied.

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

The input boundary checks configurations, intents, snapshots, positions, and fills for finite values and applicable ranges, sleeve references, sides, horizons, and order identifiers. Invalid snapshot or fill content or authenticated request framing attempts a core fault and `*_rejected` audit. Authentication and header-size failures are rejected before accounting. Duplicate reservation-backed order IDs are rejected. Reservation-free non-close cashflows require producer sequences; only an identical retry of the latest event is deduplicated. Closing fills and older cashflows do not have a general exactly-once guarantee. Execution `side` determines adverse slippage: a buy (`long`) is adverse above the expected price and a sell (`short`) is adverse below it. A close requires a recorded position and a snapshot accepted since startup; it cannot consume an opening reservation. A closing fill releases its supplied marked unrealized PnL before equity is recomputed. When multiple positions are known, leg releases require adapter-supplied IDs and internally consistent per-leg marks. The core does not independently establish venue truth. Backdated snapshots, fills, and config requests are rejected against the clock high-water mark; Canary elapsed time and pending-config activation advance only with snapshots. A valid `reduce_only` intent bypasses risk gates, but the core cannot ensure that an exchange actually reduces exposure. Price capacity is solved in two linear regimes: adding to the smaller side first costs `hedge_alpha * sigma` per dollar until the sides meet, then `sigma` per dollar.

Four further asymmetries matter. First, let `ledger = max(0, sum(equity + min(0, unrealized_pnl)))`; `total_equity` is `ledger` if confirmed equity is absent and otherwise `max(0, min(confirmed_total_equity, ledger))`. Second, entering or restarting Canary stamps `max(last_snapshot_ts, fill_timestamp)`; its elapsed-time gate uses accepted snapshots. Third, Canary subtracts already-committed sleeve exposure and also respects the price and structural capacities. Fourth, `reduce_only` sizing preserves sub-cent dust and never rounds above the requested notional. The sidecar uses a monotonic local clock and advances `last_audit_hash` only after the audit file and directory are synced. Mutating routes audit first and then replace the core checkpoint; an I/O failure rolls back memory and latches an integrity halt that blocks further mutations. An audit/checkpoint mismatch is detected at startup, but a failed write without a detectable difference and an error after checkpoint publication remain ambiguous. These are filesystem-level properties under functioning `fsync` and locking, not an atomic transaction with the paper broker.

The historical `v0.2.3` work added whole-batch validation for volatility seeding, persisted reconciliation state, strict JSON state loading, and improved Canary forensics. In the current core, Canary unlock sets the floor to `max(canary_floor_ratio, initial_floor_ratio) * equity` and resets the EMA to current positive realized equity. Its return and fill-completion inputs remain adapter-supplied.

`v0.2.4` separated in-memory rollback from cold loading. A rejected route restores a captured runtime state; cold loading requires a fresh snapshot for new risk. Transient reconciliation drift and a sticky fault halt are distinct. An audited acknowledgement can clear an ordinary halt, but not unresolved insolvency or unverified legacy equity. The HTTP sidecar reads its local monotonic clock inside the engine lock. The slippage brake uses un-stressed daily volatility; this comparison does not measure unobserved market impact.

The live paper adapter (`hyperliquid_paper.py`) translates public venue books and context into generic risk inputs. It simulates fills by walking displayed depth and charging a configured fee; displayed depth is not guaranteed executable, and queue position, hidden liquidity, liquidation, and exact finalized funding are not modeled. Its independent broker cash is not atomically persisted with the core. Exchange timestamps are checked for order, frozen updates, and age relative to local receive time, but this depends on trustworthy clocks and cannot prove the underlying quotes are current. `run_all.py` includes a 6,000-step fuzzer, deterministic fault-injection drills, and offline research tests; they do not establish unattended production readiness.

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
