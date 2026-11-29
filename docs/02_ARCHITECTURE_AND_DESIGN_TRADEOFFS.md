# 02 — Architecture, Design Tradeoffs & Evolution

This document details how the architecture evolved through rigorous constraint analysis, idea pruning, conflict resolution, and adversarial hardening.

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
2. **Paper-Shadow vs. Reality-Gap Conflict:** A zero-size paper shadow never touches the live orderbook, so it cannot measure live slippage—causing false unlocks. *Fix:* Use **real micro-size Canary (`5%`)** instead of zero-size paper simulation.
3. **TTL vs. Churn Conflict:** Force-closing stale trades while the strategy still holds an entry signal creates fee-burning re-entry loops. *Fix:* Remove TTL from the agnostic core (strategy-specific).
4. **Multi-Strategy Optimizer Bloat:** Complex portfolio allocation formulas add parameters and fragility. *Fix:* **Fractal Isolation**—giving every strategy its own watertight `SleeveState` (`equity`, `floor`, `canary`) achieves Darwinian capital preservation automatically with zero optimizer code.

---

## 3. Core Mathematical Specification (`risk_core.py`)

### 3.1 Fast-Attack, Slow-Release Volatility ($\sigma_{\text{eff}}$)
For each asset $a$, after observing daily absolute return $r_t = |R_{a,t}|$:
$$\sigma_{\text{fast}} \leftarrow 0.40\,r_t + 0.60\,\sigma_{\text{fast}}$$
$$\sigma_{\text{slow}} \leftarrow 0.05\,r_t + 0.95\,\sigma_{\text{slow}}$$
$$\sigma_{\text{eff}}(a, H) = \max\big(\sigma_{\text{fast}},\; \sigma_{\text{slow}},\; \sigma_{\text{floor}}\big) \times M_{\text{stress}} \times \sqrt{H}$$
- $H$: Expected holding horizon in days (scales risk smoothly across intraday vs. multi-day swing horizons).
- $M_{\text{stress}} \ge 1.0$: Optional external market-fragility multiplier (default `1.0`; e.g., populated by `market_stress.py`).

Volatility estimates use stripped, uppercased asset identities, matching structural asset identity. Snapshot return maps reject duplicate canonical identities. Legacy state aliases are merged at load by taking the maximum of each fast and slow estimate; this may temporarily restrict sizing but avoids discarding a higher stored estimate.

### 3.2 Portfolio $1\sigma$ Dollar Volatility (Zero Covariance Matrix)
$$V_{\text{long}} = \sum_{i \in \text{Long}} N_i\,\sigma_{\text{eff}}(a_i, H_i), \qquad V_{\text{short}} = \sum_{j \in \text{Short}} N_j\,\sigma_{\text{eff}}(a_j, H_j)$$
$$V_{\text{portfolio}} = \max(V_{\text{long}}, V_{\text{short}}) + \alpha \cdot \min(V_{\text{long}}, V_{\text{short}}) \qquad (\alpha = 0.25)$$

### 3.3 The Two Invariants
1. **Price Survival Factor (per isolated strategy sleeve):**
   $$\text{Equity}_{\text{eff}} = \text{Equity}_{\text{realized}} + \min(0,\; \text{UnrealizedPnL})$$
   $$\text{Cushion} = \max\big(0,\; \text{Equity}_{\text{eff}} - \text{Floor}\big)$$
   $$S_{\text{price}} = \frac{\text{Cushion}}{V_{\text{portfolio}}} \;\ge\; S_{\text{price,min}}$$
   Notice the **conservative mark-to-market asymmetry**: negative unrealized PnL shrinks `Cushion` immediately, whereas positive unrealized PnL never inflates `Cushion` or raises `Floor`. `Floor` only trails upward slowly on confirmed *realized* equity (`ema_equity = 0.97 * ema + 0.03 * equity`).

2. **Look-Through Structural Bulkhead (across the entire portfolio):**
   Every position expands into a set of fault-domain keys:
   $$K(p) = \{\text{asset}:a,\; \text{venue}:v,\; \text{coll}:c\} \cup \{\text{root}:r \mid r \in p.\text{risk\_roots}\}$$
   $$S_{\text{struct}} = \max_{k} \left(\frac{\sum_{p:\, k \in K(p)} N_p}{\text{Total Equity}}\right) \;\le\; S_{\text{struct,max}}$$
   This catches hidden DeFi composability overlap (e.g., `ETH_PERP` on Binance/USDT + `stETH` on a DEX/USDC sharing `root:ETH`).

---

## 4. Production Hardening: Six Real-World Failure Traps Closed

| Failure Trap | What Goes Wrong in Real Bots | Defense Built Into `RiskCore` |
| :--- | :--- | :--- |
| **1. Burning-Building Trap** | Stale telemetry or breached caps block closing an existing position. | **Rule 0:** `intent.reduce_only == True` always returns `ALLOW` unconditionally. |
| **2. Concurrency Burst** | A bug fires 20 orders in 10ms before exchange confirms fills; risk engine thinks account is empty. | **In-Flight Reservation:** Approved orders immediately reserve capacity until `on_fill` or `on_cancel`. |
| **3. Split-Brain / Ledger Drift** | Unlogged funding, manual trades, or rogue bots cause virtual sleeves to diverge from exchange balance. | **Reconciliation Guard:** `on_snapshot` halts new entries (`RECONCILIATION_MISMATCH_HALT`) if drift exceeds `max_recon_drift` (default `2%`). The paper adapter supplies an independent broker cash ledger, so its `recon_halts=0` is a real cross-check rather than a read-back of the core's own ledger. |
| **4. Crash Amnesia** | Bot crashes mid-drawdown and restarts with fresh memory, forgetting `Floor` and `Canary`. | **Atomic JSON Persistence (`dump_state` / `load_state`):** Preserves all floors/canaries and boots strictly `Fail-Closed` (`last_snapshot_ts = None`) until a live snapshot arrives. |
| **5. NaN / Inf Poisoning** | Indicator divide-by-zero passes `NaN` notional; IEEE-754 comparisons evaluate `False`, bypassing gates! | **Finiteness Guard:** Explicitly checks `math.isfinite` and `> 0` on all numeric inputs (`INVALID_INTENT_INPUT`). |
| **6. Operator Tilt & External Withdrawals** | Panicked operator loosens rules at 3 AM; or withdrawing profits triggers false drawdown/Canary. | **Ulysses Timelock** (0s tighten, 24–48h loosen) + **`record_capital_flow`** (rescales `Floor`/`EMA` cleanly on deposits and one-way Vault Sweeps). |

The input boundary is deliberately fail-closed. Configurations, intents, snapshots, positions, and fills are checked for finite values, valid ranges, known sleeves, valid sides, positive horizons, and consistent order identifiers. A malformed snapshot or fill sets `recon_mismatch=True`, leaves the last confirmed accounting state untouched, and returns `400` at the HTTP sidecar while writing a structured `*_rejected` audit record. Duplicate or already-settled order IDs are rejected rather than applying PnL twice. Execution `side` alone determines adverse slippage: a buy (`long`) is adverse above the expected price and a sell (`short`) is adverse below it. Opening and closing fills are distinguished by explicit `is_close` / `counts_for_canary` flags, not by a redundant position-side field. A closing fill releases the marked unrealized PnL it realizes before effective equity is recomputed, so the same loss is not counted twice. A multi-position sleeve must supply that release explicitly when closing one leg; omitting it fails closed rather than guessing from the sleeve net mark. Backdated snapshots, fills, and config requests are rejected against a monotonic clock high-water mark; Canary elapsed time and pending-config activation advance only with confirmed snapshots. `reduce_only` exits remain available after intent validation. Price capacity is solved exactly in two linear regimes: adding to the smaller side first costs `hedge_alpha * sigma` per dollar until the sides meet, then `sigma` per dollar.

Four further asymmetries matter for the frozen `v0.2.4` core. First, `total_equity` between snapshots is `sum(equity + min(0.0, unrealized_pnl))`: an adapter that reports an implausibly large released unrealized gain cannot inflate capacity before the next authoritative snapshot, which still reconciles against the exact marked ledger. Second, entering or restarting Canary stamps `max(last_snapshot_ts, fill_timestamp)`; a stale heartbeat can never backdate probation and collapse the wall-time unlock gate to seconds, while a spoofed future timestamp only makes Canary harder to leave. Third, Canary is a *total-exposure* cap: the sleeve's already-committed exposure is subtracted before sizing a new order, so a dying sleeve cannot stack several orders up to a multiple of `canary_ratio`. Fourth, `reduce_only` sizing preserves sub-cent dust instead of rounding a tiny close to zero, and never rounds above the requested notional. `suggest_vault_sweep` and `load_state` validate their inputs structurally and raise `ValueError` rather than returning a silent `NaN` or restoring a half-formed state. The HTTP sidecar defaults to a monotonic local clock, so an NTP step-back cannot reject its own snapshots, and it advances `last_audit_hash` only after the audit line is durably written. Every mutating sidecar route is audit-first: it snapshots the pre-mutation core, appends and `fsync`s the audit record, then persists state atomically. If either step fails, the core is restored, `recon_mismatch=True` is set, and the route returns HTTP `500`. After a persist failure the audit log may be ahead of `state.json`, never behind a persisted mutation. `v0.2.2` additionally requires an explicit `released_unrealized_pnl` on every partial or non-Canary close, uses full UUID order IDs, rejects bare `NaN`/`Infinity` JSON, and enforces a 10-second HTTP socket timeout.

`v0.2.3` closes the remaining trust-boundary gaps. Seeding volatility is all-or-nothing: the whole return batch is validated before any observation is applied, so a rejected `/seed_returns` cannot leave a half-updated `sigma`. A fail-closed rejection restores the captured pre-state, audits, then persists the halt flag; if either write fails the core stays halted in memory and the route returns a clean HTTP `500`. `recon_mismatch` is now part of the persisted state, so a restart cannot silently un-halt a sleeve that a malformed `/snapshot` or `/fill` halted. `load_state` rejects bare `NaN`/`Infinity` and non-boolean `recon_mismatch`. Forensics counts a Canary entry on the very first fill after `register_sleeve`, which the earlier `last_canary.get(sid) is False` check missed. Canary unlock also raises the survival floor to `max(0.85, initial_floor_ratio) * equity` and resets the EMA to current equity: a sleeve that earns its way out of probation keeps a tightened floor instead of regaining its full pre-Canary cushion in one step.

`v0.2.4` separates transactional rollback from persistent state loading. A rejected sidecar route restores an in-memory `snapshot_runtime_state()` checkpoint, so open positions, in-flight reservations, the lease timestamp, the stress multiplier, and the clock high-water mark survive a validation failure; `dump_state` / `load_state` stay fail-closed for cold restarts. Transient reconciliation drift (`recon_mismatch`) and a sticky operational halt (`fault_halted`, `fault_reason`) are now distinct: a valid snapshot may clear drift but never the fault halt, and only an audited `POST /acknowledge_fault` with a non-empty reason clears it. The HTTP sidecar reads its monotonic clock inside the engine lock, so concurrent requests are timestamped in lock order. The Reality-Gap slippage brake uses un-stressed daily volatility, so a high market-stress multiplier cannot make the brake more permissive during a liquidity vacuum. The floor-breach buffer is capped at a quarter of the remaining cushion, so a high `initial_floor_ratio` cannot trap a healthy sleeve in permanent Canary.

The live paper adapter (`hyperliquid_paper.py`) keeps every venue-specific detail at the edge: coin names, L2 payload shapes, funding and open-interest fields, candle intervals, and fee assumptions. `RiskCore` receives only generic positions, intents, fills, returns, and a stress multiplier. Paper fills walk displayed L2 levels for a VWAP, allow partial fills when depth is insufficient, pay a taker fee on each side, and execute on the tick after the decision. This is a more honest model than a mid-price fill, but it still assumes displayed depth is executable, ignores queue position and hidden liquidity, simulates hourly funding from the latest polled rate, and cannot represent exchange cross-margin or liquidation. Those are structural limits of a read-only paper session, not properties the core can repair. The adapter's paper broker keeps its own cash ledger, changed only by fills, fees, and explicitly injected drift; `confirmed_total_equity` is `broker_cash + unrealized`, never read back from `RiskCore.sleeves`. Exits are sized by target quantity, partial exits stay pending across ticks, and entry and exit `levels_consumed` are persisted. Local receive time comes from a monotonic clock anchored to wall time at startup, so an NTP step-back cannot make the session reject its own snapshots; exchange timestamps stay separate and are still validated. `exit_slippage_bps` is quantity-weighted across partial exits, and each fill's decision mid, fill price, quantity, and levels consumed are recorded. `run_all.py` exercises these paths with a populated 5,000-step fuzzer, a deterministic fault-injection drill, and the offline Path A research harness, because a calm live window rarely reaches them.

---

## 5. Verifiable Proof-of-Risk & On-Chain Enforcement

### Off-Chain Tamper-Evident Audit Chain (`sidecar.py` + `forensics.py`)
Every event persisted by `SidecarEngine` to `audit.jsonl` embeds `prev_hash` and its own canonical `SHA-256` digest (`hash`). Periodically anchoring the daily `head_hash` to a public timestamp (e.g., an L2 transaction or OpenTimestamps) prevents backdating and silent deletion of losses while keeping strategy code completely private.

The sidecar verifies the existing chain before it appends a new event and refuses to start against a tampered log. Forensics requires every non-empty record to contain a valid `hash` and `prev_hash`; missing hashes, malformed JSON, broken links, and modified bodies all mark the chain invalid. Audit serialization is strict JSON, with non-finite decision values such as the intentional `S_price = Infinity` on reduce-only exits represented as explicit strings rather than non-standard JSON literals.

### On-Chain Unbypassable Guard (`ExAnteRiskGuard.sol`)
To close the final root-bypass vulnerability (an operator with server access editing local code during panic) and the exchange-truth gap, `ExAnteRiskGuard.sol` demonstrates the **Off-Chain Secret Alpha + On-Chain Survival Gate** pattern:
- The strategy stays 100% private off-chain (`operator` role, zero withdrawal rights).
- `S_price`, `S_struct`, `reduceOnly`, `StaleOracle`, immutable `coldVault` destination, and the **48-hour Ulysses Timelock** are enforced in integer Solidity math on-chain.
- **Mainnet Production Caveats:** Before deploying real funds, `ExAnteRiskGuard.sol` must read equity/volatility directly from manipulation-resistant on-chain oracles (Chainlink/Pyth + TWAP) instead of operator-supplied arguments, verify post-transaction exposure deltas on `reduceOnly` calls, and undergo a full security audit with Foundry invariant tests.

The checked-in contract is narrower than the Python core. Its structural check covers only `venueExposure` and `assetExposure`; it does not implement collateral or `risk_roots` look-through. Its `totalEquity` and `oracleSigmaBps` arguments are operator-supplied, and `recordVaultSweep` is bookkeeping only rather than a token transfer. Aggregate dollar-vol is also not keyed to per-position entry sigma: entries add `notional * entrySigma` while reductions subtract `notional * currentSigma`, so a volatility change between entry and exit can leave `totalLongDollarVol` / `totalShortDollarVol` inflated or prematurely zeroed. Fixing that requires a position registry or signed exposure deltas, which the blueprint deliberately omits. These are blueprint limitations, not claims of trustless production enforcement. The audit hardening added owner-only `raiseSurvivalFloor` (immediate, tightening-only), `cancelVaultSweep` plus a `StaleVaultSweep` guard that refuses to execute a sweep queued against a since-ratcheted floor, a `reduceOnly` oversize revert, a configurable `hedgeAlphaBps` (loosening timelocked, tightening immediate), a timelocked `maxOracleAge` loosening path, a zero-address-rejecting `setVenueApproval` that emits `VenueApprovalUpdated`, and two-step `transferOwnership` / `acceptOwnership`. These close the previous silent-clamp and stale-floor gaps but do not replace the on-chain oracle/custody work above.
