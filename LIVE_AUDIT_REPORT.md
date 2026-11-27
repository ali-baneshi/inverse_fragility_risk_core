# Live Public-API Audit Report

**Date:** 2026-11-27 (Asia/Tehran, UTC+03:30)
**Repository:** `inverse_fragility_risk_core`
**Live run:** 2026-11-27 12:32:03–12:47:05 local time (09:02:03–09:17:05 UTC)
**Venue:** Hyperliquid public `info` endpoint, read-only
**Mode:** Paper execution. No private keys, authenticated endpoints, or real orders.

This report records what was read, run, changed, and observed. It separates defects that were fixed from structural limits that remain. The live session is a plumbing test, not evidence of an edge.

---

## 1. System Understanding

The repository is built around two dimensionless survival invariants evaluated before new risk is admitted:

- `S_price = (Equity_eff - Floor) / V_portfolio(1σ)`, where `Equity_eff` subtracts unrealized losses and never adds unrealized gains, and `V_portfolio` uses worst-side concentration (`max(long, short) + 0.25 * min(long, short)`) with `σ_eff = max(σ_fast, σ_slow, vol_floor) * market_stress_mult * sqrt(H)`.
- `S_struct = max(fault-domain exposure) / total equity`, with fault domains for asset, venue, collateral, and optional look-through `risk_roots`.

The in-flight core also enforces a Dead-Man's lease on snapshots, a reconciliation guard, in-flight order reservations, a one-way Canary probation for failing sleeves, an asymmetric Ulysses timelock (tightening applies immediately, loosening waits 24h), and unconditional `reduce_only` exits. The sidecar persists sleeve state atomically and writes a SHA-256 hash-chained audit log. Forensics verifies the chain and summarizes decisions, fills, Canary events, stale rejects, and reconciliation halts.

The layer boundaries are deliberate:

| Layer | Responsibility |
| :--- | :--- |
| Pre-Flight (`xray.py`, `cli.py`) | Diagnose tail bombs, overfitting, friction sensitivity, and safe sizing before capital is deployed. |
| In-Flight Core (`risk_core.py`) | Market-agnostic survival gate. It knows positions, intents, fills, returns, and a stress multiplier. It does not know exchanges, tickers, candles, or strategies. |
| Optional Adapters (`market_stress.py`, `adapter_example.py`, `hyperliquid_paper.py`) | Translate venue-specific data into the core's generic inputs. |
| Sidecar / CLI (`sidecar.py`, `cli.py`) | Process isolation, HTTP boundary, atomic state, audited decisions. |
| Post-Flight (`forensics.py`) | Tamper verification and operator-discipline review. |

The system explicitly refuses to predict prices, estimate a covariance matrix, model exchange insolvency, or guarantee fills. It accepts that some risks are Knightian and bounds exposure instead of forecasting them. The Solidity contract is a blueprint: it covers venue and asset exposure only, takes operator-supplied equity and volatility, does not verify that a `reduceOnly` call actually reduced a position, and does not move vault funds.

---

## 2. Critical Audit Findings

### Fixed defects

| Severity | Finding | Evidence | Fix and tradeoff |
| :--- | :--- | :--- | :--- |
| High | Malformed snapshots and fills were trusted. A negative-notional position produced `ALLOW` with negative `S_struct`; a NaN fill could wipe a sleeve. | Direct probes against `RiskCore` before hardening. | Added finite/range/identity validation and fail-closed snapshot and fill handling. Tradeoff: one bad position rejects the whole snapshot, so new risk stops until the operator corrects it. Reduce-only exits remain available. |
| High | A duplicate or already-settled `order_id` applied realized PnL twice. | Replayed fill probe. | Unknown or settled order IDs now fail closed; duplicate sleeve registration is rejected. Tradeoff: adapters must supply stable unique order IDs and reconcile unknown fills through a snapshot. |
| High | Slippage was measured as an absolute difference, so favorable fills triggered the Reality-Gap Canary. The first correction still treated a long exit as favorable when it filled below the reference. | Four entry/exit and long/short probes. | Priced fills now require order `side` and `position_side`; adverse direction is opening/closing aware. Tradeoff: the fill contract has one more required field. |
| High | The Ulysses timelock missed loosening fields such as `max_recon_drift`. | Config-update probes. | All safety fields now participate in the loosening predicate. Tradeoff: there is no emergency loosening path; that is intentional. |
| High | Re-registering an existing sleeve reset its floor, Canary state, and vault high-water mark. | Registration probe. | Duplicate registration is rejected. Tradeoff: allocation changes must go through `capital_flow`, not a fresh registration. |
| High | Forensics accepted records with no hash, and the sidecar appended to a tampered log. | Appended unhashed fill and tampered-copy probes. | Every non-empty record must carry a valid `hash` and `prev_hash`; the sidecar verifies the chain before appending. Tradeoff: legacy logs without hashes are rejected; there is no migration path. |
| Medium | Clock skew could admit new risk when the evaluation clock was earlier than the last snapshot. | Backward-clock probe. | New risk is rejected with `CLOCK_SKEW_DETECTED`; reduce-only exits remain allowed. Tradeoff: the adapter must use local receive time for the lease and record exchange time separately. |
| Medium | The sidecar `/snapshot` route dropped `market_stress_mult`, and the CLI did the same. | Route probes and audit inspection. | Both paths now pass the multiplier through and audit it. Tradeoff: none; this was a wiring defect. |
| Medium | X-Ray accepted non-finite returns, and the CLI failed under Python 3.14 because a literal `%` in an `argparse` help string was treated as a format directive. | Invalid-input probe and Python 3.14 run. | X-Ray rejects non-finite inputs; the help string is escaped. Tradeoff: none. |

### Structural limits retained

| Severity | Limit | Consequence | Why it was not patched |
| :--- | :--- | :--- | :--- |
| Medium | The snapshot is an authoritative statement. Omitting a position, or omitting a sleeve's unrealized PnL, is treated as an assertion of zero. | A partial snapshot can inflate the cushion. The core cannot detect an omitted position without an independent account source. | Closing this requires exchange-signed or independently verified account state. The adapter sends a full snapshot every tick; the core documents the trust boundary. |
| Medium | State persistence and audit append are not one transaction. | A crash between `state.json` replacement and the audit append leaves an advanced state with no corresponding audit event. | A write-ahead log or two-phase commit would add machinery to a small sidecar. External anchoring of the head hash is the honest mitigation. |
| Medium | The hash chain detects modification and insertion, but not truncation of the final records. | Deleting the tail leaves a valid shorter chain. | Detecting truncation requires anchoring the head hash outside the log (public timestamp or chain). That is an operational step, not a core change. |
| Medium | `reduce_only` is allowed before sleeve existence, staleness, reconciliation, and clock checks. | A malformed reduce-only intent cannot open risk at the core, but the adapter must map it to an actual reduction. | This is the anti-trap invariant: a burning building must not block an exit. The exchange or adapter owns position verification. |
| Medium | Canary unlock rebases the floor to `0.85 * current equity`. | A recovered but shrunken sleeve can end with a lower absolute floor than before. | The alternative permanently traps a shrunken sleeve. The rebase is a deliberate tradeoff and is visible in state. |
| Medium | The live `σ_eff` was dominated by the 3% daily `vol_floor`, not by the measured candles. | `σ_fast` was 0.98% and `σ_slow` 1.71%, but `σ_eff` stayed near 3.41% after the 1.138 stress multiplier. | The floor is the Minsky guard. Removing it would make calm regimes look safer than the design intends. |
| Medium | Two of the four stress inputs were neutral: `spread_vs_normal = 1.0` and `liq_wall_dist_pct = 0.15`. | The live multiplier moved only with open interest and funding. | The public endpoint does not provide a 30-day median spread or liquidation clusters. Fabricating them would be worse than declaring them neutral. |
| Medium | `oi_to_spot_ratio` is proxied by `openInterest * markPx / dayNtlVlm`, and funding is annualized as `hourly * 24 * 365`. | The ratio is an open-interest-to-daily-volume measure, not open interest to spot supply; the funding annualization assumes a constant hourly rate. | These are the best public proxies available without inventing data. They are recorded explicitly in the summary. |
| Medium | Paper fills treat displayed L2 depth as executable depth. | The live fills used displayed depth; the adapter does not persist how many book levels were consumed. Queue position, hidden liquidity, and market impact beyond the snapshot are absent. | The adapter is deliberately thin. A full execution simulator would be a separate system. |
| Medium | Funding payments, cross-margin, and liquidation are not simulated. | A held position across a funding timestamp would drift from the sleeve ledger; a real cross-margined account can liquidate before a per-sleeve `S_price` looks dangerous. | These require exchange account state and a margin model. The paper runner is read-only and per-sleeve. |
| Low | A restart mid-trade restores sleeves but not positions or in-flight orders. The live adapter starts flat. | A restart would orphan an open paper position in the ledger. | The core intentionally fails closed until a fresh snapshot. A real adapter must reconcile positions before resuming. |
| Low | `forensics.py` counts `CANARY` evaluations, not `_enter_canary` transitions, and the summary's `s_price_on_decisions` includes `Infinity` for reduce-only exits. | The aggregate median is `Infinity`; Canary transitions on snapshots or fills are not counted as `canary_triggers`. | These are reporting semantics. The report uses entry-only `S_price` and the audit events directly. |
| Low | `record_capital_flow` silently ignores invalid input and clamps withdrawals at zero. | A malformed capital flow is a no-op with an HTTP 200. | It is an operator utility, not a risk gate. Tightening it would add validation without changing survival math. |
| Low | The Solidity blueprint is narrower than the Python core. | Venue and asset exposure only; operator-supplied equity and volatility; `reduceOnly` does not verify a position; no token transfer. | The contract is explicitly a blueprint, not a production guard. |
| Low | X-Ray bootstrap resampling is i.i.d. and the multiple-testing bar is heuristic. | It cannot capture autocorrelation, regime shifts, or the true number of trials. | It is a diagnostic, not proof of future tail behavior. |

---

## 3. Live Public-API Integration

`hyperliquid_paper.py` is a standard-library-only adapter. It uses `POST https://api.hyperliquid.xyz/info` with four public payloads:

| Payload | Use |
| :--- | :--- |
| `exchangeStatus` | Refuse to start if the venue reports a special status. |
| `candleSnapshot` (1d, 130 days) | Seed `RiskCore` with 129 closed daily returns. |
| `l2Book` | Live bid, ask, mid, spread, displayed depth, exchange time, receive time, and request latency. |
| `metaAndAssetCtxs` | Mark price, mid price, hourly funding, open interest, and daily notional volume. |

The adapter builds a generic `Position` from the paper position marked at mid, passes local receive time as the lease timestamp, and computes the stress multiplier with `compute_crypto_stress_mult`. Exchange-specific names, payload shapes, candle intervals, and fee assumptions stay in the adapter. `RiskCore` receives only generic intents, positions, fills, returns, and a multiplier.

Paper execution is deliberately not a mid-price fill. A decision made on tick *t* is evaluated and executed against tick *t+1*'s book. Long entries and short exits pay the asks; short entries and long exits receive the bids. The fill walks displayed levels for a VWAP, allows partial fills when depth is insufficient, and pays 5 bps per side. The expected price is the decision mid; the actual price is the VWAP. The difference is fed back to the core as adverse or favorable slippage.

The probe is a 5-minute momentum signal that enters when the move exceeds `2 * fee_bps + spread_bps`. It exits on a momentum flip, a 120-second maximum hold, or the end of the run. Exits are `reduce_only`. The probe exists to exercise the gate; it is not a claimed strategy.

---

## 4. Live Run and Forensics Results

The full session ran for 901.9 seconds and produced 448 book ticks, 461 audit events, and 6 trade evaluations. There were no fetch errors, stale rejects, reconciliation halts, or Canary events. The position was flat at the end, so the end-of-run close path was not needed.

| Metric | Observed |
| :--- | :--- |
| Entry `S_price` | 19.51, 19.48, 19.47 (minimum required: 10.0) |
| Entry `S_struct` | 0.30, 0.30, 0.30 (cap: 0.30) |
| `σ_eff` | min 0.03402, median 0.03414, max 0.03420 (daily) |
| Seeded `σ_fast` / `σ_slow` | 0.009807 / 0.017131 |
| Spread | median 0.1620 bps, p95 0.1621 bps, max 4.0484 bps, mean 0.1808 bps |
| Book latency | median 688.2 ms, p95 938.9 ms, max 1175.0 ms |
| Stress multiplier | 1.134–1.140, median 1.138 |
| Last context | mark 61,732.0; funding 0.0000125/hour (10.95% annualized); OI 34,553.3 BTC; daily volume $2.066B; OI/volume 1.032 |
| Requested / approved notional | $29,987.22 → $8,996.16 (70.0% shaved) |
| Trades | 3 (0 wins), gross −$2.67, fees $8.99, net −$11.67 |
| Mean trade return | −0.1297% |
| Max drawdown | 0.1167% |
| Final sleeve equity / floor | $9,988.33 / $8,000.00 |

The three entries were all resized from roughly the full sleeve equity to about $3,000 because `S_struct` reached its 30% cap. `S_price` was not the binding constraint: the entry values near 19.5 correspond to a $2,000 cushion divided by roughly $102 of one-day dollar volatility on a $3,000 position. At the requested $10,000 notional, `S_price` would have been about 5.9 and the price invariant would have bound instead. The structural cap acted first.

The three trades:

| Side | Entry → exit | Hold | Gross | Fees | Net | Exit reason |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| Long | 61,796.0 → 61,740.0 | 122.7 s | −$2.72 | $3.00 | −$5.72 | `MAX_HOLD` |
| Short | 61,718.0 → 61,684.0 | 123.4 s | +$1.65 | $3.00 | −$1.35 | `MAX_HOLD` |
| Short | 61,676.0 → 61,709.0 | 68.3 s | −$1.60 | $3.00 | −$4.60 | `MOMENTUM_FLIP` |

All three were net losses after fees. The second trade had positive gross PnL but still lost money after the round trip. The first long exit paid 3.97 bps of adverse slippage against the decision mid; the other exits were closer to the mid. Entry slippage ranged from −1.54 bps (favorable for a short) to +1.22 bps (adverse). These are the kinds of frictions an idealized mid-price backtest hides.

Forensics verified the SHA-256 chain with head `a419a72e08b1cc21d55d4960e7b2a97f016857d736d9111a9319e3135215ece2`. A separate copy with one fill's `realized_pnl` changed by +1.0 was detected as tampered at line 200. The audit file's SHA-256 is `2e29750f3c4df630267025b0edf2056abda2aa96d9afe64119a93f2d5aa2961d`; the tick file's is `894336d210b2a2c6a49af12dd8d38f448cb9b2be14206293ea46d9602ca24a89`.

One reporting artifact deserves mention: the summary's `s_price_on_decisions` aggregate includes the three reduce-only exits, whose `S_price` is intentionally `Infinity`. Its median therefore prints as `Infinity`. The entry-only values above are the meaningful ones for assessing the gate's price constraint.

### What the live run proved

- The adapter can read a live public book, seed volatility from public candles, compute a stress multiplier from funding and open interest, and drive the real `SidecarEngine` / `RiskCore` / `Forensics` loop without private credentials.
- The structural invariant was enforced on real intents: every entry was resized to the 30% cap, and the audit records the decision, approved notional, and post-trade `S_struct`.
- Reduce-only exits were allowed even though their `S_price` is `Infinity`.
- Live spread, displayed-book VWAP, taker fees, and next-tick execution were applied; the resulting PnL was negative after fees.
- The audit chain verified over 461 events, and a modified fill was detected.

### What the live run could not prove

- It cannot establish an edge or profitability. Three trades in one 15-minute window, generated by an arbitrary momentum probe, are not a sample. The 0/3 win rate is descriptive, not statistically meaningful.
- It cannot establish tail resilience. The stress multiplier stayed near 1.14, the spread stayed near 0.16 bps except for one 4.05 bps tick, and no crash or liquidity vacuum occurred.
- It cannot validate fill realism beyond displayed depth. The trade records show one exit fill per trade, but the adapter does not persist how many book levels were consumed. Queue position, hidden liquidity, and market impact were not modeled. The partial-fill path was tested synthetically, not live.
- It cannot validate funding, cross-margin, or liquidation behavior. Funding payments were not simulated, and the paper sleeve is not a real cross-margined account.
- It cannot validate the absolute `S_price` level as a market forecast. `σ_eff` was dominated by the 3% volatility floor, and the one-day horizon is a design choice.

---

## 5. What I Deliberately Did NOT Add

- **WebSocket streaming.** REST polling at 2 seconds is enough to exercise the gate and keeps the adapter small. A stream would add reconnect and ordering logic without changing the survival math.
- **A database or async framework.** JSONL, atomic JSON, and the standard library are sufficient for one paper session.
- **Real order management.** No order-status polling, cancel/replace, or private endpoints. The runner is read-only by design.
- **Funding payment simulation.** It would require position timing and funding history. The session is short and the limitation is stated.
- **Cross-margin and liquidation modeling.** The core is per-sleeve by design. A real account-level guard needs exchange margin state.
- **Maker rebates and queue position.** The paper fills are taker fills against displayed depth; modeling queue priority would be a separate execution simulator.
- **A fabricated 30-day median spread or liquidation-wall distance.** The public endpoint does not provide them, so the adapter uses neutral values and records that choice.
- **A mandatory per-position unrealized-PnL field in the core.** The snapshot is already an authoritative full-account statement; the adapter supplies the field every tick. Requiring it would not close the larger exchange-truth gap.
- **Magic threshold tuning to improve the paper PnL.** The probe's friction hurdle was kept honest. The only probe change was the lookback horizon, after the 30-second version produced no decisions at all.
- **External head-hash anchoring.** It is the right operational mitigation for tail truncation, but it is a deployment step, not part of this repository.
- **On-chain deployment.** `ExAnteRiskGuard.sol` remains an unaudited blueprint.

---

## Reproduction

```bash
/usr/bin/python3.12 run_all.py
/usr/bin/python3.12 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir live_run
/usr/bin/python3.12 forensics.py live_run/audit.jsonl
```

Artifacts: `live_run/audit.jsonl`, `live_run/ticks.jsonl`, `live_run/state.json`, `live_run/live_run_summary.json`, `live_run/run.log`. The implementation log in `docs/06_IMPLEMENTATION_LOG.md` records the order of work, including the aborted 30-second probe attempt and the corrective commit.
