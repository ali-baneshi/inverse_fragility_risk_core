# Live Public-API Audit Report

**Historical evidence:** This report describes the dated runs and code versions named below, not the current working tree or production readiness. See `docs/PRODUCTION_READINESS_PLAN.md` for current blockers and verification status.

**Date:** 2026-11-27 (Asia/Tehran, UTC+03:30)
**Repository:** `inverse_fragility_risk_core`
**Live runs:** v1 2026-11-27 12:32:03–12:47:05 local (09:02:03–09:17:05 UTC); v2 2026-11-27 15:16:16–15:31:18 local (11:46:16–12:01:18 UTC); v3 2026-11-27 16:46–17:01 local (13:16–13:31 UTC); v4 2026-11-27 19:08–19:39 local (15:38–16:09 UTC), 30 minutes against the frozen `v0.2.0` core; v5 (post-audit) 2026-11-28 against the frozen `v0.2.1` core; v6 (post-audit) 2026-11-28 08:18:51–08:33:52 local (04:48:51–05:03:52 UTC) against the frozen `v0.2.2` core. Raw logs for v1–v4 were purged under the retention policy; their compact metrics are retained in Sections 4–8 and `docs/06`. v5–v8 raw logs were verified and purged; the current compact summary is `reports/live_paper_summary.json`. v7 ran 2026-11-28 against the frozen `v0.2.3` core; v8 ran 2026-11-28 16:52:49–17:07:50 local (13:22:49–13:37:50 UTC) against the frozen `v0.2.4` core.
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
| High | Slippage was measured as an absolute difference, so favorable fills triggered the Reality-Gap Canary. The first correction still treated a long exit as favorable when it filled below the reference. | Four entry/exit and long/short probes. | Priced fills now require order `side` and `position_side`; adverse direction is opening/closing aware. Tradeoff: the fill contract has one more required field. **Superseded in §6:** `position_side` was removed; execution `side` alone determines adverse direction. |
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
| Medium | Paper fills treat displayed L2 depth as executable depth. | The v1 live fills used displayed depth and did not persist how many book levels were consumed. Queue position, hidden liquidity, and market impact beyond the snapshot are absent. | The adapter is deliberately thin. A full execution simulator would be a separate system. **Partially addressed in §6:** v2 persists entry and exit `levels_consumed`; displayed depth is still not guaranteed executable. |
| Medium | Funding payments, cross-margin, and liquidation are not simulated. | A held position across a funding timestamp would drift from the sleeve ledger; a real cross-margined account can liquidate before a per-sleeve `S_price` looks dangerous. | These require exchange account state and a margin model. The paper runner is read-only and per-sleeve. |
| Low | A restart mid-trade restores sleeves but not positions or in-flight orders. The live adapter starts flat. | A restart would orphan an open paper position in the ledger. | The core intentionally fails closed until a fresh snapshot. A real adapter must reconcile positions before resuming. |
| Low | `forensics.py` counts `CANARY` evaluations, not `_enter_canary` transitions, and the summary's `s_price_on_decisions` includes `Infinity` for reduce-only exits. | The aggregate median is `Infinity`; Canary transitions on snapshots or fills are not counted as `canary_triggers`. | These are reporting semantics. The report uses entry-only `S_price` and the audit events directly. **Partially addressed in §6:** v2 separates entry and exit `S_price` statistics and filters non-finite values. |
| Low | `record_capital_flow` silently ignores invalid input and clamps withdrawals at zero. | A malformed capital flow is a no-op with an HTTP 200. | It is an operator utility, not a risk gate. Tightening it would add validation without changing survival math. **Fixed in §6:** it now fails closed with `ValueError` and HTTP 400. |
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

## 6. Post-Audit Remediation & Re-Verification (2026-11-27)

An independent adversarial review of commits `fa6586c`..`f962194` and the v1 live run found critical invariant violations, a mathematical tautology in the fill contract, execution and accounting defects in the paper runner, a fuzzer that never populated confirmed positions, and a live reconciliation check that was circular. The remediation is in commits `186a7d3` (core invariants), `4f08fbd` (sidecar, CLI, reference bot, contract note), `7748ead` (paper runner), `fd31a00` (fuzzer and fault drills), and the final documentation commit. Git history is append-only; the v1 sections above are preserved as the historical baseline.

### 6.1 Defects fixed

| Severity | Defect | Fix | Tradeoff |
| :--- | :--- | :--- | :--- |
| Critical | The Ulysses timelock direction on `hedge_alpha` was inverted. Lowering it grants more hedge credit and loosens risk, but it applied immediately; raising it tightens risk but waited 24h. | Flipped the predicate: lowering `hedge_alpha` is timelocked, raising it applies immediately. The regression test now covers both directions. | None. The predicate now matches `_portfolio_dollar_vol`. |
| Critical | `request_config_update(new_cfg, now=0.0)` could backdate a pending activation to one second after the next real-time snapshot. Fills could also carry backward timestamps. | Added `clock_high_water`. Backdated config requests, snapshots, and fills are rejected. `request_config_update` requires an accepted snapshot clock. Canary elapsed time and pending-config activation use `last_snapshot_ts` only. | Adapters must pass monotonic local receive time. A backward clock jump fails closed instead of silently rewinding a gate. |
| Critical | Closing a position at its marked unrealized loss reduced equity by the realized loss while leaving the same loss in `unrealized_pnl`, double-counting it and triggering a false Canary. | `on_fill` accepts `released_unrealized_pnl` and releases the marked portion before effective and total equity are recomputed. | Adapters must pass the released mark for partial exits. A final close can omit it and releases the full mark. |
| High | A Canary `REJECT` at zero approved notional still inserted a zero-notional `Position` into `in_flight`. | The Canary branch returns early with `order_id=None` and leaves `in_flight` untouched. | None. |
| Medium | `position_side` was mathematically redundant: execution `side` alone determines adverse slippage in all four entry/exit and long/short cases. It bloated eight files and introduced a semantic bug on reduce-only exits. | Removed `position_side` from the core, sidecar, adapters, demo, paper runner, tests, and docs. Kept four side-only slippage cases. | A breaking API change for callers that passed the field. The field had no mathematical effect. |
| Medium | Entry fills incremented `canary_trades` and stepped `ema_equity`, cutting the Canary trade requirement in half and distorting the EMA. | Added `is_close` and `counts_for_canary`. Entries and partial exits release reservations and pay fees without consuming Canary credits or stepping the EMA. | Adapters must label opening versus closing fills. |
| Medium | `record_capital_flow` silently ignored unknown sleeves and non-finite amounts and clamped overdrafts. The sidecar returned HTTP 200 and logged `NaN`. | The core raises `ValueError` on unknown sleeves, non-finite amounts, non-boolean sweep flags, and overdrafts. The sidecar returns 400 and writes `capital_flow_rejected`. | A malformed operator action now fails visibly instead of becoming a no-op. |
| Critical | The HTTP sidecar read `now` from request bodies, so a remote caller could backdate the timelock or fast-forward the Canary clock. Malformed payloads could raise before the rejection audit. | The HTTP handler always passes `time.time()`. Every state-mutating route validates before touching accounting, writes `*_rejected`, and returns 400. Malformed `/snapshot` and `/fill` set `recon_mismatch=True`. The sidecar also leaves numeric type validation to the core instead of coercing with `float()`. | HTTP callers cannot supply a clock. Deterministic tests use the in-process API with an explicit `now`. |
| Medium | `cli.py` wrote state directly and could truncate it on a crash. | Atomic temp-file, `fsync`, and `os.replace`. | None. |
| Medium | `reference_bot.py` mutated `engine.core.cfg`, called `core.on_snapshot` outside the audit trail, and used `/cancel` to clear filled entries. | Constructor config, `/snapshot` routing, and `/fill` entry semantics. | None. |
| Medium | The Solidity `reduceOnly` branch subtracts dollar-vol at the current oracle sigma rather than entry sigma, so aggregate exposure can drift when volatility changes. | Documented in the contract NatSpec, `docs/02`, and this report as a blueprint limitation. | Fixing it needs a position registry or signed exposure deltas, which the blueprint omits. |
| Critical | Paper exits were sized by `position.qty * best_level_price`. Closing a short across higher asks bought fewer units than the position held, and the runner cleared `pending_action`, stranding dust. | Exits walk displayed levels by target quantity. A genuine partial exit keeps the pending exit active and retries on the next tick. | Exits can span ticks. The trade and tick records report partial fills and levels consumed. |
| Critical for verification | `_snapshot` fed `RiskCore.sleeves[strategy_id].equity + unrealized` back to `RiskCore` as confirmed equity, so `recon_mismatch` could never fire. | Added `PaperBroker`, an independent cash ledger changed only by paper fills, fees, and injected drift. `_snapshot` sends `broker.cash + unrealized`. | The broker is a paper model, not exchange truth. A zero gap proves internal consistency, not venue truth. |
| High | A pending entry survived a network outage and executed on the first recovered tick with an expired decision reference. | Entries older than `--stale-action-sec` expire with `STALE_PENDING_ACTION`. Stale exits refresh their decision reference and still execute as `reduce_only`. | A delayed entry is dropped rather than executed late. |
| High | A frozen `exchange_time_ms` renewed the Dead-Man's Lease indefinitely. | The runner tracks when the exchange timestamp last advanced. A frozen book beyond `--book-freshness-sec` stops lease renewal. | A venue that legitimately freezes its timestamp for longer than the threshold would stop new risk. |
| Medium | Context fetch failures after the first tick were swallowed, leaving `market_stress_mult` frozen with no trace. | Context errors, age, and staleness are recorded in ticks and the summary. | The stress multiplier can be stale; the summary flags it. |
| Medium | Volatility seeding bypassed the audit trail, `levels_consumed` was not persisted, `horizon_days` was implicit, and HTTP polling had no connection reuse or 429 handling. | Added `/seed_returns`, persisted entry and exit `levels_consumed`, exposed `--horizon-days`, reused `http.client` connections, and added exponential backoff for 429/5xx, malformed JSON, and network errors. | `horizon_days=1.0` remains a conservative floor for a short probe, not the true holding horizon. |
| High for verification | The 5,000-step fuzzer passed `confirmed_positions=[]` on every step. It never exercised hedges, risk roots, stress, capital flows, or timelock fields other than `min_s_price`. | Populated long and short confirmed books, look-through roots, stress multipliers, capital flows, every config field in both directions, and clock attacks. Coverage counters fail the run if a required path is missed. | The fuzzer is larger, but still deterministic and fast. |
| High for verification | No deterministic suite drove the paper broker and runner through reconciliation gaps, Canary probation, frozen books, or stale actions. | Added `test_fault_injection.py` with six offline drills and wired it into `run_all.py`. | The drills are scripted, not live. |

### 6.2 Before/after evidence

**Core and sidecar.** `test_hardening.py` now covers the inverted `hedge_alpha` direction, `now=0` and backward-clock attacks on every clocked entry point, a closing fill at its marked loss without a false Canary, a zero-size Canary `REJECT` with an empty `in_flight`, four side-only slippage cases, opening versus closing Canary accounting, `/capital_flow` rejection of `NaN`, unknown sleeves, and overdrafts, malformed HTTP `/snapshot` and `/fill` rejection with audit records, and boolean numeric payload rejection. `reference_bot.py` completes with 685 audit events, a verified chain, and net realized PnL of `$+1,535.47`.

**Fuzzer.** The v1 fuzzer ran 5,000 steps with `confirmed_positions = []` on every step. The v2 fuzzer ran 5,000 steps with 2,081 evaluations, 174 entry fills, 176 full closes, 70 partial closes, 360 config updates (347 timelocked, 13 applied), 234 clock attacks, 129 hedged snapshots, 43 slippage shocks, 4 Canary zero-size rejects, 4 `S_price` bindings, and 1 `S_struct` binding. It fails the run if any of 26 required paths is never exercised. A separate deterministic pass checks both directions of every `RiskConfig` field, including activation at the timelock boundary.

**Fault drills.** `test_fault_injection.py` proves: `S_price` binds when the structural cap is wide; a `-$500` independent-broker drift triggers `RECONCILIATION_MISMATCH_HALT` while a reduce-only exit still executes, and an explicit capital-flow reconciliation clears the halt; a 5% slippage shock enters Canary, micro-size probation returns `CANARY`, and unlock requires both the trade/return gates and 100 seconds of confirmed heartbeat; a stale pending entry expires after an outage instead of executing; a frozen book stops lease renewal and a later entry gets `STALE_TELEMETRY_LEASE_EXPIRED`; and a clean audit chain verifies while a modified fill is detected at the exact line.

**Verification matrix.** `run_all.py` passes all nine suites on Python 3.12 and Python 3.14. `pipeline_demo.py` retains the documented baseline: Honest Trend `$27,872` median with 26.7% max drawdown, Tail-Bomb blocked at `$10,000` with 0.0% drawdown, and Overfit Scalper `$9,744` with 2.9% drawdown. The v1 audit log still verifies with head `a419a72e...` and its tampered copy is detected at line 200.

### 6.3 Fresh live run (v2)

The v2 session ran for 901.955 seconds from 2026-11-27 15:16:16 to 15:31:18 local time (11:46:16–12:01:18 UTC), using only public `POST https://api.hyperliquid.xyz/info` payloads. No keys, authenticated endpoints, or real orders were used.

| Metric | v2 observed |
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
| Requested / approved notional | $59,944.95 → $17,983.48 (70.0% shaved) |
| Trades | 6, 0 wins, gross −$3.10, fees $17.98, net −$21.09 |
| Mean trade return | −0.117% |
| Max drawdown | 0.211% |
| Final equity / floor | $9,978.91 / $8,000.00 |
| Broker cash / core sleeve / gap | $9,978.914 / $9,978.914 / $0.00 |
| HTTP requests / retries / reconnects | 517 / 0 / 0 |
| Entry `levels_consumed` | 1, 1, 1, 1, 1, 2 |
| Exit `levels_consumed` | 1, 1, 1, 7, 1, 1 |
| Forensics | SHA-256 chain verified; modified fill detected at line 147 |

The structural cap bound every entry at 30%. `S_price` was about 19 at the approved size, so it was not the binding constraint. The fourth exit walked seven displayed levels, which is direct evidence that the fill-depth telemetry is backed by committed data. The independent broker ledger matched the core sleeve to the cent, so `recon_halts=0` is now a genuine cross-check rather than a read-back of the core's own ledger. All six round trips lost money after fees; gross PnL was −$3.10 and fees were $17.98, so taker costs dominated the probe's small gross moves.

What the v2 run proved: the public-data adapter still drives the real `SidecarEngine` / `RiskCore` / `Forensics` loop; the structural cap resizes every entry; reduce-only exits are allowed; displayed-book VWAP, taker fees, and next-tick execution are applied; entry and exit levels consumed are persisted; the independent broker ledger reconciles; and the SHA-256 chain verifies over 457 events with tamper detection.

What it could not prove: an edge or profitability (six trades from an arbitrary momentum probe), tail resilience (no crash, no stale telemetry, no Canary event, no reconciliation halt), fill realism beyond displayed depth (queue position, hidden liquidity, and market impact are absent), funding or cross-margin behavior (not simulated), or the absolute `S_price` level as a market forecast (`sigma_eff` was dominated by the 3% volatility floor). The live window did not exercise the reconciliation halt, Canary probation, frozen-book, or stale-action paths; the deterministic drills cover those, not the live session.

### 6.4 Remaining structural limits and explicit non-claims

- The paper broker is an internal model. A zero ledger gap proves that fills, fees, and the core sleeve were recorded consistently; it does not prove exchange truth.
- Displayed L2 depth is not guaranteed executable depth. The v2 exit that consumed seven levels shows the adapter walked the book, not that those levels would have filled in a real queue.
- Funding payments, cross-margin, liquidation, maker rebates, and queue position remain unmodeled. A real account-level guard needs exchange margin state.
- A 15-minute window cannot establish tail resilience or an edge. The six-trade PnL is descriptive.
- `sigma_eff` is dominated by the 3% daily `vol_floor`; `horizon_days=1.0` is a conservative floor for a short probe, not the true holding horizon.
- `spread_vs_normal` and `liq_wall_dist_pct` remain neutral because the public endpoint does not provide a 30-day median spread or liquidation clusters.
- The hash chain detects modification and insertion, not truncation of the final records. Anchor the head hash externally for that.
- The Solidity contract remains an unaudited blueprint with operator-supplied equity and volatility, venue and asset exposure only, and a `reduceOnly` dollar-vol drift that needs a position registry to fix.
- A restart mid-trade restores sleeves but not positions or in-flight orders. The core fails closed until a fresh snapshot; the adapter must reconcile positions before resuming.

### 6.5 What I deliberately did not add during remediation

- **A position registry in the Solidity contract.** It would fix the `reduceOnly` dollar-vol drift but adds state, signed deltas, and a larger attack surface to a blueprint.
- **A WebSocket stream.** REST polling at two seconds exercised the gate and kept the adapter small.
- **A database, async framework, or queue.** JSONL, atomic JSON, and the standard library were sufficient.
- **Funding-payment and cross-margin simulation.** These need position timing, funding history, and exchange margin state.
- **A full queue-position and market-impact execution simulator.** That is a separate execution-research system.
- **Fabricated 30-day spread or liquidation-wall inputs.** Neutral values with an explicit record are more honest.
- **Magic threshold tuning to improve paper PnL.** The friction hurdle stayed at `2 * fee_bps + spread_bps`.
- **A compatibility shim for `position_side`.** The field had no mathematical effect; removing it was the clean fix.
- **Clamping a backward clock forward to `last_snapshot_ts`.** That would hide an out-of-order event. Backdated events fail closed.
- **A blanket `S_struct <= max_s_struct` fuzzer assertion.** Equity shrinkage can leave an untouched fault domain above the cap. The fuzzer asserts the precise property: new risk never pushes a touched domain past the cap, and the worst-domain ratio never rises above the cap unless it was already above it.
- **External head-hash anchoring.** It is the right operational mitigation for tail truncation, but it is a deployment step.

---

## 7. Second-Round Adversarial Audit Remediation & Live v3 Verification (2026-11-27)

A targeted adversarial probe of commit `d33f32c` found fourteen defect groups: two critical boundary/availability bugs, a live exit-slippage regression, several `RiskCore` accounting and Canary edge cases, and gaps in the fuzzer and fault drills. The fixes are in commits `764c48a` (core), `332f651` (sidecar, forensics, CLI), `28029bc` (paper runner), `b183c67` (supporting adapters and contract), and `8ae8145` (regressions, fault drill, live v3 artifacts). This section preserves Sections 1–6 as history.

### 7.1 Defect-by-defect resolution

| # | Severity | Defect | Fix and symbol | Regression |
| :--- | :--- | :--- | :--- | :--- |
| 1 | Critical | `released_unrealized_pnl` was checked against the sleeve's net mark. A multi-position sleeve closing a losing leg while net unrealized PnL was positive or zero failed closed with `recon_mismatch=True`. Opening fills could also release unrealized PnL. | `RiskCore.on_fill` rejects any release on `is_close=False`; a close subtracts the supplied finite leg mark without comparing it to the sleeve net. Omitting the release on a multi-position close fails closed. | `test_multi_position_release_uses_explicit_leg_mark` covers net `+100` and net `0`, a missing release, and an opening-fill release. |
| 2 | Critical | A slippage shock while already in Canary returned early without resetting probation. Floor breaches were skipped on `counts_for_canary=False` fills and on snapshots with no sleeve marks. Canary unlock hardcoded `0.85`, silently loosening a stricter `initial_floor_ratio`. | `_enter_canary(..., restart=True)` always resets the probation counters. `_check_floor_breach` runs after every fill and across every sleeve after each snapshot. Unlock uses `max(0.85, initial_floor_ratio)`. | `test_canary_slippage_shock_restarts_probation`, `test_floor_breach_is_checked_on_partial_fills_and_empty_snapshot_marks`, `test_canary_unlock_respects_stricter_initial_floor`. |
| 3 | Critical | `_available_price_notional` used a 32-step bisection that lost precision for huge intents. The first closed-form replacement then used the wrong hedged regime boundary (`opposite + alpha*own` instead of `(1+alpha)*opposite`) and overestimated capacity between the thresholds. | Exact piecewise linear solution in `RiskCore._available_price_notional`, with the boundary at `(1+alpha)*opposite`. A 20,000-case randomized comparison against bisection found zero mismatches. | `test_exact_price_capacity_and_huge_desired_notional` asserts `M=95`, `M=100`, `M=110`, and `desired_notional=1e14`. |
| 4 | High | An approval in `(1e-6, 0.005)` inserted a non-zero `in_flight` position while returning `approved_notional=0.0`. | `evaluate` floors approved notional to cents, rejects at `<= 0.0` with `order_id=None`, and stores the same rounded value in `in_flight`. | `test_sub_cent_approval_is_rejected_without_reservation`. |
| 5 | High | When the sleeve ledger total was `<= 0`, reconciliation silently cleared `recon_mismatch` even with a positive confirmed equity. | `on_snapshot` compares confirmed equity against `max(0.0, ledger_total)` and fails closed on any gap above `1e-6`. | `test_non_positive_ledger_reconciles_against_confirmed_equity`. |
| 6 | High | `clock_high_water` was not persisted; `total_equity` was updated inconsistently; withdrawals left `vault_hwm` inflated; re-funding a zeroed sleeve left `floor > equity`; empty return seeds and invalid cancel IDs were accepted. | `dump_state`/`load_state` persist and validate `clock_high_water` while keeping `last_snapshot_ts=None`. `_sync_total_equity` is used on registration, flows, fills, and load. Non-sweep withdrawals scale `vault_hwm`; zero-equity deposits rebase floor, EMA, and HWM. `observe_returns` rejects empty input; `on_cancel` validates text. | `test_clock_high_water_survives_restart`, `test_capital_flow_rebases_zero_equity_and_scales_vault_hwm`, `test_capital_flow_fail_closed`, `test_observe_returns_does_not_renew_lease`. |
| 7 | Critical | `/evaluate` called `tuple()` on `risk_roots` without a shape check, so `"ETH"` became `("E","T","H")` and bypassed the `S_struct` look-through domain. Malformed numeric intent fields could reach the audit log and crash forensics. | `sidecar.py` requires an intent object and a list/tuple `risk_roots` before conversion, then calls `RiskCore._validate_intent` before evaluation or audit. Invalid payloads return 400 with `evaluate_rejected`. | `test_sidecar_http_boundaries_fail_closed_without_bricking_forensics` covers string roots, non-numeric notional, `NaN`, forensics analysis, and clean restart. |
| 8 | High | `POST /seed_returns` with `[]` raised after validation and returned HTTP 500. | Empty returns are rejected by the core and audited as `seed_returns_rejected` with HTTP 400. | Same sidecar boundary test. |
| 9 | Medium | `/cancel` accepted `null`, numbers, and empty strings. | `on_cancel` requires a non-empty string; the route returns 400 with `cancel_rejected`. | Same sidecar boundary test. |
| 10 | Critical | `GET /snapshot` could invoke a state-mutating route and fail closed, halting trading. `Content-Length` was parsed outside error handling with no size cap. | GET is limited to `/health`; POST-only routes return 405 and unknown paths 404. POST `/health` returns 405. Missing, negative, or non-integer lengths return 400; bodies above 1 MiB return 413. | `test_sidecar_http_boundaries_fail_closed_without_bricking_forensics` uses a real HTTP server and asserts `recon_mismatch` stays false after `GET /snapshot` and `GET /fill`. |
| 11 | Medium | Sidecar state writes were not crash-safe and `handle()` accepted boolean clocks. | `_persist_atomic` uses same-directory `mkstemp`, `flush`, `fsync`, and `os.replace`; boolean or non-finite clocks return 400. | `test_sidecar_rejects_boolean_numeric_payloads` and the boundary suite. |
| 12 | High | Forensics could crash on a hash-valid record with malformed numeric fields, and rejected events were invisible. | Hash recomputation uses `allow_nan=False`; numeric fields are checked with `math.isfinite` and skipped when invalid; `ForensicsReport.rejected_events` counts `*_rejected` events. | `test_forensics_rejects_unhashed_and_malformed_records` and sidecar restart test. |
| 13 | Medium | CLI X-Ray output was non-atomic, JSON `risk_roots` arrays were not converted to tuples, and reduce-only decisions printed bare `Infinity`. | `cli.py` uses `_atomic_write` for X-Ray, converts list/tuple roots on both positions and intents, and serializes decisions with `json_safe`. | CLI smoke test prints strict JSON with `"s_price": "Infinity"` and `order_id: null`. |
| 14 | Critical | The stale-exit fix set `decision_mid = book.mid` on every exit, erasing normal next-tick slippage. End-of-run summary indexed `ticks[-1]["mid"]` and could crash on an error tick. `_close_at_end` did not record its decision or retry thin-book partials. Paper evaluation responses were indexed without checking status; book timestamps were not validated. | `hyperliquid_paper.py` uses the decision mid unless `stale_delay > 0`, finds the last valid mid, records end-of-run decisions and fills, retries partial exits up to three times, checks HTTP 200, and requires a positive integer exchange timestamp. | `test_paper_normal_exit_uses_decision_mid_and_triggers_canary_on_gap`, `test_paper_stale_exit_refreshes_reference_and_records_delay`, `test_paper_end_of_run_records_decision_and_last_mid_ignores_error_tick`, `test_paper_end_of_run_retries_thin_book_partial`, and `drill_normal_exit_gap_triggers_canary`. |

Supporting changes: `market_stress.py` rejects non-finite telemetry and `max_mult < 1.0`; `adapter_example.py` validates `expected_price` before evaluation so a zero price cannot leak a reservation; `reference_bot.py` routes carry exits through audited `reduce_only` evaluation; `ExAnteRiskGuard.sol` emits `ConfigLoosened`, validates constructor inputs, and documents that Solidity `isLong` identifies the reduced position side while Python uses execution `side`. Tests: `test_market_stress_rejects_non_finite_and_invalid_bounds`, `test_adapter_rejects_invalid_expected_price_without_reservation`, and the reference-bot suite.

### 7.2 Verification evidence

- `python3 run_all.py` -> all nine suites passed, zero skips.
- `python3 test_invariants.py` -> `FUZZER PASSED 5000 ADVERSARIAL STEPS WITH ZERO INVARIANT VIOLATIONS!` with `eval=2081`, `snap=1252`, `fill_entry=174`, `fill_close=176`, `fill_partial=70`, `cfg=360`, `timelock=347`, `apply=13`, `capital_flow=278`, `clock_attack=234`, `recon_halt=178`, `canary=260`, `slippage_shock=43`, `canary_slippage_reset=42`, `multi_position_release=43`, `restart_clock=138`, `risk_roots=858`, `stress_gt1=770`, `hedged_snapshot=129`, `invalid_intent=114`. Required paths fail the run if their counter is zero.
- `python3 test_fault_injection.py` -> seven drills passed: `S_price` binding, independent-ledger reconciliation halt with a successful reduce-only exit, Canary probation and gated unlock, a normal next-tick exit gap tripping Canary, stale pending expiry, frozen-book lease expiry, and clean/tampered forensics.
- `python3 pipeline_demo.py` -> baseline unchanged: Honest Trend protected median `$27,872`, p10 `$13,164`, max drawdown `26.7%`; Smooth Tail-Bomb blocked at `$10,000`; Overfit Scalper protected median `$9,744`, max drawdown `2.9%`.
- CLI smoke: `xray` -> `DEPLOY_ACTIVE (min_s_price=7.6, vol_floor=5.8%)`; `init` + `eval --reduce-only` -> strict JSON with `"s_price": "Infinity"` and `order_id: null`.

### 7.3 Fresh live run (v3)

The v3 session ran for 900.545 seconds from 2026-11-27 16:38:31 to 16:53:31 local time (13:08:31–13:23:31 UTC), using only public `POST https://api.hyperliquid.xyz/info` payloads. No keys, authenticated endpoints, or real orders were used. `live_run/` and `live_run_v2/` were left untouched.

| Metric | v3 observed |
| :--- | :--- |
| Ticks / valid books / audit events | 451 / 450 / 470 |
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
| Requested / approved notional | $39,983.81 → $11,995.13 (70.0% shaved) |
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
| `sha256sum` audit / ticks / summary | `8615796790027785935faf9c8f435e7a4504440226384f9bbd05a2fd942cbf29` / `bd5471b73b3841939da130a6ac364f18ab20521ab06ba9d2efbf48801a8ce585` / `4270fd78e5cca01158248730b553168be630436db41283b6e5e9a67b1d77b010` |

`summary.risk.s_struct_on_decisions.n` equals `forensics.total_evaluations` at 8, so the end-of-run decision is included in both. The four exit-slippage values vary with actual next-tick price movement; they are not the flat half-spread `0.081 bps` seen in v2. Two trades walked two displayed levels on both entry and exit, which is direct evidence that `levels_consumed` is backed by committed telemetry.

What v3 proved: the public-data adapter drives the real `SidecarEngine` / `RiskCore` / `Forensics` loop; the structural cap resizes every entry; reduce-only exits are allowed; displayed-book VWAP, taker fees, and next-tick execution are applied; entry and exit depth are persisted; the independent broker ledger reconciles; the decision count matches forensics; and the SHA-256 chain verifies over 470 events with tamper detection.

What v3 could not prove: an edge or profitability (four trades from an arbitrary momentum probe); tail resilience (the window was calm, with no crash, funding flip, outage, frozen book, Canary event, or reconciliation halt); fill realism beyond displayed depth (queue position, hidden liquidity, and market impact are absent); funding or cross-margin behavior (not simulated); or the absolute `S_price` level as a market forecast (`sigma_eff` was dominated by the 3% volatility floor). The deterministic drills cover the stressed paths, not the live session.

### 7.4 Remaining structural limits and explicit non-claims

- The paper broker is an internal model. A zero ledger gap proves consistent accounting, not exchange truth.
- Displayed L2 depth is not guaranteed executable depth. Walking two levels shows the adapter consumed the book, not that a real queue would have filled.
- Funding payments, cross-margin, liquidation, maker rebates, and queue position remain unmodeled.
- A 15-minute calm window cannot establish tail resilience or an edge. The four-trade PnL is descriptive.
- `sigma_eff` is dominated by the 3% daily `vol_floor`; `horizon_days=1.0` is a conservative floor for a short probe.
- `spread_vs_normal` and `liq_wall_dist_pct` remain neutral because the public endpoint does not provide a 30-day median spread or liquidation clusters.
- The hash chain detects modification and insertion, not truncation of final records. Anchor the head hash externally for that.
- The Solidity contract remains an unaudited blueprint with operator-supplied equity and volatility, venue and asset exposure only, and a documented `reduceOnly` dollar-vol drift.
- A restart mid-trade restores sleeves but not positions or in-flight orders. The core fails closed until a fresh snapshot; the adapter must reconcile positions before resuming.

### 7.5 What I deliberately did not add

- **A position registry in the Solidity contract.** It would fix `reduceOnly` dollar-vol drift but adds state and a larger attack surface to a blueprint.
- **A WebSocket stream, database, async framework, or queue.** REST polling at two seconds and JSONL were sufficient.
- **Funding-payment, cross-margin, or queue-position simulation.** These need exchange state or a separate execution-research system.
- **Magic threshold tuning to improve paper PnL.** The friction hurdle stayed at `2 * fee_bps + spread_bps`.
- **A compatibility shim for malformed payloads or the removed `position_side` field.** Both fail closed or are gone.
- **Clamping a backward clock forward.** Backdated events fail closed instead of being silently rewritten.
- **External head-hash anchoring.** It is the right operational mitigation for tail truncation, but it is a deployment step.

---

## 8. Third-Round Pre-Freeze Remediation, `v0.2.0` Freeze, Path A, and Live v4 (2026-11-27)

### 8.1 Final pre-freeze defects

An independent line-by-line audit of `9201e65` found twelve remaining issues. Each was fixed at the level where the invariant lives, then frozen.

| # | Defect | Fix | Regression test |
| :--- | :--- | :--- | :--- |
| 1 | Canary wall-time gate could be backdated to a stale snapshot heartbeat, unlocking in seconds | `on_fill` uses `enter_ts = max(heartbeat, fill timestamp)` for both slippage shocks and floor breaches | `test_canary_stale_snapshot_does_not_unlock_early` |
| 2 | Unbounded `released_unrealized_pnl` could inflate `total_equity` and `S_struct` capacity | `_sync_total_equity` sums `equity + min(0.0, unrealized_pnl)`; reconciliation keeps the exact marked ledger | `test_conservative_total_equity_blocks_unconfirmed_gain_inflation` |
| 3 | `suggest_vault_sweep` accepted `NaN`, `sweep_ratio > 1`, negative `trigger_pct` | Explicit finite and range validation raising `ValueError` | `test_suggest_vault_sweep_rejects_invalid_bounds` |
| 4 | `reduce_only` dust (`0.001`) rounded to `0.0` | Positive sub-cent dust preserved; rounding never exceeds the requested notional | `test_reduce_only_preserves_sub_cent_dust` |
| 5 | `load_state` raised inconsistent `TypeError`/`KeyError`/`AttributeError` on malformed shapes | Structural validation of root, `cfg`, `sleeves`, `vols`, and `pending_cfg`, all as `ValueError` | `test_load_state_rejects_malformed_shapes` |
| 6 | `sidecar.py` called a private validator | Public `RiskCore.validate_intent` (private alias retained internally) | `test_public_validate_intent_api` |
| 7 | `cli.py xray --out` crashed on negative-edge CSVs (`trades_for_95pct_proof = inf`) | Payload normalized through `_json_safe` before strict serialization | `test_cli_xray_negative_edge_writes_strict_json` |
| 8 | `SidecarEngine._audit` failed when the audit parent directory did not exist, and did not fsync | Parent directory created; `flush()` + `os.fsync()` on every append | `test_sidecar_creates_nested_audit_parent` |
| 9 | `ExAnteRiskGuard.requestConfigUpdate` accepted zero/oversized safety thresholds | `InvalidConfig()` guard mirroring the constructor | Manual review (no Solidity toolchain in this environment) |
| 10 | Reference bot double-stepped Canary/EMA on carry exit days | Zero-PnL carry close passes `counts_for_canary=False`; `run_reference_bot(audit_out=...)` exposes the audit trail | `test_reference_bot_carry_exit_does_not_double_step_canary` |
| 11 | Paper runner: NTP step-backs, unweighted exit slippage, non-finite seed returns, stale default output dir | `LocalMonotonicClock`; quantity-weighted `exit_slippage_bps` with per-fill records; finite seed validation; default `live_run_v4` | `test_paper_quantity_weighted_exit_slippage`, `test_paper_local_clock_survives_wall_clock_step_back`, `test_paper_seed_volatility_rejects_non_finite` |
| 12 | Tests sent the JSON string `"NaN"` instead of a literal `NaN` token; fuzzer reconciliation assertion was stale | Real HTTP server now receives literal `NaN`/`Infinity`; fuzzer mirrors the non-positive-ledger rule | `test_sidecar_http_boundaries_fail_closed_without_bricking_forensics`, `test_invariants.py` |

`v0.2.0` was tagged at `db5c258` after all ten verification suites passed on a clean tree. From that point `risk_core.py`, `sidecar.py`, `forensics.py`, and `xray.py` are frozen; `git diff v0.2.0..HEAD -- risk_core.py sidecar.py forensics.py xray.py` is empty.

### 8.2 Path A real-data study

`research/` holds a committed, SHA-256-manifested Hyperliquid snapshot (2,001 daily candles and 30,526 funding records per coin for BTC/ETH/SOL) and a stdlib-only 5-stage study. Honest outcome: no trend parameter set passed the in-sample gates (every cell's mean turns negative after removing the top three trades), and six carry cells passed the IS gates; the selected candidate then earned only `DEPLOY_COLD_START_CANARY` under `LAB_OVERFIT_RISK` (t = 1.65 against an 18-trial noise bar of 3.40). The holdout replay through frozen `v0.2.0` halved trend drawdown (31.4% raw → 14.0% protected) and cut carry exposure. Details and tables are in `docs/03` Experiment 14.

### 8.3 Live v4 metrics (30 minutes, frozen `v0.2.0`)

| Metric | Value |
| :--- | :--- |
| Duration | 1,801.6 s, 19:08:48 → 19:38:50 local (15:38:48 → 16:08:50 UTC) |
| Ticks / valid books | 781 / 780 |
| Audit events / evaluations | 840 / 28 (`s_struct_on_decisions.n = 28`) |
| Actions | 14 `RESIZE` (`CAPPED_BY_S_STRUCT`), 14 `ALLOW` (`REDUCE_ONLY_ALWAYS_ALLOWED`) |
| Requested → approved notional | $139,611.77 → $41,883.48 (70.0% shaved) |
| Entry `S_price` | n=14, min 21.79, median 21.955, max 22.22 |
| `S_struct` on decisions | n=28, median 0.15, max 0.30 |
| `sigma_eff` | 0.0300 on every tick (3% floor binding) |
| Spread | median 0.1667 bps, p95 0.6668 bps, max 3.9995 bps |
| Book / context latency | median 484 ms / 1,320 ms; p95 1,974 ms / 3,973 ms |
| Stress multiplier | 1.000 throughout |
| Trades | 14, 1 win, gross −$10.06, fees $41.88, net −$51.94 |
| Max drawdown | 0.519% |
| Broker cash / core sleeve / gap | $9,948.05846489 / $9,948.05846489 / $0.00 |
| HTTP | 942 requests, 5 retries, 5 reconnects |
| `levels_consumed` | entries 1–7 (mean 1.5), exits 1–2 (mean 1.07) |
| Forensics | chain verified, head `63b4cac374559f0fbb0fed29da62a652a7c454cfc3288ff15223089b4ed87cb5`; tampered copy detected at line 147 |
| `sha256sum` | audit `b173940a186dbb6bceeddfd4cd25839bf96574543a1e450c90822c72ead29532`; ticks `5841492ae2dc13459a10fd186075f3a87acefd363089359eec5ecb30b7c6161a`; summary `74cb18c8d4ca5b4f8556fc24cee61c53311f1112168d2394ca5303ae5e7a2db8`; state `336ddd99086810abbb1b43d2bef3177fa18290dc1f0125188273781831b721b9` |

`exit_slippage_bps` for the 14 exits: 2.662407, 1.250010, 0.303446, −2.251670, −0.416663, 0.750244, 3.585335, −1.913016, 0.832044, −2.581505, 2.585466, 0.250156, 0.083374, 0.083335. Each was recomputed independently from `ticks.jsonl` (`decision_mid` and `fill_price` on the exit action) and matches to six decimals, with the sign convention following the execution side. The two 0.083 values are the half-spread of a 0.1667 bps book on ticks where the mid did not move. This is direct evidence that normal exits still measure decision-tick-to-execution-tick slippage and are not flattened to half-spread.

`live_run/`, `live_run_v2/`, and `live_run_v3/` are untouched: `git diff 9201e65..HEAD -- live_run live_run_v2 live_run_v3` is empty.

### 8.4 Explicit non-claims

- The 30-minute window was calm: stress 1.000, `sigma_eff` pinned to the 3% floor, no funding flip, no outage, no frozen book, no Canary event, no reconciliation halt. Those paths are covered only by deterministic drills.
- Fourteen round trips cannot establish an edge, tail resilience, or profitability. Fees ($41.88) dominated gross PnL (−$10.06).
- Paper fills assume displayed depth is executable and ignore queue position, hidden liquidity, funding payments, cross-margin, liquidation, and maker rebates.
- A zero broker-to-core gap proves the paper fills and fees were recorded consistently; it does not prove exchange truth.
- Path A is one 70/30 split of one window with 18 trials and nine holdout trades per sleeve. The carry result sits inside the statistical fog and the trend result is negative.
- The audit head hash is run-specific integrity evidence, not a reproducible byte value; only `reports/path_a_summary.json`'s `metrics_sha256` is deterministic.

---

## 9. Post-Audit Remediation, `v0.2.1` Freeze, Path A Re-Run and Live v5 (2026-11-28)

An independent line-by-line audit of `357a048` found concrete defects in the core, sidecar, forensics, adapters, the Path A harness, the paper runner, plus repository bloat and documentation drift. This section records the remediation and the fresh post-audit evidence.

### 9.1 Defects fixed

| # | Defect | Root cause | Fix | Regression |
| :--- | :--- | :--- | :--- | :--- |
| 1 | Canary stacking loophole | Canary capped each order by `eff_eq*canary_ratio` without subtracting committed exposure; `S_price` is bypassed in Canary | `remaining_canary = eff_eq*canary_ratio - used_canary`; `approved = min(desired, remaining_canary, cap_struct)` | `test_canary_capacity_is_total_sleeve_exposure`; fuzzer Canary cap |
| 2a | Sidecar NTP step-back | HTTP handlers passed raw `time.time()` | shared `LocalMonotonicClock`; engine `clock` injectable | `test_sidecar_http_clock_survives_wall_step_back` |
| 2b | Audit hash advanced before disk write | `last_audit_hash` set before `write`/`fsync` | write/flush/fsync first, then advance hash | `test_sidecar_monotonic_clock_and_audit_hash_order` |
| 3 | `clock_skew_rejects` hidden | ForensicsReport did not count `CLOCK_SKEW_DETECTED` | added field + print | `test_forensics_reports_clock_skew_rejects` |
| 4 | Negative telemetry accepted | `market_stress` only rejected NaN/Inf/bool | reject negative `oi_to_spot_ratio`/`abs_funding_annual`/`liq_wall_dist_pct`, non-positive `spread_vs_normal` | `test_market_stress_rejects_non_finite_and_invalid_bounds` |
| 5 | Multi-strategy uPnL misattribution | summed all positions into one sleeve; dropped `released_unrealized_pnl` | group by `strategy_id`; pass release on reduce-only | `test_adapter_multistrategy_upnl_and_reduce_only_release` |
| 6 | Inverse short PnL | Coin-M formula on linear USD | `(entry-price)/entry` | `test_reference_bot_linear_short_pnl` |
| 7 | `cli init` non-determinism | stamped `time.time()` | `--now` (validated finite) | `test_cli_init_now_is_deterministic` |
| 8a | Stale-book snapshots | context fetched after book | context before book; `last_context_at` from context receive time | `test_paper_context_refresh_precedes_book` |
| 8b | End-of-run exit mid | always used final book mid | `_exit_reference` preserves pending decision mid; records `outage_gap_bps` | `test_paper_end_of_run_preserves_pending_decision_mid_and_outage_gap` |
| 9 | Path A Stage 5 clock collision | trend/carry reused `now+1` | one strictly monotonic intra-day cursor | `test_same_day_collision_is_clock_clean` |
| 10 | Path A duplicated/mislabeled runs | same dual books under three names | distinct `trend_diagnostic_protected`, `carry_default_protected`, `carry_plan_protected`, `dual_sleeve` | `test_full_harness_on_synthetic_fixture` |
| 11 | Path A empty vol / friction / t-stat / last-bar / split / plateau / paths | several | `/seed_returns` + `asset_daily_returns`; identical `(fee+slip)` cost; sample stdev; last-bar guard; carry split on its own funding window; full ±30% neighbourhood; no absolute paths | `test_t_stat_matches_xray_formula`, `test_last_bar_exit_no_indexerror`, `test_full_harness_on_synthetic_fixture` |
| 12 | Repo bloat & doc drift | raw logs/data committed | purge + `.gitignore` + retention policy + `test_hygiene.py` | `test_hygiene.py` |

### 9.2 `v0.2.1` freeze

`v0.2.1` tags the core after Phase 1. `git diff v0.2.1..HEAD -- risk_core.py sidecar.py forensics.py xray.py` is empty: the core is frozen for the research and live phases.

### 9.3 Repository bloat cleanup and retention policy

Tracked size fell from 12,537,505 bytes to 663,903 bytes across 34 files. Removed: `live_run/`–`live_run_v4/`, `research/data/*.json`, `research/results/*.jsonl`/`*_state.json`, and `__pycache__/`. `.gitignore` now excludes `live_run*/`, `artifacts/`, `research/data/*.json`, and `research/results/*.jsonl`/`*_state.json`. Every fresh run verifies raw files, writes a compact dated summary to `reports/`, then purges the raw files. `test_hygiene.py` enforces the policy (no tracked file > 250 KB, no raw logs, no home-directory absolute paths, tracked tree < 1 MB, suite count matches docs).

### 9.4 Fresh Path A real-data run

Public read-only `info` only. 2,001 daily candles and 30,538 funding records per coin; common funding window 2023-05-12 -> 2026-11-28; 0 candle gaps; 630 zero-volume backfill days disclosed. Deterministic `metrics_sha256 = 5690095bd8e06b12953b690e5bd873ad9b021754dc59e332e624d139916952de` across two runs.

| Sleeve | IS window | OOS window | IS result | Holdout | Decision |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Trend (Donchian) | 2021-06-06 -> 2025-04-05 | 2025-04-06 -> 2026-11-27 | all 9 cells top-3-driven (`mean_without_top3 < 0`) | 9 trades, -13.90%, `DANGEROUS`, t=-0.38 | `BLOCKED_IS_GATES_FAILED` |
| Carry (funding) | 2023-06-08 -> 2025-11-11 | 2025-11-12 -> 2026-11-27 | 6 cells eligible (corrected in §11; an earlier revision said 4); 19.5%/5.0% selected | 0 trades | `BLOCKED_INSUFFICIENT_HOLDOUT_SAMPLE` |

Stage 5 through frozen `v0.2.1`: `trend_diagnostic_protected` raw -13.90% vs protected -3.61% (max DD 31.4% -> 12.9%, 9 trades, 18 evals); carry standalone honestly empty/blocked; `dual_sleeve` trend +1.87% (5 trades), carry 0.00%, shared BTC/hyperliquid `S_struct` bulkhead documented. All chains valid, `clock_skew_rejects=0`, `recon_halts=0`; tampered copies detected at line 1. Compact summary: `reports/path_a_summary.json`.

### 9.5 Fresh live public-data paper session (v5, frozen `v0.2.1`)

Command: `python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean`. Read-only, no keys, no authenticated endpoints, no real orders.

| Metric | Value |
| :--- | :--- |
| Duration | 900.098 s (06:34:28 -> 06:49:29 local, 2026-11-28) |
| Ticks / valid books | 450 / 450 |
| Audit events / evaluations | 460 / 4 (`s_struct_on_decisions.n = 4`, match) |
| Actions | 2 `RESIZE` (`CAPPED_BY_S_STRUCT`), 2 `ALLOW` (`REDUCE_ONLY_ALWAYS_ALLOWED`) |
| Entry `S_price` | n=2, 22.18-22.22 |
| `S_struct` on decisions | n=4, median 0.15, max 0.30 |
| `sigma_eff` | 0.0300 (calm; 3% floor binding) |
| Spread | median 0.1668 bps, p95 0.1669 bps, max 1.5007 bps |
| Book latency | median 428 ms, p95 593 ms, max 821 ms |
| Context latency | median 888 ms, p95 1,038 ms, max 1,421 ms |
| Context age | median 4.5 s, max 9.96 s |
| Max inter-tick gap | 3.62 s (the old 33.89 s blind gap is gone) |
| Trades | 2 round trips (`MAX_HOLD`), net -$7.9985, each exit `levels_consumed=1` |
| Exit `exit_slippage_bps` | 0.083378, 0.083410 (half-spread only; mid did not move) |
| Broker cash / core sleeve / gap | $9,992.00145787 / $9,992.00145787 / $0.00 |
| HTTP | 527 requests, 0 retries, 0 reconnects, connection reuse on |
| Forensics | chain verified, head `6a745b30316fbb1569ffda030e7017b0c75ec0e537f5f42d9d065db01a6e6533`; tampered copy detected at line 1 |
| `sha256sum` | audit `91d708952e2eacc0d47ccfacb5412f592c62a7adf351a5f568a2ab69fc4ae695`; ticks `4b59d91b8127dbf3ee4cbc7ffd3a26754ab9c93fae068b414d0e017b5143ddf2`; summary `784ebf159f267eb3310882de489cc83bfe7989ac6c9d29ee2400948b06ba075f`; state `ab7a26b940874192b2e5a4972577d7cd3f50ad3e043ff76a612fa6455fefa642` |

Both exits were recomputed independently from `decision_mid` and `fill_price` and match to six decimals. They equal the half-spread because the mid did not move between the decision tick and the execution tick in this calm window. Genuine next-tick gap capture is proven by the deterministic `drill_normal_exit_gap_triggers_canary` (exit slippage > 900 bps) and by the historical v4 run (exit slippage 2.66 to -2.58 bps). Compact summary: `reports/live_paper_summary.json`.

### 9.6 Explicit non-claims

- The live window was calm: stress 1.000, `sigma_eff` pinned to the 3% floor, no funding flip, no outage, no frozen book, no Canary event, no reconciliation halt. Those paths are covered only by deterministic drills.
- Two round trips cannot establish an edge, tail resilience, or profitability. Fees dominated gross PnL.
- Paper fills assume displayed depth is executable and ignore queue position, hidden liquidity, funding payments, cross-margin, liquidation, and maker rebates.
- A zero broker-to-core gap proves the paper fills and fees were recorded consistently; it does not prove exchange truth.
- Path A is one 70/30 split of one window with 18 trials. The trend edge is top-3-driven and fails IS; the carry candidate has no holdout trades. No deployable edge is claimed.
- The audit head hash is run-specific integrity evidence, not a reproducible byte value; only `metrics_sha256` is deterministic.

---

## 10. Post-Audit Remediation, `v0.2.2` Freeze, and Fresh v6 Evidence (2026-11-28)

A second post-audit pass found defects in the frozen core, the Path A harness, the paper runner, the adapters, the CLI, and the Solidity blueprint. They were fixed in four atomic commits, the core was re-frozen at `v0.2.2`, and Path A plus a fresh live session were re-run on real public data.

### 10.1 Defects fixed before the `v0.2.2` freeze

| Area | Defect | Fix | Regression |
| :--- | :--- | :--- | :--- |
| `risk_core.on_fill` | A partial close with `counts_for_canary=False` and no `released_unrealized_pnl` silently released `0.0`, double-counting the loss until the next snapshot | Require an explicit finite release for every partial close and every non-Canary close; fail closed otherwise | `test_partial_close_requires_explicit_released_upnl` |
| `risk_core.evaluate` | 8-character UUID prefix could silently overwrite an active `in_flight` reservation | Full `uuid.uuid4().hex` | `test_order_ids_are_full_uuid_hex_and_never_overwrite` |
| `sidecar` | Persist-before-audit split-brain on I/O failure | Audit-first `_commit`: snapshot pre-state, append and `fsync`, persist atomically, restore and set `recon_mismatch` on failure | `test_sidecar_audit_failure_rolls_back_mutation` |
| `sidecar` | Bare `NaN`/`Infinity` JSON accepted; no socket timeout; conflicting explicit config silently ignored | `parse_constant` rejection, 10-second handler timeout, `ValueError` on conflicting config | `test_sidecar_rejects_conflicting_config_on_load` |
| `forensics` | Internal blank lines skipped; Canary fill entries and sizing shave not surfaced | Blank lines invalidate the chain; added `canary_fill_entries`, `sizing_shaved_pct`, `total_rejected_notional`, `blank_lines` | `test_forensics_blank_lines_canary_entries_and_sizing_shave` |
| `xray` | Top-3 trim jumped from 0 to 50% of trades at `n=6`; all-positive streams unflagged | `k = min(3, max(0, n - 3))`; `NO_LOSING_TRADES_OBSERVED` | `test_xray_top3_trim_and_no_losing_trades_flag` |
| Path A Stage 5 | Look-ahead: today's close-to-close return fed into volatility before trading today's open | Pass `asset_returns[index - 1]` | `test_snapshot_never_uses_current_close_return` |
| Path A Stage 5 | Trend exit fee charged on entry notional; `_run_dual` accepted a dead `carry_config` | Exact `_trend_net_return` helper; explicit `dual_config` | `test_trend_fee_parity_and_same_day_actions` |
| Paper runner | `_stats` p95 returned the minimum for `n=2` | R-7 linear interpolation | `test_paper_stats_quantiles_are_ordered_for_small_samples` |
| Paper runner | Volatility frozen during sessions; no funding simulation | UTC-day rollover plus hourly-rate-limited intraday shock; hourly funding through broker and `/fill` | `test_paper_volatility_refreshes_on_day_rollover`, `drill_funding_boundary_zero_gap` |
| Paper runner | End-of-run close ignored exchange-time ordering and dropped a partial retry's decision mid | Reject backwards exchange time; refresh `pending_action` after a partial | `test_paper_end_of_run_rejects_backwards_exchange_time` |
| Adapter | Fill timestamp `ts + 0.1` broke consecutive orders; short slippage was favorable | `timestamp=ts`; adverse short fill; explicit `is_final_close` | `test_adapter_consecutive_orders_and_adverse_short_slippage` |
| `pipeline_demo` | Current-step return fed into the snapshot before trading | Previous step's return | docs/03 Experiment 3 re-recorded |
| `reference_bot` | Daily carry accrual counted as a completed Canary trade; trend exit fee on entry notional | Daily accrual `is_close=False`; cumulative return once on close; exit-notional fee | `test_reference_bot_carry_exit_does_not_double_step_canary` |
| `cli.py` | `--now` unvalidated in `eval`; permissive JSON; malformed plan/sleeve | Finite `--now`, strict JSON, structural plan/sleeve checks | `test_cli_eval_rejects_non_finite_now_and_json`, `test_cli_init_rejects_malformed_plan_and_sleeve` |
| `ExAnteRiskGuard.sol` | Zero notional and future oracle timestamps accepted; no operator rotation | `InvalidInput` guards and `setOperator` | `test/ExAnteRiskGuard.t.sol` (15 Foundry tests) |

### 10.2 Fresh Path A real-data study (`v0.2.2`)

Dataset: real public Hyperliquid daily candles (BTC/ETH/SOL, 2,001 bars, 2021-06-06 → 2026-11-27) and hourly funding (30,539 records per asset). Carry is split on its own hourly-funding window from 2023-06-08. Honest trial count `M = 18`.

| Sleeve | IS window | OOS window | IS outcome | Holdout | Decision |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Trend (Donchian) | 2021-06-06 → 2025-04-05 | 2025-04-06 → 2026-11-27 | all 9 cells top-3-driven (`mean_without_top3 < 0`) | 9 trades, -13.88%, `DANGEROUS`, t=-0.38 vs noise bar 3.40 | `BLOCKED_IS_GATES_FAILED` |
| Carry (funding) | 2023-06-08 → 2025-11-11 | 2025-11-12 → 2026-11-27 | 6 cells eligible (corrected in §11; an earlier revision said 4); 19.5%/5.0% selected | 0 trades | `BLOCKED_INSUFFICIENT_HOLDOUT_SAMPLE` |

Stage 5 through frozen `v0.2.2`: `trend_diagnostic_protected` raw -13.88% vs protected -3.44% (max DD 31.3% → 12.8%, 9 trades, 18 evals); carry standalone honestly empty/blocked; `dual_sleeve` trend +2.45% (5 trades), carry 0.00%, shared BTC/hyperliquid `S_struct` bulkhead documented. All chains valid, `clock_skew_rejects=0`, `recon_halts=0`; tampered copies detected (trend line 22, dual line 60). `metrics_sha256 = cd5b40ca9f18dece796b9f90c9916028a1d34ab0fe9417a08467338deba8b9cc`, identical across two runs. Compact summary: `reports/path_a_summary.json`.

### 10.3 Fresh live public-data paper session (v6, frozen `v0.2.2`)

Command: `python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean`. Read-only, no keys, no authenticated endpoints, no real orders.

| Metric | Value |
| :--- | :--- |
| Duration | 901.174 s (08:18:51 → 08:33:52 local, 2026-11-28) |
| Ticks / valid books | 449 / 449 |
| Audit events / evaluations | 455 / 2 (`s_struct_on_decisions.n = 2`, match) |
| Actions | 1 `RESIZE` (`CAPPED_BY_S_STRUCT`), 1 `ALLOW` (`REDUCE_ONLY_ALWAYS_ALLOWED`) |
| Entry `S_price` | 22.22 |
| `S_struct` on decisions | n=2, median 0.15, max 0.30 |
| `sigma_eff` | 0.0300 (calm; 3% floor binding) |
| Spread | median 0.1668 bps, p95 0.1669 bps, max 1.3349 bps |
| Book latency | median 422 ms, p95 896 ms, max 2,794 ms |
| Context latency | median 879 ms, p95 1,373 ms, max 2,086 ms |
| Context age | median 4.9 s, max 11.68 s |
| Max inter-tick gap | 4.22 s |
| Trades | 1 round trip (`MAX_HOLD`), net -$3.2002, entry and exit `levels_consumed=1` |
| Exit `exit_slippage_bps` | 0.083387 (decision mid 59,961.5 → fill 59,962.0; recomputed independently from `ticks.jsonl` and `audit.jsonl`) |
| Funding | 0 cashflows (no hour boundary crossed while a position was open) |
| Broker cash / core sleeve / gap | $9,996.79975983 / $9,996.79975983 / $0.00 |
| HTTP | 526 requests, 4 retries, 4 reconnects, connection reuse on |
| Forensics | chain verified, head `e772616087be0aa0ee57669ea179fbd07f03ffdc305e863613dbf31c91b0bc81`; tampered copy detected at line 241 |
| `sha256sum` | audit `1e65857030eab8f00d2a9f6329dcb6b25f800515e80d34f45924a5b9e1a662b9`; ticks `bc4f254e649dba5576b6078db047a69bd5e22abed773f7be0afe27207d9c0dfe`; summary `e721a9ea8f2e1b9a4cbc25200c3bc39ebc7ed182c1b3d2b662df869c3f903cbd`; state `8dcce7bf10d559450665e6ddc7fd4fb6eca994aaf6d32e15f94e5970611b881c` |

The summary stats are ordered (`min <= median <= p95 <= max`) after the quantile fix, and the broker-to-core gap is zero. The session was calm: no funding boundary, no Canary event, no outage, no frozen book. Those paths rest on the deterministic drills. The single trade is not evidence of an edge.

### 10.4 Non-claims

- Path A is one 70/30 split of one window with 18 trials. The trend edge is top-3-driven and fails IS; the carry candidate has no holdout trades. No deployable edge is claimed.
- Paper fills assume displayed depth is executable and ignore queue position, hidden liquidity, cross-margin, liquidation, and maker rebates.
- Funding uses the latest polled hourly rate applied once per crossed hour; intra-hour rate changes are not modeled.
- A zero broker-to-core gap proves consistent paper accounting, not exchange truth.
- The audit head hash is run-specific integrity evidence; only `metrics_sha256` is deterministic.

---

## 11. Post-Audit Remediation, `v0.2.3` Freeze, and Fresh v7 Evidence (2026-11-28)

A third line-by-line audit found defects at the core/sidecar/forensics boundary, in the live paper runner, the Path A harness, the reference bot, and the CLI. They were fixed in three atomic commits, the core was re-frozen at `v0.2.3`, and Path A plus a fresh 15-minute live session were re-run on real public data.

### 11.1 Defects fixed before the `v0.2.3` freeze

| Area | Defect | Fix | Regression |
| :--- | :--- | :--- | :--- |
| `risk_core.observe_returns` | A batch was applied element by element, so `[0.05, 0.08, NaN]` mutated `sigma` before raising | Validate the whole batch first, then apply | `test_seed_returns_is_atomic_and_sidecar_restores_pre_state` |
| `sidecar` `/seed_returns` | Rejection left the partially mutated core in memory | `_reject` restores the captured pre-state on every mutating route | `test_seed_returns_is_atomic_and_sidecar_restores_pre_state` |
| `risk_core` state | `recon_mismatch` was not serialized, so a restart silently un-halted; bare `NaN`/`Infinity` accepted | Persist and restore `recon_mismatch` (legacy default `False`, non-bool rejected); strict `parse_constant` | `test_recon_mismatch_roundtrip_legacy_and_strict_state_json`, `test_malformed_snapshot_fill_persists_halt_across_restart` |
| `sidecar` reject path | `reject_malformed` could raise `OSError` out of the HTTP handler | Audit-first, persist the halt, return a clean HTTP `500` on write failure | `test_reject_malformed_audit_io_failure_returns_500` |
| `forensics` | Canary entry on a sleeve's very first `/fill` was missed (`last_canary.get(sid)` was `None`) | Initialize `last_canary[sid]=False` on `register_sleeve`; honour prior `CANARY` evaluations | `test_forensics_counts_first_fill_canary_entry`, `test_forensics_does_not_count_preexisting_canary_fill` |
| Paper runner volatility | `_observe_market_volatility` returned `latest_daily_return`, replaying one stale return every 2 s; peak-only tracking was blind to upside shocks; the threshold was multiplied by `market_stress_mult` | Return only new observations, track peak and trough symmetrically, compare against un-stressed volatility | `test_paper_volatility_returns_only_new_observation`, `test_paper_volatility_detects_upside_shock_under_stress` |
| Paper runner exits | A multi-slice exit reported only the final slice's `raw_return` to Canary | Final fill reports full-trade `total_net / initial_notional`; non-final slices report `0.0` | `test_paper_partial_exit_final_fill_reports_full_trade_raw_return` |
| Paper runner funding | Broker mutated before `/fill`, so a rejected fill diverged the ledgers | `/fill` first, then `broker.apply_funding` | `test_paper_funding_fill_failure_leaves_broker_ledger_untouched`, `drill_funding_fill_failure_preserves_broker_ledger` |
| Paper runner JSON/summary | Public client accepted bare `NaN`; summary omitted `canary_fill_entries` | Strict `parse_constant`; include `canary_fill_entries` | `test_paper_public_client_rejects_nonfinite_json`, `test_paper_summary_includes_canary_fill_entries` |
| Path A Stage 5 | `asset_returns[max(0, index - 1)]` fed synthetic `0.0` on OOS days 0 and 1, decaying seeded `sigma_fast` by 64% | Aligned prior-completed-return array; `_snapshot` omits the key when `None`; negative equity raises | `test_stage5_prior_returns_avoid_synthetic_zero_and_lookahead`, `test_snapshot_omits_returns_when_no_prior_completed_bar`, `test_stage5_negative_equity_fails_closed` |
| `reference_bot` | Short exit notional used the long-only `t_not * (1 + gross_r)` | Exact `t_not * price / t_entry`, with entry and exit fees and net return | `test_reference_bot_short_exit_fee_uses_exit_notional` |
| `cli.py init` | `"deploy": "false"` was truthy and `start_in_canary` was coerced | Require real booleans before the refusal check | `test_cli_init_rejects_non_boolean_plan_flags` |

### 11.2 Fresh Path A real-data study (`v0.2.3`)

Dataset: real public Hyperliquid daily candles (BTC/ETH/SOL, 2,001 bars, 2021-06-06 → 2026-11-27) and hourly funding (30,543 records per asset, common window 2023-05-12 → 2026-11-28). Carry is split on its own hourly-funding window from 2023-06-08. Honest trial count `M = 18`. Complete funding days: 1,266 per coin.

| Sleeve | IS window | OOS window | IS outcome | Holdout | Decision |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Trend (Donchian) | 2021-06-06 → 2025-04-05 | 2025-04-06 → 2026-11-27 | all 9 cells top-3-driven (`mean_without_top3 < 0`) | 9 trades, -13.88%, `DANGEROUS`, t=-0.38 vs noise bar 3.40 | `BLOCKED_IS_GATES_FAILED` |
| Carry (funding) | 2023-06-08 → 2025-11-11 | 2025-11-12 → 2026-11-27 | 6 cells eligible; 19.5%/5.0% selected | 0 trades | `BLOCKED_INSUFFICIENT_HOLDOUT_SAMPLE` |

Stage 5 through frozen `v0.2.3`: `trend_diagnostic_protected` raw -13.88% vs protected -3.44% (max DD 31.3% → 12.8%, 9 trades, 18 evals); carry standalone honestly empty/blocked; `dual_sleeve` trend +2.45% (5 trades), carry 0.00%, shared BTC/hyperliquid `S_struct` bulkhead documented. All chains valid (`a434cf97…`, `1a04db04…`), `clock_skew_rejects=0`, `recon_halts=0`; tampered copies detected (trend line 21, dual line 59). `metrics_sha256 = cd5b40ca9f18dece796b9f90c9916028a1d34ab0fe9417a08467338deba8b9cc`, identical across two runs. Compact summary: `reports/path_a_summary.json` (23,442 bytes, no absolute paths).

The Stage 5 volatility path is now honest: seeded `sigma_fast` is `0.009972`, `0.007693` under the old two-synthetic-zero path, and `0.029205` under the corrected prior-completed-return path. The realized replay metrics are unchanged because the first trend entry is on OOS day 17 and the structural bulkhead bound every entry. That is an honest null result for PnL, not a claim that the old indexing was harmless.

### 11.3 Fresh live public-data paper session (v7, frozen `v0.2.3`)

Command: `python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean`. Read-only, no keys, no authenticated endpoints, no real orders.

| Metric | Value |
| :--- | :--- |
| Duration | 900.08 s (12:28:12 → 12:43:12 local, 2026-11-28) |
| Ticks / valid books | 450 / 450 |
| Audit events / evaluations | 456 / 2 (`s_struct_on_decisions.n = 2`, match) |
| Actions | 1 `RESIZE` (`CAPPED_BY_S_STRUCT`), 1 `ALLOW` (`REDUCE_ONLY_ALWAYS_ALLOWED`) |
| Entry `S_price` | 22.22 |
| `S_struct` on decisions | n=2, median 0.15, max 0.30 |
| `sigma_eff` | 0.0300 at all 450 ticks (3% floor binding); `latest_daily_return = null` |
| Spread | median 0.167815 bps, p95 0.167956 bps, max 1.67774 bps |
| Book latency | median 412 ms, p95 596 ms, max 795 ms |
| Context latency | median 904 ms, p95 1,079 ms, max 1,272 ms |
| Context age | median 4.51 s, max 9.93 s |
| Max inter-tick gap | 3.29 s |
| Trades | 1 round trip (`MAX_HOLD`, 123.8 s), net -$3.9055, entry and exit `levels_consumed=1` |
| Exit `exit_slippage_bps` | 0.083905 (decision mid 59,591.5 → fill 59,591.0; recomputed from `exit_fills` and the audit `/fill` record, whose execution-side sign is -0.083905 bps) |
| Funding | 0 cashflows (no hour boundary crossed while a position was open) |
| Broker cash / core sleeve / gap | $9,996.09454948 / $9,996.09454948 / $0.00 |
| HTTP | 527 requests, 0 retries, 0 reconnects, connection reuse on |
| Forensics | chain verified, head `e894293086ff010e4c9ce5c2c2349908ac3dbd688b33b07c01545e6fe58221c3`; tampered copy detected at line 234; `clock_skew_rejects=0`, `canary_fill_entries=0` |
| `sha256sum` | audit `a888a4bacf469f87f55a5f2cd2929ca7fb8d84394432d60f2584aac311bb2ab1`; ticks `31433742eafea7232606d13644db60d931dfe6255bd08113b5f4ec0a4898e8ba`; summary `4513c93db7d25ad3b6a3269559eba43a10760b0001f4c562c7f5d3a867f54775`; state `9be6098416723b0b39f2c9fc4f0d243d53980fb312984e64c15a94f433131c67` |

`sigma_eff` staying exactly at the floor with `latest_daily_return = null` is the observable evidence that calm ticks no longer replay a stale return into `/snapshot`. The session was calm: no funding boundary, no Canary event, no outage, no frozen book. Those paths rest on the deterministic drills. The single trade is not evidence of an edge; gross PnL was -$0.91 and fees were $3.00.

### 11.4 Non-claims

- Path A is one 70/30 split of one window with 18 trials. The trend edge is top-3-driven and fails IS; the carry candidate has no holdout trades. No deployable edge is claimed.
- The unchanged `metrics_sha256` across `v0.2.2` and `v0.2.3` is explained by the first trade occurring after the corrected volatility transient; it is not evidence that the old indexing was correct.
- Paper fills assume displayed depth is executable and ignore queue position, hidden liquidity, cross-margin, liquidation, and maker rebates.
- Funding uses the latest polled hourly rate applied once per crossed hour; intra-hour rate changes are not modeled.
- A zero broker-to-core gap proves consistent paper accounting, not exchange truth.
- The audit head hash is run-specific integrity evidence; only `metrics_sha256` is deterministic.

---

## Reproduction

```bash
python3 run_all.py                      # 11 suites, including the offline Path A harness and hygiene gate
python3 pipeline_demo.py                # baseline out-of-sample replay
python3 test_invariants.py              # 5,000-step adversarial fuzzer
python3 test_fault_injection.py         # deterministic fault drills
python3 research/fetch_public_data.py --clean
python3 research/strategy_research.py --clean
python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean
python3 forensics.py artifacts/live_latest/audit.jsonl
```

Artifacts: raw run files (`ticks.jsonl`, `audit.jsonl`, `state.json`, `run.log`) and raw datasets are git-ignored and purged after verification. Only compact, dated summaries are tracked: `reports/path_a_summary.json` and `reports/live_paper_summary.json`. Historical v1–v4 raw logs were removed under the retention policy; their compact metrics remain in Sections 4–8 and `docs/06_IMPLEMENTATION_LOG.md`. The implementation log records the order of work, including aborted probe attempts and the corrective commits.

---

## 12. Post-Audit Remediation, `v0.2.4` Freeze, Path A Re-Run and Live v8 (2026-11-28)

A fourth line-by-line audit found defects at the core/sidecar boundary, in the Solidity blueprint, the Path A harness, the live paper runner, the reference bot, the CLI, and the exchange adapter. They were fixed in four atomic commits, the core was re-frozen at `v0.2.4`, and Path A plus a fresh 15-minute live session were re-run on real public data.

### 12.1 Defects fixed before the `v0.2.4` freeze

- **Runtime rollback wiped live state.** `_commit` / `_reject` restored `dump_state()`, which omits `positions`, `in_flight`, `last_snapshot_ts`, and `market_stress_mult`. A rejected mutating route could therefore wipe open positions and order reservations. Added in-memory `snapshot_runtime_state()` / `restore_runtime_state()`; disk state remains fail-closed for cold restarts.
- **HTTP clock race.** The engine read its clock outside `self.lock`, so concurrent requests could be timestamped out of order and trip `CLOCK_SKEW_DETECTED`. The clock is now read inside the lock when `now` is omitted.
- **Sticky fault halt.** `on_snapshot` overwrote `recon_mismatch`, silently clearing fail-closed halts. Added persisted `fault_halted` / `fault_reason`, `mark_fault`, `acknowledge_fault`, and audited `POST /acknowledge_fault`. A snapshot clears drift but never the fault halt; `reduce_only` remains always allowed.
- **Look-through double prefix.** `("root:ETH",)` became `root:root:ETH`; roots containing `:` are now used verbatim.
- **High-floor Canary trap.** The breach buffer could exceed the remaining cushion near `initial_floor_ratio = 0.98`; it is now capped at a quarter of that cushion.
- **Zero-division and stressed slippage brake.** `_available_price_notional` guards `alpha * sig > 0`; the Reality-Gap brake uses un-stressed volatility.
- **Pending config ordering.** A matured pending config is activated before deciding whether a new request loosens or tightens.
- **Forensics/X-Ray boundary.** `forensics.py` exits `1` on an invalid chain; X-Ray caps `safe_left_f` at `0.15` when no losing trades were observed.
- **Solidity blueprint.** `reduceOnly` now runs before venue approval and oracle freshness checks, requires a recorded position, and reduces only its own `(venue, asset, side)` registry entry. Dollar-vol and hedged residual round up. Vault sweeps are timelocked (`requestVaultSweep` / `executeVaultSweep`) and reject a zero floor. Foundry: 22/22 tests pass.
- **Path A OOS→OOS leakage.** Stage 4 derived the deployment plan from holdout returns and Stage 5 reused it on the same holdout. The plan is now derived strictly from IS returns; the holdout X-Ray is diagnostic only. A diagnostic cell that failed IS gates is never marked deployable.
- **Same-day exit+enter and trailing volatility.** The replay emits a fresh snapshot after an exit settles, skips entries on non-positive equity, and seeds the stress proxy with trailing IS history.
- **Reference bot carry accounting.** Carry entry/exit pay taker fees, the closing fill reports cumulative net return, and `BTC_CARRY` carries `risk_roots=("BTC",)`.
- **Paper runner.** Shared monotonic clock with the sidecar; stale context blocks new entries while reduce-only exits proceed; non-positive equity skips entry evaluation; end-of-run close retries transient book failures, books crossed funding first, records frozen-book age, and preserves a pending exit reference.
- **CLI and adapter.** `cli.py forensics` exits non-zero on tamper; `cmd_eval` persists fail-closed state before exiting; `cmd_init` sets `clock_high_water`; snapshot timestamps are validated. The adapter keeps the reservation and sets a sticky fault on ambiguous transport errors, marks a fault on post-fill reconciliation failure, and forwards `horizon_days` / `risk_roots`.

### 12.2 Fresh Path A real-data study (`v0.2.4`)

Fresh public snapshot: 2,001 daily candles per coin (2021-06-06 → 2026-11-27) and 30,548 hourly funding records per coin (common window 2023-05-12 → 2026-11-28); 630/630/636 zero-volume backfill candles disclosed; 1,266 complete funding days per coin. `python3 research/strategy_research.py --clean` ran twice with identical `metrics_sha256 = 58cec047a96cb5daca321808311b0977cb48ba9d6c5d8424c0a8dc6ca51dfa70`.

Trend: 0 of 9 IS cells eligible; the best diagnostic cell's holdout is 9 trades at -13.88%, `DANGEROUS`. Its IS plan is `CAUTION`, but `deploy=false` because the cell failed the pre-registered IS gates. Carry: 6 of 9 IS cells eligible; 19.5%/5.0% selected; IS plan `DEPLOY_COLD_START_CANARY`; 0 holdout trades, so Stage 5 reports `NO_OOS_TRADES`.

Stage 5 through frozen `v0.2.4`: `trend_diagnostic_protected` raw -13.88% vs protected -3.41% (max DD 31.3% → 12.8%, 9 trades, 18 evals); `dual_sleeve` trend +0.59% (5 trades, max DD 2.4%), carry 0.00%. The dual-sleeve trend result is lower than the `v0.2.3` +2.45% because trailing IS history raises the stress multiplier on early OOS days and the same structural cap binds at smaller size; this is a sizing change, not a new edge. All chains valid (`62306f1b…`, `9c397646…`), `clock_skew_rejects=0`, `recon_halts=0`; tampered copies were detected with exit code 1. Compact summary: `reports/path_a_summary.json` (25,275 bytes, no absolute paths).

### 12.3 Fresh live public-data paper session (v8, frozen `v0.2.4`)

Command: `python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean`. Public read-only `POST https://api.hyperliquid.xyz/info` only; no keys, no authenticated endpoints, no real orders. Raw files were verified and purged after summarising.

| Metric | Value |
| :--- | :--- |
| Duration | 900.611 s (16:52:49 → 17:07:50 local, 2026-11-28), 451 ticks / 451 valid books |
| Audit events / evaluations | 474 / 10 (`s_struct_on_decisions.n = 10`, match) |
| Actions | 5 `RESIZE` (`CAPPED_BY_S_STRUCT`), 5 `ALLOW` (`REDUCE_ONLY_ALWAYS_ALLOWED`) |
| Entry `S_price` | n=5, median 22.20, min 22.13, max 22.22 |
| `S_struct` on decisions | n=10, median 0.15, max 0.30 |
| `sigma_eff` | 0.0300 at all 450 observations; `latest_daily_return = null` |
| Spread | median 0.168955 bps, p95 0.16918 bps, max 2.533591 bps |
| Book latency | median 399 ms, p95 547 ms, max 1,105 ms |
| Context latency | median 909 ms, p95 1,011 ms, max 1,084 ms |
| Context age | median 4.69 s, p95 9.58 s, max 10.05 s |
| Max inter-tick gap | 3.357 s |
| Trades | 5 round trips (4 `MAX_HOLD`, 1 `MOMENTUM_FLIP`, 1 `END_OF_RUN` close); 1 win; gross +$4.92, fees $14.99, net -$10.08 |
| Exit `exit_slippage_bps` | 0.084470, 0.084395, 0.084352, 0.084454, 0.084537; each recomputed independently from `decision_mid` and `fill_price` in both ticks and audit |
| Funding | 0 cashflows (no UTC hour boundary crossed while a position was open) |
| Broker cash / core sleeve / gap | $9,989.9230229 / $9,989.9230229 / $0.00 |
| HTTP | 528 requests, 0 retries, 0 reconnects, connection reuse on |
| Forensics | chain verified, head `df7a94863af4…`; tampered copy detected at line 159 with exit code 1; `clock_skew_rejects=0`, `recon_halts=0`, `canary_fill_entries=0`, `blank_lines=0` |
| `sha256sum` | audit `4f2d707198adc77d…`; ticks `01b7f6fa9f1fe36a…`; summary `b3f747ed63d39d45…`; state `097ac26f093a6b83…` |

The final short position was closed by `END_OF_RUN` with `exit_slippage_bps = 0.084537`, so the hardened end-of-run close path executed in a live session. The single winning trade does not establish an edge: fees dominated gross PnL, and the calm window produced no funding boundary, no Canary event, no stale context, and no outage. Those paths rest on the deterministic drills.

### 12.4 Retention and freeze integrity

Raw `research/data/*.json`, `research/results/*.jsonl`, `research/results/*_state.json`, `artifacts/live_latest/`, and `__pycache__` were purged after verification. `git diff v0.2.4..HEAD -- risk_core.py sidecar.py forensics.py xray.py` is empty. `python3 run_all.py` passed all 11 suites; `python3 test_hygiene.py` passed with the tracked tree below 1 MB; `~/.foundry/bin/forge test` passed 22/22.
