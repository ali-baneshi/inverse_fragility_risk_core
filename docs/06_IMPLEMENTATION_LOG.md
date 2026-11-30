# 06 — Dated Implementation and Audit Log

This log records historical work in chronological order, not the current operational specification or a claim that earlier findings and readiness assessments remain valid. Consult `docs/PRODUCTION_READINESS_PLAN.md`, the current operations guide, and later audit reports for the present boundaries. Times are recorded in the environment timezone (`Asia/Tehran`, UTC+03:30) and UTC. Earlier entries are not rewritten to make later results look better.

## 1. Baseline and Phase 1/2 Verification

| Field | Value |
| :--- | :--- |
| Sequence | 1 |
| Local time | 2026-11-27T11:38:03+03:30 |
| UTC time | 2026-11-27T08:08:03Z |
| Git baseline | `master` at `75b941c` (`docs: add manifesto, documentation suite, and README`), clean working tree |
| Python | `/usr/bin/python3.12` = 3.12.13; `python3` = 3.14.7 |

Actions:

- Read the repository source and documentation, including `README.md`, `MANIFESTO.md`, all five `docs/*.md` files, every Python module, `ExAnteRiskGuard.sol`, and `sample_trades.csv`.
- Confirmed the architecture layers: Pre-Flight X-Ray, In-Flight `RiskCore`/`SidecarEngine`, optional market-stress and adapter edges, CLI, and Post-Flight Forensics.
- Ran the existing verification suites and demos.

Observed results:

- `/usr/bin/python3.12 run_all.py` passed all seven suites:
  - 12 hardened production scenarios
  - GuardedExchange adapter checks
  - 5,000-step adversarial invariant fuzzer
  - Pre-Flight X-Ray diagnostics
  - CLI X-Ray on `sample_trades.csv`
  - 1-year dual-sleeve reference bot
  - Sidecar, vault sweep, and SHA-256 tamper check
- `/usr/bin/python3.12 pipeline_demo.py` reproduced the documented headline results:
  - Honest Trend: `CAUTION`, `SafeLeft=0.56x`, protected median `$27,872`, p10 `$13,164`, max drawdown `26.7%`.
  - Smooth Tail-Bomb: `DANGEROUS`, blocked, protected `$10,000`, `0.0%` drawdown.
  - Overfit Scalper: `CAUTION`, `SafeLeft=0.15x`, cold-start Canary, protected median `$9,744`, max drawdown `2.9%`.
- `python3 run_all.py` under Python 3.14.7 failed before the CLI X-Ray suite:
  - `ValueError: unsupported format character ')' (0x29) at index 44`
  - Root cause: the literal `%` in `cli.py`'s `--column` help string is interpreted by `argparse` as a format character.

## 2. Phase 3 Adversarial Audit

| Field | Value |
| :--- | :--- |
| Sequence | 2 |
| Local time | 2026-11-27T11:38:03+03:30 |
| UTC time | 2026-11-27T08:08:03Z |
| Method | Direct read-only probes against `RiskCore`, `SidecarEngine`, and `Forensics` |

Confirmed defects and mismatches:

1. Malformed snapshot positions are trusted. A negative notional position produced an `ALLOW` decision with negative `S_struct`; non-finite values can poison the structural and price calculations.
2. Non-finite fill PnL can wipe a sleeve to zero because `max(0.0, NaN)` does not preserve the prior equity.
3. A duplicate fill with an already-settled `order_id` applies realized PnL twice.
4. Favorable slippage triggers the Reality-Gap Canary because slippage is measured as an absolute difference rather than adverse direction.
5. The Ulysses timelock does not cover all loosening fields. For example, increasing `max_recon_drift` applied immediately.
6. Re-registering an existing sleeve resets its floor, Canary state, and vault high-water mark.
7. `forensics.py` accepts records with no `hash`; an appended unhashed fill was included in PnL while the chain still reported valid.
8. The sidecar `/snapshot` route does not pass `market_stress_mult` to `RiskCore`.
9. The sidecar `/fill` audit record omits execution fields needed to reconstruct slippage and fees.
10. X-Ray accepts non-finite returns and can produce a misleading `CAUTION` result instead of rejecting the input.
11. Clock skew can permit new risk when `now` is earlier than the last snapshot.
12. The README's CLI quickstart implies `cli.py eval` produces an audit log, but the CLI only writes state JSON.
13. The Solidity blueprint covers venue and asset exposure only; it does not implement collateral or look-through `risk_roots`, and its equity and volatility inputs are operator-supplied.

Structural boundaries identified and retained:

- `reduce_only` remains unconditionally allowed after intent validation; the exchange or adapter must enforce the actual position reduction.
- State persistence intentionally omits positions, in-flight orders, the last snapshot timestamp, reconciliation state, and market stress. Restart is fail-closed until a fresh snapshot.
- The core does not model partial fills, order-book depth, queue position, funding timing, cross-margin liquidation, exchange insolvency, or emergency flattening.
- X-Ray bootstrap resampling is a diagnostic, not proof of future tail behavior.
- The reference bot and pipeline demo use synthetic data and idealized fills; they are not live-execution evidence.

## 3. Live Public-Data Venue Check

| Field | Value |
| :--- | :--- |
| Sequence | 3 |
| Local time | 2026-11-27T11:38:03+03:30 |
| UTC time | 2026-11-27T08:08:03Z |
| Endpoint | `POST https://api.hyperliquid.xyz/info` |

- Confirmed the public, unauthenticated Hyperliquid `info` endpoint is reachable.
- Confirmed useful payloads: `l2Book`, `metaAndAssetCtxs`, `candleSnapshot`, `fundingHistory`, and `exchangeStatus`.
- Observed BTC book latency of roughly 0.8 seconds in the current environment.
- Observed a BTC book with a bid/ask spread of about 0.16 bps and a current funding rate of `0.0000125` per hour.
- Confirmed 130 closed daily candles were available for volatility initialization.
- No private keys or order endpoints were used.

## 4. Implementation Checkpoints

The following checkpoints are planned and will be recorded here as they complete:

1. `docs(audit): start dated implementation log`
2. `fix(core): fail closed on malformed snapshots and fills`
3. `fix(audit): enforce chain integrity and sidecar telemetry`
4. `fix(xray): validate inputs and support Python 3.14 CLI`
5. `feat(live): add Hyperliquid public-data paper runner`
6. `docs(audit): add live paper report and evidence`

Each checkpoint will include the related code, tests, documentation, and the log update in the same unsigned commit. If a later check finds a defect, a new corrective commit will be added rather than rewriting history.

## 5. Core Boundary Hardening

| Field | Value |
| :--- | :--- |
| Sequence | 5 |
| Local time | 2026-11-27T11:46:29+03:30 |
| UTC time | 2026-11-27T08:16:29Z |
| Checkpoint | `fix(core): fail closed on malformed snapshots and fills` |

Actions:

- Added finite and range validation to `RiskConfig`, including rejection of NaN values, invalid ratios, negative unlock parameters, and a non-positive timelock.
- Added intent validation for identifiers, sides, notional, horizon, `reduce_only` type, and `risk_roots`.
- Added snapshot validation for timestamps, confirmed equity, positions, unknown sleeves, returns, sleeve unrealized PnL, and market stress. Invalid snapshots set `recon_mismatch` without replacing the last confirmed state.
- Added fill validation for finite PnL and raw return, known sleeves, order identity, matching strategy and asset, positive prices, and side consistency.
- Made fills idempotent: an unknown or already-settled `order_id` fails closed instead of applying PnL twice.
- Made slippage side-aware: favorable moves no longer trigger the Reality-Gap Canary; adverse long and short fills are measured in the correct direction.
- Added `INVALID_CLOCK` and `CLOCK_SKEW_DETECTED` rejection reasons while preserving unconditional reduce-only exits after intent validation.
- Completed the Ulysses loosening predicate for all safety fields.
- Rejected duplicate sleeve registration so existing floor, Canary, and vault state cannot be reset.
- Added strict JSON serialization for state and validation of restored sleeve and volatility state.
- Updated `adapter_example.py` and `demo_scenarios.py` to pass the fill side.
- Added `test_hardening.py` and wired it into `run_all.py` as an eighth suite.
- Updated `README.md`, `docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md`, and `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md` for the new boundary behavior.

Checks:

- `/usr/bin/python3.12 test_hardening.py` -> `CORE HARDENING REGRESSIONS PASSED.`
- `python3 test_hardening.py` (Python 3.14.7) -> `CORE HARDENING REGRESSIONS PASSED.`
- `/usr/bin/python3.12 run_all.py` -> all eight suites passed.
- Direct probes confirmed malformed snapshots are rejected, duplicate fills do not double-apply PnL, favorable long slippage does not enter Canary, `max_recon_drift` loosening is timelocked, and clock skew blocks new risk.

Next step: harden the sidecar and audit chain, then commit that checkpoint.

## 6. Sidecar and Audit Chain Hardening

| Field | Value |
| :--- | :--- |
| Sequence | 6 |
| Local time | 2026-11-27T11:51:48+03:30 |
| UTC time | 2026-11-27T08:21:48Z |
| Checkpoint | `fix(audit): enforce chain integrity and sidecar telemetry` |

Actions:

- Made `SidecarEngine` verify the existing audit chain with `analyze_audit_log` before appending; a tampered log now raises at startup.
- Required valid `hash` and `prev_hash` values on every non-empty forensic record. Missing hashes, malformed JSON, invalid digests, and broken links now mark the chain tampered.
- Added strict JSON serialization for audit records and HTTP responses.
- Added an explicit `_json_safe` conversion for non-finite decision values. Reduce-only decisions intentionally carry `S_price = Infinity`; the audit now represents it as `"Infinity"` so the log remains valid JSON.
- Passed `market_stress_mult` through `/snapshot` and recorded it in the snapshot audit event.
- Enriched `/fill` audit records with `order_id`, `raw_return`, `timestamp`, `expected_price`, `actual_price`, `asset`, and `side`.
- Added audit events for rejected sleeve registration, snapshots, and fills.
- Added `/health` exposure of the current market-stress multiplier.
- Extended `test_hardening.py` with unhashed/malformed audit tests, stress passthrough, fill-audit field checks, duplicate-sleeve rejection, rejected-fill audit checks, and tampered-log startup refusal.
- Updated `docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md` and `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

Checks:

- `/usr/bin/python3.12 test_hardening.py` -> passed.
- `python3 test_hardening.py` (Python 3.14.7) -> passed.
- `/usr/bin/python3.12 run_all.py` -> all eight suites passed.
- The strict-JSON change initially exposed an `Infinity` serialization failure in the reference bot's reduce-only decision audit. The failure was diagnosed, non-finite values were converted to explicit strings, and the full suite was rerun successfully.

Next step: validate X-Ray inputs and fix the Python 3.14 CLI help failure, then commit that checkpoint.

## 7. X-Ray and CLI Compatibility

| Field | Value |
| :--- | :--- |
| Sequence | 7 |
| Local time | 2026-11-27T11:55:13+03:30 |
| UTC time | 2026-11-27T08:25:13Z |
| Checkpoint | `fix(xray): validate inputs and support Python 3.14 CLI` |

Actions:

- Added validation to `run_xray` for non-empty names, numeric return sequences, finite returns, `ruin_dd` in `(0, 1)`, and a positive integer `num_trials`.
- Replaced the literal `%` in the CLI `--column` help string so Python 3.14 `argparse` no longer treats it as a format directive.
- Passed `market_stress_mult` from the CLI snapshot JSON into `RiskCore.on_snapshot`.
- Added X-Ray invalid-input regressions to `test_hardening.py`.
- Corrected the README CLI quickstart: `cli.py eval` updates state only and does not create an audit log; audited runs use the sidecar.
- Documented the demo-specific `max_s_struct=0.90`, the adapter example's complete-fill assumption, and the Solidity blueprint's actual scope.

Checks:

- `/usr/bin/python3.12 run_all.py` -> all eight suites passed.
- `python3 run_all.py` (Python 3.14.7) -> all eight suites passed.
- `/usr/bin/python3.12 pipeline_demo.py` -> reproduced the documented headline results.

Next step: add the Hyperliquid public-data paper runner and its synthetic-book tests.

## 8. Corrective Slippage Direction Fix

| Field | Value |
| :--- | :--- |
| Sequence | 8 |
| Local time | 2026-11-27T12:12:29+03:30 |
| UTC time | 2026-11-27T08:42:30Z |
| Checkpoint | `fix(core): distinguish opening and closing slippage` |

Discovery:

While constructing synthetic paper-fill tests, a long exit was found to be treated as favorable when the fill price was below the reference. The earlier side-aware fix used only the order side. An exit order is opposite to the position being closed, so the order side alone cannot identify adverse slippage.

Actions:

- Added `position_side` to `on_fill` alongside the existing order `side`.
- Required both sides for priced fills without an in-flight order.
- Changed the adverse-slippage test to distinguish opening from closing exposure:
  - Long entry: adverse when actual price is above expected.
  - Long exit: adverse when actual price is below expected.
  - Short entry: adverse when actual price is below expected.
  - Short exit: adverse when actual price is above expected.
- Passed `position_side` from `adapter_example.py`, the sidecar `/fill` route, and the live paper adapter.
- Extended tests to cover all four entry/exit and long/short combinations.
- Updated `docs/02` and `docs/05` for the two-sided fill contract.

Checks:

- `/usr/bin/python3.12 run_all.py` -> all eight suites passed.
- `python3 test_hardening.py` (Python 3.14.7) -> passed.

Next step: complete the Hyperliquid paper runner and synthetic-book tests.

## 9. Hyperliquid Public-Data Paper Runner

| Field | Value |
| :--- | :--- |
| Sequence | 9 |
| Local time | 2026-11-27T12:24:42+03:30 |
| UTC time | 2026-11-27T08:54:42Z |
| Checkpoint | `feat(live): add Hyperliquid public-data paper runner` |
| Endpoint | `POST https://api.hyperliquid.xyz/info` (public, unauthenticated) |

Actions:

- Added `hyperliquid_paper.py`, a standard-library-only adapter edge around the public Hyperliquid `info` endpoint.
- Implemented public payloads: `exchangeStatus`, `l2Book`, `metaAndAssetCtxs`, and `candleSnapshot`.
- Seeded `RiskCore` volatility from 130 recent closed daily candles before sleeve registration.
- Built each snapshot from the paper position marked at mid, using local receive time for the lease and recording exchange book time, clock skew, and request latency separately.
- Computed `market_stress_mult` from `openInterest * markPx / dayNtlVlm` and annualized absolute funding, with neutral `spread_vs_normal` and `liq_wall_dist_pct` inputs.
- Implemented displayed-L2 VWAP paper fills with partial fills, 5 bps taker fee per side, and next-tick execution. Long entry and short exit pay asks; short entry and long exit receive bids.
- Added a 30-second momentum probe that triggers a `TradeIntent`; exits on momentum flip, 120-second maximum hold, or end of run, always with `reduce_only`.
- Allocated the entry fee pro rata when reporting the exit `raw_return`, so the Canary ledger sees the full round-trip cost.
- Wrote `state.json`, `audit.jsonl`, `ticks.jsonl`, and `live_run_summary.json`; the summary includes a tamper-copy check.
- Added synthetic tests for book VWAP and partial fills, momentum lookback, and paper entry/exit accounting through the real sidecar.
- Documented the runner in `README.md`, `docs/02`, and `docs/05`.

Checks:

- `/usr/bin/python3.12 test_hardening.py` -> `CORE HARDENING REGRESSIONS PASSED.`
- `python3 test_hardening.py` (Python 3.14.7) -> `CORE HARDENING REGRESSIONS PASSED.`
- `/usr/bin/python3.12 run_all.py` -> all eight suites passed.
- `python3 run_all.py` (Python 3.14.7) -> all eight suites passed.
- A 45-second live smoke run (`--duration 45 --poll-sec 2 --out-dir live_run_smoke`) completed with exit code 0:
  - 23 book ticks, spread `0.162 bps`, stress multiplier `1.132`, `sigma_eff` `0.03396`.
  - No momentum signal exceeded the `10.16 bps` entry threshold in the short window, so there were no decisions.
  - Forensics verified the SHA-256 chain (`head=381b42fc1fb7...`), with zero stale rejects, reconciliation halts, or Canary events.
- The first synthetic fill assertion expected a 250-notional request to consume `150/101` of the second level. Displayed depth was only `201` notional, so the correct result is a full-depth partial fill of `2.0` units. The test expectation was corrected; the adapter behavior was already right.

Limitations recorded at this checkpoint:

- Funding payments, queue position, hidden liquidity, maker rebates, exchange cross-margin, liquidation, and real order management are not simulated.
- Displayed depth is treated as executable depth.
- The momentum probe is a plumbing exercise, not a claimed edge.
- A short paper session cannot observe a tail crash and cannot validate profitability.

Next step: run the full 15-minute live session, inspect forensics and the summary, and write the candid audit report.

## 10. Probe Horizon Correction Before the Full Run

| Field | Value |
| :--- | :--- |
| Sequence | 10 |
| Local time | 2026-11-27T12:31:28+03:30 |
| UTC time | 2026-11-27T09:01:28Z |
| Checkpoint | `fix(live): align momentum probe horizon with friction hurdle` |

Discovery:

The first full-session attempt started at `12:28:06` local time with a 30-second lookback. After roughly two minutes of live ticks, the largest absolute 30-second momentum was `1.62 bps` while the entry threshold was `10.16 bps` (`2 * 5 bps` fees plus the live spread). A 30-second move large enough to clear round-trip friction is rare, so the probe would have produced almost no decisions and would not have exercised the gate.

Actions:

- Stopped the attempt and moved its artifacts to `/tmp/live_run_aborted_20261127_1230` for inspection. They are not part of the committed evidence.
- Changed the default momentum lookback from `30` to `300` seconds. The threshold remains the honest round-trip friction hurdle, so the probe now asks whether a 5-minute move exceeds the cost of taking it.
- Updated the runner description in `docs/05`.
- Did not change `RiskCore`, fill accounting, fees, or the stress calculation.

Checks:

- `/usr/bin/python3.12 test_hardening.py` -> passed after the change.
- The aborted attempt itself showed a healthy live feed: spread `0.162 bps`, stress multiplier `1.138`, `sigma_eff` `0.0341`, no fetch errors, and a valid audit chain.

Tradeoff:

The 5-minute probe is still an arbitrary signal with no claimed edge. It is calibrated to produce decisions in a short session so the risk loop is exercised; its PnL is a plumbing diagnostic, not evidence of profitability.

Next step: restart the full 15-minute session with the corrected probe.

## 11. Full 15-Minute Live Paper Session

| Field | Value |
| :--- | :--- |
| Sequence | 11 |
| Local time | 2026-11-27T12:47:05+03:30 |
| UTC time | 2026-11-27T09:17:05Z |
| Run window | 2026-11-27T12:32:03.716+03:30 to 12:47:05.650+03:30 (901.934 s) |
| Command | `/usr/bin/python3.12 hyperliquid_paper.py --duration 900 --poll-sec 2 --out-dir live_run` |

Observed results:

- 448 live book ticks and 461 audit events; no fetch errors.
- 130 closed daily candles seeded 129 returns. Seeded `sigma_fast=0.009807`, `sigma_slow=0.017131`.
- `sigma_eff` stayed in `0.03402–0.03420` daily, dominated by the 3% `vol_floor` after the stress multiplier.
- Spread: median `0.1620 bps`, p95 `0.1621 bps`, max `4.0484 bps`, mean `0.1808 bps`.
- Book latency: median `688.2 ms`, p95 `938.9 ms`, max `1175.0 ms`.
- Stress multiplier: `1.134–1.140`, median `1.138`. Last context: funding `0.0000125/hour` (`10.95%` annualized), OI `34,553.3 BTC`, daily volume `$2.066B`, OI/volume `1.032`.
- Six evaluations: three entries (`RESIZE`, `CAPPED_BY_S_STRUCT`) and three exits (`ALLOW`, `REDUCE_ONLY_ALWAYS_ALLOWED`).
- Entry `S_price`: `19.51`, `19.48`, `19.47`; entry `S_struct`: `0.30` each. Requested notional `$29,987.22` was reduced to `$8,996.16` (70.0% shaved).
- Three round trips, all net losses: gross `-$2.67`, fees `$8.99`, net `-$11.67`. Win rate `0/3`; max drawdown `0.117%`; final equity `$9,988.33`; floor `$8,000.00`.
- Exit reasons: two `MAX_HOLD`, one `MOMENTUM_FLIP`. The position was flat at the end, so the end-of-run close path was not triggered.
- No stale rejects, reconciliation halts, or Canary events.
- Forensics verified the chain with head `a419a72e08b1cc21d55d4960e7b2a97f016857d736d9111a9319e3135215ece2`.
- The summary's tamper test modified one fill and detected it at line 200. A separate manual tamper copy reproduced the detection.
- Artifact SHA-256: audit `2e29750f3c4df630267025b0edf2056abda2aa96d9afe64119a93f2d5aa2961d`, ticks `894336d210b2a2c6a49af12dd8d38f448cb9b2be14206293ea46d9602ca24a89`, summary `6f27c0335ad2c8ab45769080a52f2bbf00e5ff767b78b13a2cd9c426f6c85ab9`.

Interpretation:

- The live adapter drove the real sidecar, core, and forensics loop with public data only.
- The structural cap bound before the price cap: at the approved $3,000 size, `S_price` was about 19.5; at the requested $10,000 size it would have been about 5.9 and `S_price` would have bound instead.
- The three losses are a friction observation, not an edge result. The sample is three trades in one regime.
- The summary's `s_price_on_decisions` aggregate includes three reduce-only `Infinity` values, so its median prints as `Infinity`. Entry-only values are reported above and in the audit report.

Next step: write the candid audit report and update the empirical findings document.

## 12. Final Audit Report and Evidence Commit

| Field | Value |
| :--- | :--- |
| Sequence | 12 |
| Local time | 2026-11-27T12:53:49+03:30 |
| UTC time | 2026-11-27T09:23:49Z |
| Checkpoint | `docs(audit): add live paper report and evidence` |

Actions:

- Added `LIVE_AUDIT_REPORT.md` with the verified invariants, ranked findings and tradeoffs, adapter design, live metrics, forensics result, and explicit non-claims.
- Added Experiment 11 to `docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`.
- Committed the full-run artifacts under `live_run/` and linked the report from the README.
- Kept the aborted 30-second attempt out of the repository; it remains in `/tmp/live_run_aborted_20261127_1230` for inspection.

Checks:

- `/usr/bin/python3.12 run_all.py` -> all eight suites passed.
- `/usr/bin/python3.12 forensics.py live_run/audit.jsonl` -> chain verified, 461 events, 6 evaluations, net realized PnL `-$11.67`.
- Manual tamper copy -> `TAMPERED at line #200`.
- `git status --short` -> clean after the evidence commit.

## 13. Report Wording Correction

| Field | Value |
| :--- | :--- |
| Sequence | 13 |
| Local time | 2026-11-27T12:56:30+03:30 |
| UTC time | 2026-11-27T09:26:30Z |
| Checkpoint | `docs(audit): correct fill-depth claim in live report` |

Discovery:

The first version of `LIVE_AUDIT_REPORT.md` said all three live fills consumed one book level. The adapter's trade records store `partial_exit_fills`, not `levels_consumed`; the tick schema does not persist the level count either. The claim was not supported by the committed evidence.

Actions:

- Replaced the claim with the verified statement: the fills used displayed depth, and the adapter does not persist how many levels were consumed.
- Left the fill model, metrics, and conclusions unchanged.

Checks:

- The tick file contains zero error records and no `levels_consumed` field.
- The trade records show one exit fill per trade, which is a fill count, not a level count.

## 14. Post-Audit Remediation Phase 1 — Core Invariants and Fill Accounting

| Field | Value |
| :--- | :--- |
| Sequence | 14 |
| Local time | 2026-11-27T14:00:46+03:30 |
| UTC time | 2026-11-27T10:30:46Z |
| Checkpoint | `fix(core): restore timelock, clock, and fill-accounting invariants` |

Discovery:

An independent adversarial review of the hardening commits found six core defects that the earlier tests missed:

- The Ulysses Timelock predicate for `hedge_alpha` was inverted. Lowering `hedge_alpha` grants more hedge credit and loosens `S_price`, so it must be timelocked; raising it tightens and should apply immediately.
- `request_config_update(now=0)` could backdate the 24-hour lock, and fill timestamps could fast-forward the Canary time gate.
- Closing a position at its marked unrealized loss reduced realized equity and then counted the same stale unrealized loss again, pushing a healthy sleeve into Canary.
- A Canary `REJECT` at zero effective equity still inserted a zero-notional in-flight reservation.
- `position_side` was mathematically redundant: execution `side` alone determines adverse slippage in all four entry/exit and long/short cases.
- Entry fills incremented `canary_trades` and stepped `ema_equity` as if they were completed trades.
- `record_capital_flow` silently ignored unknown sleeves and non-finite amounts and clamped overdrafts.

Actions:

- Flipped the `hedge_alpha` loosening predicate and corrected the regression test to cover both directions.
- Added `clock_high_water` as a monotonic ordering clock and rejected backdated snapshots, fills, and config requests. `request_config_update` now requires an accepted snapshot clock. Canary elapsed time and pending-config activation use `last_snapshot_ts`, the confirmed heartbeat, so a far-future fill cannot unlock a time gate.
- Replaced `position_side` with execution-side-only slippage logic.
- Added `is_close`, `counts_for_canary`, and `released_unrealized_pnl` to `on_fill`. A closing fill releases the marked unrealized portion before effective equity and total equity are recomputed. Entries and partial exits can release in-flight reservations and pay fees without consuming Canary trade credits or stepping the EMA.
- Returned early from the Canary branch when approved notional is zero, leaving `in_flight` untouched and returning `order_id=None`.
- Made `record_capital_flow` fail closed on unknown sleeves, non-finite amounts, non-boolean sweep flags, and overdrafts.
- Added `RiskCore.observe_returns(asset, returns)` so adapters can seed volatility without fabricating snapshots or renewing the Dead-Man's Lease. The paper runner now uses it.

Checks:

- `/usr/bin/python3.12 test_hardening.py` -> `CORE HARDENING REGRESSIONS PASSED`, including new regressions for hedge-alpha direction, clock spoofing, close-fill release, Canary zero-size rejection, opening-fill Canary accounting, capital-flow fail-closed behavior, and lease-free volatility seeding.
- `/usr/bin/python3.12 demo_scenarios.py` -> all 12 scenarios passed.
- `/usr/bin/python3.12 adapter_example.py` -> all adapter checks passed.
- `/usr/bin/python3.12 test_invariants.py` -> 5,000 steps, zero invariant violations.
- `/usr/bin/python3.12 reference_bot.py` -> completed; audit chain verified.
- `/usr/bin/python3.12 run_all.py` -> all eight suites passed.

Next step: harden the HTTP sidecar clock authority and fail-closed route validation.

## 15. Post-Audit Remediation Phase 2 — Sidecar Clock Authority, CLI Atomicity, Reference Bot, Contract Note

| Field | Value |
| :--- | :--- |
| Sequence | 15 |
| Local time | 2026-11-27T14:12:16+03:30 |
| UTC time | 2026-11-27T10:42:16Z |
| Checkpoint | `fix(sidecar): enforce server clock and audited fail-closed routes` |

Discovery:

- The HTTP sidecar read `now` from the request body, so a remote caller could backdate the Ulysses Timelock or fast-forward the Canary time gate.
- `/snapshot`, `/fill`, `/register_sleeve`, `/capital_flow`, and `/config` parsed payloads before their `try/except` blocks. A malformed `float(...)` or `Position(**p)` could raise past the rejection audit and return an unstructured error.
- `/capital_flow` rejections were not audited.
- `cli.py` wrote state directly, so a crash during a write could truncate the file.
- `reference_bot.py` mutated `engine.core.cfg` directly, called `core.on_snapshot` outside the audit trail, and used `/cancel` to clear filled entries.
- The Solidity `reduceOnly` branch subtracts dollar-vol at the current oracle sigma rather than the entry sigma, so volatility changes can drift aggregate exposure.

Actions:

- Added `SidecarEngine.handle(route, body, *, now=None)`. The HTTP handler always passes `time.time()`; body `now` and `timestamp` fields are ignored for clock purposes. Deterministic offline callers can pass an explicit `now`.
- Added one fail-closed boundary per state-mutating route. Malformed `/snapshot` and `/fill` requests set `recon_mismatch=True`, leave prior accounting untouched, write `snapshot_rejected` or `fill_rejected`, and return HTTP `400`. `/register_sleeve`, `/capital_flow`, `/config`, `/evaluate`, and `/cancel` write their own `*_rejected` records. Unparseable JSON is audited through `reject_malformed`.
- Added `/seed_returns` so adapters can seed volatility through the audited sidecar without fabricating snapshots.
- Added an optional `config` constructor argument to `SidecarEngine` for new state files.
- Made `cli.py` state writes atomic with a same-directory temp file, `fsync`, and `os.replace`. Documented that one-shot `eval` cannot hold cross-process in-flight reservations.
- Reworked `reference_bot.py` to construct the engine with its config, route snapshots through `/snapshot`, pass explicit `now` to every sidecar call, and release entry reservations through `/fill` with `is_close=False` / `counts_for_canary=False`. Trend exits now release the marked unrealized PnL and split the round-trip fee across entry and exit.
- Documented the Solidity `reduceOnly` dollar-vol drift in the contract NatSpec and `docs/02` as a blueprint limitation. Fixing it requires a position registry or signed exposure deltas, which the blueprint deliberately omits.

Checks:

- `/usr/bin/python3.12 test_hardening.py` -> `CORE HARDENING REGRESSIONS PASSED`, including sidecar clock-authority, malformed-route, capital-flow rejection, config-without-snapshot, and audited seed-returns regressions.
- `/usr/bin/python3.12 reference_bot.py` -> completed; 685 audit events, chain verified, net realized PnL `$+1,535.47`.
- `/usr/bin/python3.12 run_all.py` -> all eight suites passed.
- CLI `init` + `eval` smoke test in a fresh temp directory -> state written atomically, no `.tmp` residue.

Next step: fix the paper runner's exit sizing, independent ledger, stale-action handling, frozen-book detection, context telemetry, and HTTP hygiene.

## 16. Post-Audit Remediation Phase 3 — Paper Runner Execution, Independent Ledger, and Telemetry

| Field | Value |
| :--- | :--- |
| Sequence | 16 |
| Local time | 2026-11-27T14:46:31+03:30 |
| UTC time | 2026-11-27T11:16:31Z |
| Checkpoint | `fix(live): use target-quantity exits and an independent broker ledger` |

Discovery:

- `_apply_exit` sized exits by `position.qty * best_level_price`. Closing a short across higher asks bought fewer units than the position held even with abundant depth, and the runner then cleared `pending_action`, stranding residual dust.
- `_snapshot` fed `RiskCore.sleeves[strategy_id].equity + unrealized` back to `RiskCore` as exchange-confirmed equity. `recon_mismatch` could never fire, so `recon_halts=0` was circular evidence.
- A pending entry survived a network outage and executed on the first recovered tick with an expired decision reference. A frozen `exchange_time_ms` renewed the Dead-Man's Lease indefinitely. Context fetch failures after the first tick were swallowed.
- Entry fills incremented Canary trade credits and stepped the EMA. Exit fills did not release marked unrealized PnL explicitly.
- The runner used `urllib` without connection reuse or rate-limit handling, and `Infinity` S_price values from reduce-only exits poisoned summary statistics.

Actions:

- Added `simulate_market_fill_by_qty`; exits now walk displayed levels by target quantity. A genuine partial exit keeps the pending exit active and retries on the next tick.
- Added `PaperBroker`, an independent cash ledger changed only by paper fills, fees, and explicitly injected drift. `_snapshot` sends `broker.cash + unrealized` as confirmed equity, so reconciliation is a real cross-check against the core sleeve ledger.
- Extracted `PaperSession` with injectable clock and sleep. Pending entries older than `--stale-action-sec` expire with `STALE_PENDING_ACTION`; stale exits refresh their decision reference against the current book, record the delay, and still execute as `reduce_only`. A frozen `exchange_time_ms` beyond `--book-freshness-sec` stops lease renewal. Context failures are logged with age and staleness counters.
- Entry fills use `is_close=False` / `counts_for_canary=False`; final exits pass `released_unrealized_pnl` and count once for Canary.
- Replaced `urllib` with a reusable `http.client` connection, retry and exponential backoff for HTTP 429/5xx, malformed JSON, and transient network errors, with request/retry/reconnect counters. Volatility seeding now goes through `/seed_returns`. `entry_levels_consumed` and `exit_levels_consumed` are persisted on trades and tick actions. `--horizon-days` is explicit and recorded.
- Renamed the tick field `position_side` to `open_position_side` to avoid confusion with the removed fill parameter.

Checks:

- `/usr/bin/python3.12 test_hardening.py` -> `CORE HARDENING REGRESSIONS PASSED`, including multi-level short exit with zero dust, thin-book partial exit across ticks, independent-ledger reconciliation halt with a reduce-only exit still allowed, stale pending entry expiry, frozen-book lease expiry, and HTTP 429 retry with connection reuse.
- `/usr/bin/python3.12 run_all.py` -> all eight suites passed.
- Short live smoke runs (not committed) confirmed broker cash equals the core sleeve ledger, entry and exit `levels_consumed` persisted, and forensics chain verified.

Next step: close the fuzzer blind spot and add the deterministic fault-injection drill.

## 17. Post-Audit Remediation Phase 4 — Fuzzer Coverage and Fault-Injection Drill

| Field | Value |
| :--- | :--- |
| Sequence | 17 |
| Local time | 2026-11-27T15:11:55+0330 |
| UTC time | 2026-11-27T11:41:55Z |
| Checkpoint | `test: expand invariant fuzzer and add fault-injection drill` |

Discovery:

- `test_invariants.py` passed `confirmed_positions = []` on every step. It never exercised open positions, opposite-side hedges, look-through risk roots, `market_stress_mult > 1.0`, capital flows, or timelock fields other than `min_s_price`.
- No deterministic suite drove the paper broker and runner through a reconciliation gap, a slippage-induced Canary probation, a frozen book, or a stale pending action. Those paths were only reachable in live sessions that rarely hit them.

Actions:

- Rewrote the 5,000-step fuzzer around a hedged, look-through confirmed book. It now fills entries into confirmed positions, partially and fully closes them, varies `market_stress_mult` from 1.0 to 1.5, records deposits and vault sweeps, and randomly tightens or loosens every `RiskConfig` field. A deterministic pass checks both directions of every field, including activation at the timelock boundary, and attacks `evaluate`, `request_config_update`, `on_snapshot`, and `on_fill` with backward clocks. Coverage counters fail the run if any required path is never hit.
- Added `test_fault_injection.py` with six offline drills: `S_price` binding; independent-ledger drift that halts new risk while a reduce-only exit executes, followed by an explicit capital-flow reconciliation; slippage shock into Canary with micro-size probation and a time-plus-return gated unlock; stale pending entry expiry after a network outage; frozen-book lease expiry; and full SHA-256 chain verification with tamper detection.
- Wired the drill into `run_all.py` as the ninth suite.

Checks:

- `/usr/bin/python3.12 test_invariants.py` -> 5,000 steps, zero violations; 2,081 evaluations, 174 entry fills, 176 full closes, 70 partial closes, 360 config updates, 234 clock attacks, 129 hedged snapshots, 43 slippage shocks.
- `/usr/bin/python3.12 test_fault_injection.py` -> all six drills passed.
- `/usr/bin/python3.12 run_all.py` and `python3 run_all.py` -> all nine suites passed on both runtimes.

Next step: run the full verification matrix, a fresh 15-minute public-API paper session into `live_run_v2/`, and update the audit report.

## 18. Post-Audit Remediation Phase 5 — Full Re-Verification, Fresh Live Run, and Documentation

| Field | Value |
| :--- | :--- |
| Sequence | 18 |
| Local time | 2026-11-27T15:38:27+0330 |
| UTC time | 2026-11-27T12:08:27Z |
| Checkpoint | `docs(audit): re-verify remediation and add live v2 evidence` |

Discovery:

- The sidecar still coerced JSON numbers with `float()` before calling the core. A boolean `true` became `1.0` and passed on `/register_sleeve`, `/capital_flow`, `/snapshot`, and `/fill`, bypassing the core's boolean rejection.
- The README and `pipeline_demo.py` still claimed "zero magic numbers"; several defaults are conservative heuristics, not derived invariants.
- `docs/03` presented all experiments as if their harnesses were in this repository, and the v1 live report's reconciliation evidence was circular.

Actions:

- Removed the redundant `float()` coercions from the sidecar so `RiskCore` owns numeric validation. Added a regression covering boolean payloads on all four routes and their `*_rejected` audit events.
- Replaced the "zero magic numbers" phrasing with an explicit sizing-formula description. Added an executable-versus-historical note to `docs/03`.
- Updated `README.md`, `docs/02`, `docs/03`, `docs/05`, and `LIVE_AUDIT_REPORT.md` for the simplified `on_fill` contract, stricter `/capital_flow`, server-clock sidecar policy, independent paper-broker ledger, `levels_consumed`, the upgraded fuzzer, and the new fault-injection suite.
- Ran a fresh 15-minute public-data Hyperliquid BTC paper session into `live_run_v2/`, leaving `live_run/` untouched as the v1 baseline.

Checks:

- `/usr/bin/python3.12 run_all.py` and `python3 run_all.py` -> all nine suites passed on both runtimes.
- `/usr/bin/python3.12 pipeline_demo.py` -> baseline retained: Honest Trend `$27,872` median / 26.7% max DD; Tail-Bomb blocked at `$10,000` / 0.0%; Overfit Scalper `$9,744` / 2.9%.
- `forensics.py live_run/audit.jsonl` -> 461 events, chain verified, head `a419a72e08b1...`; a modified copy was detected at line 200.
- `forensics.py live_run_v2/audit.jsonl` -> 457 events, chain verified, head `209034627b25...`; a modified copy was detected at line 147.
- `grep -rn position_side` -> only historical mentions in `docs/06` and `LIVE_AUDIT_REPORT.md`.
- v2 live run: 901.955 s, 429 ticks, 457 audit events, 12 evaluations, 6 trades. Entry `S_price` 18.99–19.14 (median 19.055), entry `S_struct` 0.30, `sigma_eff` 3.480%–3.495%, spread median 0.1625 bps, book latency median 456.2 ms, stress 1.160–1.165. Requested/approved `$59,944.95 -> $17,983.48` (70.0%). Gross `-$3.10`, fees `$17.98`, net `-$21.09`, max DD 0.211%, final equity `$9,978.91`, floor `$8,000.00`. Broker cash equals core sleeve equity (`ledger_gap=0.0`, `recon_mismatch=false`). HTTP 517 requests, 0 retries, 0 reconnects. Entry `levels_consumed` 1,1,1,1,1,2; exit `levels_consumed` 1,1,1,7,1,1.

Remaining limits: the paper broker is not exchange truth; displayed depth is not executable depth; funding, cross-margin, liquidation, queue position, and market impact are unmodeled; the 15-minute window contains no tail crash; `sigma_eff` is dominated by the 3% volatility floor; and the hash chain detects modification and insertion but not tail truncation. These are recorded in `LIVE_AUDIT_REPORT.md` §6.4.

## 19. Postscript — Boolean Snapshot Coverage and Grep Clarification

| Field | Value |
| :--- | :--- |
| Sequence | 19 |
| Local time | 2026-11-27T15:41:52+0330 |
| UTC time | 2026-11-27T12:11:52Z |
| Checkpoint | `test(sidecar): cover boolean snapshot payload` |

- Added the missing `/snapshot` case to the boolean-payload regression, so the test now covers `/register_sleeve`, `/snapshot`, `/capital_flow`, and `/fill`, each with its `*_rejected` audit event.
- Clarified the grep result from sequence 18: `rg -n position_side` also matches the renamed tick telemetry key `open_position_side` in `hyperliquid_paper.py`. That key is a tick field, not the removed `on_fill` parameter. The only other matches are historical entries in this log and `LIVE_AUDIT_REPORT.md`.

## 20. Second-Round Audit Phase 1 — Core Fill, Canary, Clock, and Capacity Invariants

| Field | Value |
| :--- | :--- |
| Sequence | 20 |
| Local time | 2026-11-27T16:17:28+0330 |
| UTC time | 2026-11-27T12:47:28Z |
| Checkpoint | `fix(core): repair multi-position fills and canary transitions` |

Discovery:

- `released_unrealized_pnl` was compared with the sleeve's net mark. A multi-position sleeve closing a losing leg while the net mark was positive, or closing against a zero net mark, was rejected and forced into reconciliation halt.
- Opening fills could supply `released_unrealized_pnl` and erase an unrelated marked loss.
- A slippage shock while already in Canary returned without resetting probation. Fills that did not count for Canary skipped the floor-breach check, and snapshots checked only sleeves explicitly present in `sleeve_unrealized_pnl`.
- Canary unlock used a hardcoded 85% floor, which could loosen a stricter configured initial floor.
- The 32-step price-cap bisection lost capacity for very large desired notionals. Cent rounding could also create a reservation whose approved notional was zero or whose rounded value exceeded the structural cap.
- Reconciliation silently cleared when the ledger total was non-positive. `clock_high_water` was not persisted, and capital-flow withdrawals left the vault high-water mark inflated.

Actions:

- Made explicit close releases authoritative and independent of the sleeve net mark. Opening releases and omitted releases on multi-position sleeves fail closed. The single-position completed-close convenience remains.
- Added separate Canary restart and ordinary floor-breach helpers. Slippage shocks always restart probation; ordinary floor breaches do not reset an active probation. Floor checks now run after every fill and across every sleeve after snapshots.
- Replaced the hardcoded unlock floor with `max(0.85, initial_floor_ratio) * equity`.
- Replaced bisection with the exact piecewise-linear capacity formula. Approved notional is floored to cents so display rounding cannot increase risk; a zero-cent result rejects with `BELOW_MINIMUM_NOTIONAL` and leaves `in_flight` empty.
- Reconciled non-positive ledger totals against zero. Persisted and restored `clock_high_water` while retaining the fail-closed restart behavior. Unified total equity as a non-negative sleeve sum, scaled vault HWM on withdrawals, rebased refunded zero-equity sleeves, rejected empty return seeds, and validated cancellation IDs.

Checks:

- `python3 test_hardening.py` -> `CORE HARDENING REGRESSIONS PASSED`, including multi-position releases at positive and zero net marks, opening-release rejection, Canary slippage reset, partial-exit floor breach, snapshot floor breach without explicit marks, stricter unlock floor, exact hedged capacity, huge desired notional, sub-cent rejection, non-positive ledger reconciliation, restart clock preservation, and capital-flow rebasing.
- `python3 test_invariants.py` -> 5,000 steps, zero invariant violations.
- `python3 run_all.py` -> all nine suites passed.

## 21. Second-Round Audit Phase 2 — HTTP Boundary, Forensics Resilience, and CLI Hygiene

| Field | Value |
| :--- | :--- |
| Sequence | 21 |
| Local time | 2026-11-27T16:23:27+0330 |
| UTC time | 2026-11-27T12:53:27Z |
| Checkpoint | `fix(sidecar): validate boundaries and harden forensics` |

Discovery:

- `/evaluate` converted `risk_roots` with `tuple(...)` without checking its shape, so `"ETH"` became `("E", "T", "H")` and bypassed the intended look-through domain. Invalid numeric intent fields could reach the audit log and later crash forensics.
- An empty `/seed_returns` reached `self.core.vols[asset]` and returned HTTP 500. Invalid `/cancel` IDs silently succeeded.
- GET requests could invoke state-mutating sidecar routes, including `/snapshot`, which could fail closed and halt trading. `Content-Length` was parsed outside error handling and had no size cap.
- Forensics indexed unvalidated evaluate and fill fields and recomputed hashes with non-strict JSON. A malformed but hash-valid record could crash analysis and prevent sidecar restart.
- CLI X-Ray output was not atomic, CLI JSON arrays were not converted to risk-root tuples, and reduce-only decisions printed non-standard `Infinity`.

Actions:

- Required intent objects, validated `risk_roots` before conversion, and invoked the core intent validator before evaluation or audit. Invalid evaluate payloads now return 400 with `evaluate_rejected`.
- Made empty return seeds and invalid cancellation IDs fail through audited 400 responses.
- Enforced GET only for `/health`, 405 for wrong methods, 404 for unknown routes, 400 for missing or malformed `Content-Length`, and 413 above the 1 MiB body cap. Wrong-method GET requests no longer touch accounting.
- Rejected boolean server clocks and upgraded sidecar state persistence to same-directory `mkstemp`, `flush`, `fsync`, and `os.replace`.
- Made forensics hash recomputation strict and defensive. Malformed numeric fields are skipped, rejected events are counted, and a hash-valid malformed record no longer crashes analysis or sidecar startup.
- Added `ForensicsReport.rejected_events`, atomic X-Ray writes, CLI risk-root shape conversion, and strict JSON decision output through a shared non-finite normalizer.

Checks:

- `python3 test_hardening.py` -> `CORE HARDENING REGRESSIONS PASSED`, including real HTTP-server tests for 405 method handling, malformed and oversized bodies, string `risk_roots`, invalid numbers, empty seeds, invalid cancels, hash-valid malformed forensics input, and clean restart.
- `python3 run_all.py` -> all nine suites passed.

## 22. Second-Round Audit Phase 3 — Exit Slippage and End-of-Run Telemetry

| Field | Value |
| :--- | :--- |
| Sequence | 22 |
| Local time | 2026-11-27T16:29:18+0330 |
| UTC time | 2026-11-27T12:59:18Z |
| Checkpoint | `fix(live): restore exit slippage and end-of-run telemetry` |

Discovery:

- The stale-exit repair set `decision_mid = book.mid` on every exit. Normal exits therefore lost all decision-tick-to-execution-tick price movement; five single-level exits in `live_run_v2/` collapsed to the half-spread value near `0.081 bps`.
- Summary generation indexed `session.ticks[-1]["mid"]`, which could raise when the final tick was a book-fetch or stale-book error.
- `_close_at_end` did not write a tick action, so its evaluation was absent from `s_struct_on_decisions` and could not match forensics. A partial end-of-run exit was abandoned immediately.
- Paper evaluation calls indexed the sidecar response without checking HTTP status, and `fetch_book` accepted any timestamp coercible by `int()`.

Actions:

- Normal exits now use `pending_action["decision_mid"]`; only exits delayed beyond `stale_action_sec` refresh to the current book and record `stale_delay_sec`.
- Added a last-valid-mid helper that ignores trailing error ticks.
- Reworked end-of-run closing to record every decision and fill in `ticks.jsonl`, retry partial thin-book exits up to three times with `poll_sec` spacing, and leave an unfillable remainder as an explicit open position.
- Added HTTP 200 checks for entry and exit evaluations and required a positive integer exchange timestamp.
- Reused the shared non-finite JSON normalizer in the paper runner.

Checks:

- `python3 test_hardening.py` -> `CORE HARDENING REGRESSIONS PASSED`, including a normal exit with a 10% adverse next-tick gap that triggers Reality-Gap Canary, a stale exit that refreshes its reference and records delay, end-of-run decision recording, evaluation-count equality, and last-mid recovery from a trailing error tick.
- `python3 run_all.py` -> all nine suites passed.

## 23. Second-Round Audit Phase 4 — Supporting Adapters and Solidity Blueprint

| Field | Value |
| :--- | :--- |
| Sequence | 23 |
| Local time | 2026-11-27T16:33:31+0330 |
| UTC time | 2026-11-27T13:03:31Z |
| Checkpoint | `fix(adapters): harden stress, exits, and contract config` |

Discovery:

- `compute_crypto_stress_mult` accepted `NaN` telemetry and invalid `max_mult` bounds, allowing a malformed stress input to fail open.
- `GuardedExchange.create_order` divided by `expected_price` after calling `RiskCore.evaluate`, so a zero or non-finite price could leak an in-flight reservation.
- The concave carry sleeve cleared its notional directly instead of using the same audited reduce-only exit path as the trend sleeve.
- The Solidity activation path emitted `ConfigTightened` for a loosening, had no constructor validation, and did not state the different `isLong` meaning in its reduce-only branch.

Actions:

- Added finite, non-boolean validation for all four telemetry fields and `max_mult`, with `max_mult >= 1.0`.
- Validated positive finite `expected_price` before evaluation in the guarded adapter.
- Routed carry exits through `/evaluate` with `reduce_only=True` and then `/fill`, failing visibly on unexpected rejection.
- Added `ConfigLoosened`, constructor guards for addresses and config ranges, and NatSpec clarifying that Solidity `isLong` identifies the position side on reduce-only calls while Python execution `side` identifies the order side.

Checks:

- `python3 test_hardening.py` -> `CORE HARDENING REGRESSIONS PASSED`, including invalid telemetry, invalid stress bounds, and invalid adapter prices with no reservation leak.
- `python3 reference_bot.py` -> completed with 687 audit events, verified chain, 32 evaluations, and no reconciliation or Canary alerts.
- `python3 run_all.py` -> all nine suites passed.
- Solidity compilation was not run because the available `forge` executable is not Foundry and no Solidity compiler project is present; the contract change was checked by static inspection.

## 24. Second-Round Audit Phase 5 — Regression Coverage, Fault Drill, and Live v3

| Field | Value |
| :--- | :--- |
| Sequence | 24 |
| Local time | 2026-11-27T16:55:00+0330 |
| UTC time | 2026-11-27T13:25:00Z |
| Checkpoint | `test(live): cover exit gaps, restarts, and live v3 evidence` |
| Live run window | 2026-11-27T16:38:31.047+03:30 to 16:53:31.593+03:30 (900.545 s) |

Discovery:

- While validating the new closed-form price capacity against a brute-force bisection, the hedged branch used `max_dollar_vol < opposite + alpha * own`. The correct regime boundary is `(1 + alpha) * opposite`. Between those thresholds the helper overestimated capacity by up to several multiples, which would have admitted positions that breach `S_price`.
- The 5,000-step fuzzer did not yet require a slippage shock while already in Canary, a multi-position mark release, or a post-restart backdated snapshot.
- The fault-injection suite did not yet prove that a normal (non-stale) next-tick exit gap uses the decision mid and trips the Reality-Gap Canary.
- End-of-run thin-book retry had no explicit two-attempt regression.

Actions:

- Replaced the hedged capacity condition with the exact piecewise boundary and added three assertions around the boundary (`M=95`, `M=100`, `M=110`) plus a 20,000-case randomized comparison against bisection (zero mismatches).
- Extended `test_invariants.py` to require nonzero counts for `canary_slippage_reset`, `multi_position_release`, and `restart_clock`, and to attempt a backdated snapshot after every restart.
- Added `drill_normal_exit_gap_triggers_canary` to `test_fault_injection.py`; a 10% next-tick gap on a normal exit uses the decision mid and enters Canary.
- Added `test_paper_end_of_run_retries_thin_book_partial`: a short position that cannot be closed in one pass is retried, closes on the second attempt, and both evaluations appear in `ticks.jsonl` and forensics.

Checks:

- `python3 run_all.py` -> all nine suites passed, zero skips.
- `python3 test_invariants.py` -> `FUZZER PASSED 5000 ADVERSARIAL STEPS WITH ZERO INVARIANT VIOLATIONS!`; breakdown included `fill_entry=174`, `fill_close=176`, `fill_partial=70`, `canary_slippage_reset=42`, `multi_position_release=43`, `restart_clock=138`, `risk_roots=858`, `stress_gt1=770`, `capital_flow=278`, `timelock=347`.
- `python3 test_fault_injection.py` -> seven drills passed, including `drill_normal_exit_gap_triggers_canary`.
- `python3 pipeline_demo.py` -> baseline scenarios unchanged (Honest Trend protected median $27,872 / p10 $13,164; Smooth Tail-Bomb blocked; Overfit Scalper protected median $9,744).
- `python3 cli.py xray sample_trades.csv --trials 5` -> `DEPLOY_ACTIVE (min_s_price=7.6, vol_floor=5.8%)`.
- CLI `init` + `eval --reduce-only` printed strict JSON with `"s_price": "Infinity"` and `order_id: null`.

Live v3 (public, read-only Hyperliquid; no keys, no orders):

- Command: `python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir live_run_v3 2>&1 | tee live_run_v3/run.log`.
- Duration 900.545 s, 451 ticks, 450 valid books, 470 audit events, 8 evaluations, 4 completed trades, no run error.
- `sigma_eff` mean 0.034833 (min 0.03462, max 0.03501); `market_stress_mult` mean 1.161089 (min 1.154, max 1.167); spread median 0.162654 bps, max 2.445486 bps.
- Entry decisions: `S_price` mean 19.1275; `S_struct` on decisions n=8, median 0.15, max 0.30. All four entries were `RESIZE` by `CAPPED_BY_S_STRUCT`; all four exits were `ALLOW` under `REDUCE_ONLY_ALWAYS_ALLOWED`.
- Exit slippage values: -0.894825, -0.732702, -1.383497, +1.021480 bps. These vary with actual next-tick price movement and are no longer a flat half-spread.
- Broker cash 9987.23791104 equals core sleeve equity; ledger gap 0.0; `recon_mismatch=false`; `recon_halts=0` is now a genuine independent-ledger cross-check.
- HTTP: 533 requests, 0 retries, 0 reconnects, median book latency 431.99 ms, median context latency 648.53 ms, connection reuse enabled.
- Forensics: chain verified, head `d06101128d9736ffa7b0c48693bb0b99bf264dc700c6f04e8bd18bc0bfe9e90a`; tamper test on a temporary copy detected line 217.
- `sha256sum`: audit `8615796790027785935faf9c8f435e7a4504440226384f9bbd05a2fd942cbf29`; ticks `bd5471b73b3841939da130a6ac364f18ab20521ab06ba9d2efbf48801a8ce585`; summary `4270fd78e5cca01158248730b553168be630436db41283b6e5e9a67b1d77b010`.

Non-claims:

- The window was calm and flat most of the time. It did not contain a tail crash, a funding flip, a network outage, or a frozen book. Those paths are covered only by the deterministic drills.
- Paper fills assume displayed L2 depth is executable, ignore queue position and hidden liquidity, and do not simulate funding payments or cross-margin liquidation.

## 25. Second-Round Audit Phase 6 — Audit Report, Experiment 13, and Documentation Reconciliation

| Field | Value |
| :--- | :--- |
| Sequence | 25 |
| Local time | 2026-11-27T17:00:57+0330 |
| UTC time | 2026-11-27T13:30:57Z |
| Checkpoint | `docs(audit): record second-round remediation and live v3` |

Actions:

- Added Section 7 to `LIVE_AUDIT_REPORT.md` with a fourteen-row defect-to-fix-to-test table, the exact verification matrix, the live v3 metrics, the four observed `exit_slippage_bps` values, SHA-256 hashes, remaining structural limits, and rejected additions. Sections 1–6 remain intact.
- Added Experiment 13 to `docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md` and updated the executable-versus-historical note to include it.
- Updated `docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md` for the explicit multi-position unrealized release and the exact two-regime price-capacity solution.
- Updated `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md` for the `released_unrealized_pnl` contract, HTTP method and body-size enforcement, `rejected_events`, and the v3 artifact path.
- Updated `README.md` for the `/seed_returns` route, method and body handling, the decision-mid exit rule, and the v1/v2/v3 artifact history.

Checks:

- `git log --oneline f962194..HEAD` -> `186a7d3`, `4f08fbd`, `7748ead`, `fd31a00`, `96629e9`, `3fa43d4`, `d33f32c`, `764c48a`, `332f651`, `28029bc`, `b183c67`, `8ae8145`, plus this documentation commit.
- `rg -n "position_side"` -> only historical log/report entries and the renamed tick key `open_position_side`.
- `git status --porcelain` -> clean after the documentation commit.

## 26. Third-Round Audit Phase 1 — Final Pre-Freeze Defect Remediation (v0.2.0 Candidate)

| Field | Value |
| :--- | :--- |
| Sequence | 26 |
| Local time | 2026-11-27T18:01:27+0330 |
| UTC time | 2026-11-27T14:31:27Z |
| Checkpoint | `fix(core): close final pre-freeze audit defects before v0.2.0 freeze` |

Findings fixed (root cause -> change):

1. Canary wall-time gate could be backdated to a stale snapshot. `on_fill` now uses `enter_ts = max(heartbeat, timestamp)` for both `_enter_canary(..., restart=True)` and `_check_floor_breach`, so entering Canary is never backdated while the unlock gate still compares against the latest accepted snapshot.
2. Unbounded `released_unrealized_pnl` could inflate capacity. `_sync_total_equity` now sums `s.equity + min(0.0, s.unrealized_pnl)`; `on_snapshot` reconciliation keeps the exact `sum(s.equity + s.unrealized_pnl)` ledger.
3. `suggest_vault_sweep` accepted `NaN`, `sweep_ratio > 1`, and negative `trigger_pct`; it now raises `ValueError`.
4. `reduce_only` dust (`0.001`) rounded to `0.0`; positive dust below one cent is now preserved and rounding never exceeds the requested notional.
5. `load_state` now validates the root object, `cfg`/`sleeves`/`vols` dicts, per-entry dicts, and a finite `pending_cfg_activates_at`, converting structural `TypeError`/`KeyError`/`AttributeError` into `ValueError`.
6. `_validate_intent` is now the public `validate_intent` (kept as an internal alias); `sidecar.py` calls the public method.
7. `cli.py xray --out` crashed on negative-edge CSVs because `trades_for_95pct_proof` is `+inf`; the payload now passes through `_json_safe` before strict serialization.
8. `SidecarEngine._audit` now creates the audit parent directory and `flush()` + `os.fsync()` each append.
9. `ExAnteRiskGuard.requestConfigUpdate` now rejects `minSPrice == 0`, `maxStructBps == 0`, `maxStructBps > BPS`, and `volFloorBps == 0` with `InvalidConfig()`.
10. `reference_bot.py` no longer double-steps the Canary counter/EMA: the zero-PnL carry close passes `counts_for_canary=False`. `run_reference_bot(audit_out=...)` now returns the engine so the audit trail is verifiable.
11. `hyperliquid_paper.py`: added `LocalMonotonicClock` (wall anchor + `time.monotonic`) injected into the public client and session; `exit_slippage_bps` is now quantity-weighted with per-fill records; exit tick actions record `decision_mid`/`fill_price`/`filled_qty`; `_seed_volatility` rejects non-finite closes/returns; default `--out-dir` is `live_run_v4`.
12. Tests: literal `NaN`/`Infinity` JSON tokens are now sent to the real HTTP server; `test_invariants.py` mirrors the non-positive-ledger reconciliation rule; twelve new regressions were added.

New regressions in `test_hardening.py`: `test_canary_stale_snapshot_does_not_unlock_early`, `test_conservative_total_equity_blocks_unconfirmed_gain_inflation`, `test_suggest_vault_sweep_rejects_invalid_bounds`, `test_reduce_only_preserves_sub_cent_dust`, `test_load_state_rejects_malformed_shapes`, `test_public_validate_intent_api`, `test_cli_xray_negative_edge_writes_strict_json`, `test_sidecar_creates_nested_audit_parent`, `test_reference_bot_carry_exit_does_not_double_step_canary`, `test_paper_quantity_weighted_exit_slippage`, `test_paper_local_clock_survives_wall_clock_step_back`, `test_paper_seed_volatility_rejects_non_finite`.

Checks:

- `python3 run_all.py` -> all 9 suites passed.
- `python3 pipeline_demo.py` -> baseline OOS numbers unchanged (raw med 134,729 / protected med 27,872; tail-bomb blocked; overfit scalper in cold-start canary).
- `python3 test_invariants.py` -> 5,000 steps, zero invariant violations.
- `python3 test_fault_injection.py` -> all 7 drills passed.
- CLI smoke: `init`, `eval --reduce-only` (approved 0.001, strict JSON `"Infinity"`), `xray sample_trades.csv --out`, and negative-edge `xray --out` all succeed.
- Solidity: no Foundry toolchain is installed in this environment (`forge` resolves to an unrelated shell tool), so the contract change was reviewed by hand against the constructor guard; it mirrors the existing `InvalidConfig()` checks.

## 27. Path A Phase 3 — Real Public Hyperliquid Dataset Snapshot

| Field | Value |
| :--- | :--- |
| Sequence | 27 |
| Local time | 2026-11-27T18:55:00+0330 |
| UTC time | 2026-11-27T15:25:00Z |
| Checkpoint | `feat(research): fetch and snapshot real Hyperliquid public historical dataset` |

Actions:

- Added `research/fetch_public_data.py` (stdlib only, `http.client`, reused TLS connection, exponential backoff on 429/5xx/network errors, read-only `POST https://api.hyperliquid.xyz/info`).
- Fetched 2,001 daily candles per coin (`candleSnapshot`, interval `1d`) for BTC, ETH, SOL and the full public `fundingHistory` (paged 500 records at a time) for each coin.
- Wrote `research/data/{candles,funding}_<COIN>.json` plus `manifest.json` with fetch time, endpoint, per-file SHA-256, coverage, gap counts, and the common funding window. `--verify` re-checks every hash offline.

Integrity results:

- Candles: 2,001 bars each, 2021-06-05 → 2026-11-26, zero timestamp gaps, all prices positive and finite.
- Funding: 30,526 records each, 2023-05-12 → 2026-11-27; 1,265 complete 24-hour days per coin, 31 partial days (excluded from carry signals).
- Common window across BTC/ETH/SOL: 2023-05-12 → 2026-11-27 (1,295.6 days).
- `python3 research/fetch_public_data.py --verify` -> manifest verified.

Notes:

- The first fetch attempt died on a transient DNS failure after ~5 minutes; the script was changed to reuse one TLS connection with reconnect-and-backoff, and the retry completed cleanly. No data were fabricated or backfilled.

## 28. Path A Phase 4 — Five-Stage Structural-Edge Study on Real Data

| Field | Value |
| :--- | :--- |
| Sequence | 28 |
| Local time | 2026-11-27T19:05:00+0330 |
| UTC time | 2026-11-27T15:35:00Z |
| Checkpoint | `feat(research): add Path A 5-stage structural-edge study on real Hyperliquid data` |

Actions:

- Added `research/strategy_research.py` (stdlib only): Donchian convex trend and delta-neutral funding carry, chronological 70/30 split, 18 pre-registered trials (`M=18`), ±30% plateau, 2× friction, ETH/SOL transfer, top-3 removal, one-shot holdout into `xray.run_xray` + `derive_deployment_plan`, and a holdout replay through the frozen `RiskCore v0.2.0` / `SidecarEngine` / `Forensics` stack (raw vs protected, single and isolated dual-sleeve).
- Added `research/test_research.py` and wired it into `run_all.py` as the tenth suite (offline manifest verification, two full runs, deterministic digest comparison, forensics chain check).
- Added `research/README.md`.

Harness defects found and fixed during development (recorded for honesty):

- The first `_in_segment` helper selected trades *after* the split index while being used for the in-sample grid, i.e. it silently computed out-of-sample statistics and labelled them IS. It was replaced by an explicit `(start_idx, end_idx)` segment filter; trades straddling the boundary belong to neither segment.
- The carry sleeve's entry notional was read from a non-existent plan key, and the replay initially marked positions at the same day's close before executing at that day's open (lookahead). Both were fixed; the replay now marks at the previous close and credits funding only on days actually held.
- A stale `path_a_state.json` from a failed run made the next run's snapshots move backwards; stage 5 now clears its own state and audit artifacts before replaying.

Results (BTC, IS 2021-06-05 → 2025-04-04, OOS 2025-04-05 → 2026-11-26):

- Trend: no parameter set passed the IS gates (best-mean cell 20/13 had `mean_without_top3 = -0.59%`, i.e. a top-3-driven edge). Diagnostic holdout: 9 trades, mean -1.23%, X-Ray `DANGEROUS`, blocked pre-flight.
- Carry: eligible candidate `entry 10.5% / exit 5.0%` annualized (11 IS trades, +264 bps mean, plateau and 2× friction survive, ETH/SOL positive). Holdout: 9 trades, +5.44% total, mean +60 bps, X-Ray `CAUTION` with `LAB_OVERFIT_RISK` (t=1.65 < noise bar 3.40), plan `DEPLOY_COLD_START_CANARY`.
- Protected replay: trend -6.39% vs raw -13.90% (max DD 14.0% vs 31.4%); carry +0.73% vs raw +5.44% (risk sizing and Canary probation cut exposure); dual-sleeve trend -6.39%, carry +0.73%, zero vault sweeps.
- Forensics chain verified, 836 events, `recon_halts=0`; `metrics_sha256=32ccf95b33534724...` reproduced across two runs.

Checks:

- `python3 run_all.py` -> all 10 suites passed.
- `python3 research/test_research.py` -> passed.

## 29. Frozen v0.2.0 and Path A Phase 5 — 30-Minute Live Public-Data Paper Session (`live_run_v4/`)

| Field | Value |
| :--- | :--- |
| Sequence | 29 |
| Local time | 2026-11-27T19:40:00+0330 |
| UTC time | 2026-11-27T16:10:00Z |
| Checkpoint | `test(live): add 30-minute live v4 evidence after v0.2.0 freeze` |

Freeze:

- `git tag v0.2.0` -> `db5c258d9772982412364b368acc49b2357e0a5a`, created on a clean tree after all ten suites passed.
- `risk_core.py`, `sidecar.py`, `forensics.py`, and `xray.py` have had no changes since the tag.

Run:

- Command: `python3 hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir live_run_v4 2>&1 | tee -a live_run_v4/run.log`.
- Public read-only Hyperliquid `info` endpoint only; no keys, no authenticated endpoints, no real orders.
- 1,801.6 s, 781 ticks, 780 valid books, 840 audit events, 28 evaluations, 14 completed trades, no run error.
- 14 `RESIZE` (`CAPPED_BY_S_STRUCT`) entries and 14 `ALLOW` (`REDUCE_ONLY_ALWAYS_ALLOWED`) exits; $139,611.77 requested, $41,883.48 approved (70.0% shaved).
- Entry `S_price` n=14, min 21.79, median 21.955, max 22.22; `S_struct` n=28, median 0.15, max 0.30; `sigma_eff` 0.0300 on every tick; stress 1.000 throughout.
- Spread median 0.1667 bps, p95 0.6668 bps, max 3.9995 bps; book latency median 484 ms (p95 1,974 ms, max 8,961 ms); context latency median 1,320 ms (p95 3,973 ms).
- Trades: 1 win, gross -$10.06, fees $41.88, net -$51.94; max drawdown 0.519%; final sleeve equity $9,948.06 against an $8,000 floor.
- Broker cash equals core sleeve equity ($9,948.05846489), `ledger_gap = 0.0`, `recon_mismatch = false`, `recon_halts = 0`.
- HTTP: 942 requests, 5 retries, 5 reconnects, connection reuse enabled.
- `levels_consumed`: entries 1-7 (mean 1.5), exits 1-2 (mean 1.07). One entry walked seven displayed ask levels.
- `summary.risk.s_struct_on_decisions.n = 28` equals `forensics.total_evaluations = 28`.
- `exit_slippage_bps`: 2.662407, 1.250010, 0.303446, -2.251670, -0.416663, 0.750244, 3.585335, -1.913016, 0.832044, -2.581505, 2.585466, 0.250156, 0.083374, 0.083335. Each was recomputed from `ticks.jsonl` `decision_mid`/`fill_price` and matches to six decimals; the two 0.083 values are half-spread on ticks with no mid movement, not a flattened model.
- Forensics: chain verified, head `63b4cac374559f0fbb0fed29da62a652a7c454cfc3288ff15223089b4ed87cb5`; tampered copy detected at line 147.
- `sha256sum`: audit `b173940a186dbb6bceeddfd4cd25839bf96574543a1e450c90822c72ead29532`; ticks `5841492ae2dc13459a10fd186075f3a87acefd363089359eec5ecb30b7c6161a`; summary `74cb18c8d4ca5b4f8556fc24cee61c53311f1112168d2394ca5303ae5e7a2db8`; state `336ddd99086810abbb1b43d2bef3177fa18290dc1f0125188273781831b721b9`.
- `git diff 9201e65..HEAD -- live_run live_run_v2 live_run_v3` -> empty; earlier artifacts untouched.

Non-claims:

- The window was calm: stress 1.000, `sigma_eff` pinned to the 3% floor, no funding flip, outage, frozen book, Canary event, or reconciliation halt.
- Fourteen round trips cannot establish an edge; fees dominated gross PnL.
- Paper fills ignore queue position, hidden liquidity, funding payments, cross-margin, and liquidation.

## 30. Path A Phase 6 — Documentation Reconciliation, Final Verification, and Clean Tree

| Field | Value |
| :--- | :--- |
| Sequence | 30 |
| Local time | 2026-11-27T19:50:00+0330 |
| UTC time | 2026-11-27T16:20:00Z |
| Checkpoint | `docs(audit): record v0.2.0 freeze, Path A real-data study, and 30m live v4` |

Actions:

- `LIVE_AUDIT_REPORT.md`: header now lists v1–v4 with dates; new Section 8 covers the twelve pre-freeze defects, the `v0.2.0` freeze, the Path A outcome, the full live v4 metrics table (including every `exit_slippage_bps`), the forensics head hash, the tamper line, and the SHA-256 digests; the Reproduction block now uses the 10-suite runner, the research commands, and `live_run_v4`.
- `docs/03`: added Experiment 14 (Path A real-data 5-stage study with the full IS grids, holdout table, and frozen-core replay) and Experiment 15 (30-minute live v4 session); the executable-vs-historical callout now includes Experiments 14 and 15.
- `docs/02`: documented the conservative `total_equity`, the Canary `enter_ts` rule, sub-cent `reduce_only` preservation, structural `load_state`/`suggest_vault_sweep` validation, the monotonic local clock, and quantity-weighted exit slippage.
- `docs/05`: added the public `validate_intent` contract, the conservative equity rule, dust preservation, state-loading validation, audit `fsync`/parent-directory behavior, the monotonic clock, per-fill slippage records, and the new default `--out-dir`.
- `README.md`: 10-suite runner, Path A quickstart, `live_run_v4` command and artifact history, and updated documentation pointers.

Final verification matrix:

- `python3 run_all.py` -> all 10 suites passed (12 production scenarios, adapter checks, 5,000-step fuzzer, core hardening regressions, fault-injection drills, X-Ray diagnostics, CLI X-Ray, reference bot, sidecar hash chain, Path A harness).
- `python3 pipeline_demo.py` -> baseline unchanged (raw med $134,729 / protected med $27,872; tail-bomb blocked; overfit scalper in cold-start Canary).
- `python3 test_invariants.py` -> 5,000 steps, zero invariant violations.
- `python3 test_fault_injection.py` -> all 7 drills passed.
- `python3 research/strategy_research.py` -> reran cleanly; committed artifacts restored afterwards so the tree stays clean and the documented `metrics_sha256` still matches.
- `python3 forensics.py` on `live_run/`, `live_run_v2/`, `live_run_v3/`, `live_run_v4/` -> all four chains verified (heads `a419a72e08b1…`, `209034627b25…`, `d06101128d97…`, `63b4cac37455…`).
- CLI smoke: negative-edge `xray --out` writes strict JSON (`"Infinity"` string, `deploy=false`); `init`; `eval --reduce-only` with `0.001` returns `ALLOW` and `approved_notional=0.001`.
- `rg -n "position_side"` -> only the historical log/report prose and the unrelated tick key `open_position_side`.
- `git diff v0.2.0..HEAD -- risk_core.py sidecar.py forensics.py xray.py` -> empty.
- `git diff 9201e65..HEAD -- live_run live_run_v2 live_run_v3` -> empty.
- `git tag -l` -> `v0.2.0` at `db5c258`.

---

## 31. Post-Audit Phase 1 — Core, Sidecar, Forensics & Adapter Fixes (prepare `v0.2.1`)

| Field | Value |
| Local time | 2026-11-28T12:00:00+0330 |
| UTC time | 2026-11-28T08:30:00Z |
| Checkpoint | `fix(core): close canary stacking and boundary defects for v0.2.1` |

Findings and fixes (root cause first):

- **Canary stacking loophole (`risk_core.evaluate`).** The Canary branch capped each order by `eff_eq * canary_ratio` but never subtracted already-committed exposure, and `S_price` is bypassed in Canary, so a dying sleeve could stack many concurrent orders up to a multiple of `canary_ratio`. Fix: `used_canary = sum(p.notional for p in sleeve_active)`; `remaining_canary = max(0, eff_eq*canary_ratio - used_canary)`; `approved = min(desired, remaining_canary, cap_struct)`. Single-position behaviour is unchanged.
- **Sidecar NTP wall-clock vulnerability (`sidecar.py`).** HTTP handlers passed raw `time.time()`; an NTP step-back made `/snapshot`/`/fill` fail with `timestamp moved backwards` and set `recon_mismatch`. Fix: shared `LocalMonotonicClock` (wall-anchored + `time.monotonic`), injected into `SidecarEngine` and used by `handle()`/`make_handler`; explicit `now=` remains injectable for deterministic tests.
- **Audit hash advanced before disk write (`sidecar._audit`).** `last_audit_hash` was updated before the file write/fsync, so an `OSError` could desync the chain. Fix: write + flush + `os.fsync` first, then set `last_audit_hash`; also `mkdir(parents=True)` and `fsync` the append.
- **`clock_skew_rejects` not surfaced (`forensics.py`).** `CLOCK_SKEW_DETECTED` rejections were invisible. Fix: added `ForensicsReport.clock_skew_rejects`, counted and printed.
- **Negative telemetry accepted (`market_stress.py`).** Negative `oi_to_spot_ratio`/`abs_funding_annual`/`liq_wall_dist_pct` and non-positive `spread_vs_normal` passed. Fix: raise `ValueError`.
- **Multi-strategy uPnL attribution (`adapter_example.py`).** `sync_snapshot` summed all positions' uPnL into one sleeve and dropped `released_unrealized_pnl` on reduce-only fills. Fix: group by `strategy_id`, pass `released_unrealized_pnl` on closes.
- **Inverse short PnL (`reference_bot.py`).** Shorts used the Coin-M `(entry/price - 1)` formula. Fix: linear `(entry - price)/entry` for both mark and realized.
- **`cli.py init` non-determinism.** Added `--now` (validated finite) so historical replays can stamp `canary_entered_at` deterministically.
- **Paper runner staleness & end-of-run exit (`hyperliquid_paper.py`).** `fetch_context()` now runs before `fetch_book()` so a slow context fetch cannot leave a stale book; `last_context_at` is stamped from `last_context.received_at`; `fetch_daily_candles` uses `self.clock()`. Added `_exit_reference()` so normal exits keep the decision-tick mid (genuine slippage visible) while only stale delayed exits refresh to `book.mid` and record `outage_gap_bps`; `_close_at_end` reuses it.

Regressions added to `test_hardening.py`: Canary total-exposure cap; sidecar monotonic clock + audit-hash write order; HTTP sidecar survives wall step-back; forensics `clock_skew_rejects`; adapter multi-strategy uPnL + reduce-only release; linear short PnL; `cli init --now`; paper context-before-book; paper end-of-run decision-mid + outage gap. `test_invariants.py` asserts the Canary total-exposure cap inside the 5,000-step fuzzer.

Verification: `python3 test_hardening.py` (passed), `python3 test_invariants.py` (5,000 steps, zero violations), `python3 test_fault_injection.py` (7 drills), `python3 run_all.py` (all 10 suites), `python3 pipeline_demo.py` (baseline unchanged). Reference bot: Trend active $5,534.67, Carry active $5,337.24, total $11,446.65; audit head `bd5cdcee0f7c…`; `clock_skew_rejects=0`.

---

## 32. Post-Audit Phase 2 — Path A Research Harness Defects

| Field | Value |
| Local time | 2026-11-28T13:30:00+0330 |
| UTC time | 2026-11-28T10:00:00Z |
| Checkpoint | `fix(research): correct Path A clock, splits, sizing and forensics` |

Findings and fixes (root cause first):

- **Stage 5 same-day clock collision (`CLOCK_SKEW_DETECTED`).** Trend used `now+1/+2` and carry reused `now+1` on shared days, so carry's second call was rejected as backward. Fix: one strictly monotonic intra-day cursor incremented before every `/evaluate` and `/fill` across all sleeves; each day is anchored at its own `day_ts`.
- **Stage 5 mislabeled / duplicated runs.** `trend_protected`, `carry_protected`, and `dual_sleeve` all wrote the same dual-sleeve books. Fix: genuinely distinct fresh-engine runs — `trend_diagnostic_protected` (trend alone, default config, labelled `diagnostic_only` when IS failed), `carry_default_protected` (carry alone, default config), `carry_plan_protected` (carry alone using the actual Stage 4 `DeploymentPlan` config + `start_in_canary`, or honestly blocked), and `dual_sleeve` (shared BTC/hyperliquid S_struct contention documented).
- **Empty volatility (`vols == {}`).** Stage 5 never seeded returns. Fix: `/seed_returns` from IS daily returns before OOS, and `asset_daily_returns` on every OOS `/snapshot`.
- **Friction mismatch.** Stage 4 used `(FEE+SLIP)` per side while Stage 5 dropped slippage; trend `raw_return` omitted entry cost. Fix: identical `cost = (FEE_BPS+SLIP_BPS)/1e4` in both stages and both entry and exit costs deducted.
- **Vault sweeps after the replay.** Fix: 30-day `suggest_vault_sweep`/`/capital_flow` now runs inside the daily `_replay` loop with the monotonic clock.
- **`_t_stat` used population stdev.** Fix: sample `statistics.stdev`, matching `xray.py` exactly.
- **`carry_trades` last-bar `IndexError`.** Fix: loop stops one bar early.
- **Carry split on the wrong window.** Carry was split on 2,001 candles (52.5/47.5 effective) and dropped 8-hour funding days. Fix: carry is split 70/30 on its own hourly-funding window from `2023-06-08`; trend keeps its own candle split; both IS/OOS date ranges are recorded. Zero-volume pre-Hyperliquid backfill counts are recorded in the dataset metadata and manifest.
- **Edge-cell plateau false positive.** Edge cells were marked plateau without testing their `-30%` neighbour. Fix: full ±30% neighbourhood test — missing neighbours are probed at exactly ±30% as a robustness check (not an optimisation trial), so `M` stays 18.
- **Basis risk understated.** Fix: 10/50/100 bps basis-shock sensitivity table plus explicit non-claims that spot-perp basis, short-leg margin, and liquidation are not modeled.
- **Absolute local paths in summaries.** Fix: summaries carry only audit filenames, never absolute paths.

Results on the committed real dataset (honest, not tuned): neither sleeve passes every IS gate. Trend's edge is entirely top-3 outliers (`mean_without_top3 < 0` for all nine cells), so no trend candidate is eligible; the best diagnostic cell (20,13) is replayed as `diagnostic_only`. The interior/edge-probed carry candidate (0.195, 0.05) has zero OOS trades, so carry is `BLOCKED_INSUFFICIENT_HOLDOUT_SAMPLE`. Stage 5 therefore reports `trend_diagnostic_protected` (raw −13.9% vs protected −3.6%, 9 trades) and a dual-sleeve that is effectively trend-only in the shared carry window; carry standalone is honestly marked "no OOS trades".

Regressions added to `research/test_research.py`: last-bar carry exit, sample-std `t_stat` equal to the X-Ray formula, same-day Trend+Carry collision with `clock_skew_rejects == 0`, and a full 5-stage harness run on a deterministic synthetic fixture (deterministic `metrics_sha256`, valid chains, `clock_skew_rejects == 0`, `recon_halts == 0`, `seed_returns` present, plan wiring present, no absolute paths). The suite now runs fully offline without committed `research/data`.

Verification: `python3 research/test_research.py` passed; `python3 run_all.py` all 10 suites; real-data `strategy_research.py` deterministic across two runs (`metrics_sha256` identical), all Stage 5 chains valid with `clock_skew_rejects=0`, `recon_halts=0`.

---

## 33. Post-Audit Phase 3 — Artifact Hygiene, Repo Bloat Cleanup & Offline CI

| Field | Value |
| Local time | 2026-11-28T14:30:00+0330 |
| UTC time | 2026-11-28T11:00:00Z |
| Checkpoint | `chore(repo): purge raw artifacts, add retention policy and hygiene gate` |

Repository bloat: the tracked tree was ~12 MB, of which >95% was raw historical JSONs and multi-run live logs. Removed from git and the working tree: `live_run/`, `live_run_v2/`, `live_run_v3/`, `live_run_v4/`, `research/data/*.json`, `research/results/*.jsonl`, `research/results/*_state.json`, `research/results/path_a_summary.json`, and all `__pycache__/`. Tracked size after cleanup: **663,903 bytes across 34 files** (was 12,537,505 bytes).

Historical live evidence retained as compact metrics (forensics re-verified before deletion; all chains valid, `clock_skew_rejects=0`, `recon_halts=0`):

| Run | Duration s | Ticks | Evals | s_struct n | Trades | Net PnL | Ledger gap | Head (12) |
|-----|-----------:|------:|------:|-----------:|-------:|--------:|-----------:|-----------|
| live_run | 901.9 | 448 | 6 | 6 | 3 | −11.67 | n/a | a419a72e08b1 |
| live_run_v2 | 902.0 | 429 | 12 | 11 | 6 | −21.09 | 0.0 | 209034627b25 |
| live_run_v3 | 900.5 | 451 | 8 | 8 | 4 | −12.76 | 0.0 | d06101128d97 |
| live_run_v4 | 1801.6 | 781 | 28 | 28 | 14 | −51.94 | 0.0 | 63b4cac37455 |

Retention policy and tooling:

- `.gitignore` now ignores `live_run*/`, `artifacts/`, `research/data/*.json`, `research/results/*.jsonl`, `research/results/*_state.json`, and the old results summary.
- `research/fetch_public_data.py --clean` purges raw dataset JSONs before fetching.
- `research/strategy_research.py --clean` purges prior raw audit/state files before running.
- `hyperliquid_paper.py --clean` purges prior raw run files in `--out-dir` before running.
- `reports/` holds only compact, dated, verified summaries (< 25 KB, no absolute paths).
- `research/test_research.py` now runs the full 5-stage harness on a deterministic synthetic fixture, so `run_all.py` is 100% offline with zero committed data files.

New `test_hygiene.py` wired into `run_all.py` (now **11 suites**) enforces: no tracked file > 250 KB; no tracked `ticks.jsonl`/`audit.jsonl` or `__pycache__`; no home-directory absolute paths in tracked JSON/Markdown; tracked working-tree size < 1 MB; and the suite count quoted in `docs/05` matches `run_all.SUITE_COUNT`.

Verification: `python3 run_all.py` -> all 11 suites passed; `python3 test_hygiene.py` -> `HYGIENE PASSED (tracked size 663903 bytes across 34 files)`.

---

## 34. Post-Audit Phase 4 — Fresh Post-Audit Executions (Real Path A + Live Public Session)

| Field | Value |
| Local time | 2026-11-28T16:00:00+0330 |
| UTC time | 2026-11-28T12:30:00Z |
| Checkpoint | `test(evidence): fresh post-audit Path A and live public session` |

Offline matrix (all offline, deterministic):

- `python3 run_all.py` -> all 11 suites passed.
- `python3 pipeline_demo.py` -> baseline unchanged (Honest Trend raw med $134,729 / protected med $27,872; Tail-Bomb blocked; Overfit Scalper cold-start Canary).
- `python3 test_invariants.py` -> 5,000 steps, zero invariant violations (operation mix includes `canary_zero`, `slippage_shock`, `canary_slippage_reset`, `multi_position_release`, `restart_clock`, `risk_roots`, `stress_gt1`).
- `python3 test_fault_injection.py` -> all drills passed, including `drill_normal_exit_gap_triggers_canary` (`exit_slippage_bps > 900`).
- CLI smoke: negative-edge `xray --out` writes strict JSON (`"Infinity"` string, `deploy=false`); `init --now 1700000000`; `eval --reduce-only` with `0.001` returns `ALLOW`, `approved_notional=0.001`, `s_price="Infinity"`.

Fresh Path A real-data run (public read-only `info` endpoint):

- `python3 research/fetch_public_data.py --clean` -> 2,001 daily candles and 30,538 funding records per coin for BTC/ETH/SOL; common funding window 2023-05-12 -> 2026-11-28; 0 candle gaps; 630 zero-volume pre-Hyperliquid backfill days disclosed.
- `python3 research/strategy_research.py` twice -> identical `metrics_sha256 = 5690095bd8e06b12953b690e5bd873ad9b021754dc59e332e624d139916952de`.
- Splits: trend IS 2021-06-06 -> 2025-04-05 (1,400 d), OOS 2025-04-06 -> 2026-11-27 (601 d); carry IS 2023-06-08 -> 2025-11-11 (888 d), OOS 2025-11-12 -> 2026-11-27 (381 d).
- Stage 3: every trend cell fails `mean_without_top3 > 0` (top-3-driven). Six carry cells pass every gate (transcription corrected in §42; an earlier revision of this entry said four); the higher IS mean selects 19.5% / 5.0%.
- Stage 4: trend diagnostic `DANGEROUS`, `t=-0.38` vs noise bar 3.40, blocked; carry candidate has 0 holdout trades -> `BLOCKED_INSUFFICIENT_HOLDOUT_SAMPLE`.
- Stage 5: `trend_diagnostic_protected` raw -13.90% vs protected -3.61% (max DD 31.4% -> 12.9%, 9 trades, 18 evals); `carry_default_protected`/`carry_plan_protected` honestly empty/blocked; `dual_sleeve` trend +1.87% (5 trades), carry 0.00%, shared BTC/hyperliquid `S_struct` bulkhead documented. All chains valid, `clock_skew_rejects=0`, `recon_halts=0`; tampered copies detected at line 1. Compact summary: `reports/path_a_summary.json` (21,977 bytes, no absolute paths).

Fresh live public-data paper session (`v0.2.1`, read-only, no keys):

- Command: `python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean`.
- Ran 900.098 s (06:34:28 -> 06:49:29 local), 450 ticks / 450 valid books, 0 errors.
- `audit events = 460` (transcription corrected in §42; an earlier revision of this entry said 60), `evaluations = 4`, `s_struct_on_decisions.n = 4` (match), `s_price` entries n=2 (22.18-22.22), `S_struct` median 0.15 / max 0.30, `sigma_eff` pinned at 0.03 (calm).
- Spread median 0.1668 bps; book latency median 428 ms (max 821 ms); context latency median 888 ms (max 1,421 ms); context age median 4.5 s (max 9.96 s); max inter-tick gap 3.62 s (the old 33.89 s blind gap is gone; context is fetched before the book).
- Trades: 2 round trips (both `MAX_HOLD`), net -$7.9985; each exit `levels_consumed=1`; broker ledger gap 0.0; `recon_mismatch=false`; `clock_skew_rejects=0`; HTTP 527 requests, 0 retries, 0 reconnects, connection reuse on.
- Exit slippage: both exits at 0.083378 / 0.083410 bps (half-spread only; the mid did not move between decision and execution in this calm window). Independently recomputed from `decision_mid`/`fill_price` and matches to six decimals. Genuine next-tick gap capture is proven by `drill_normal_exit_gap_triggers_canary` (>900 bps) and the historical v4 run (values 2.66 to -2.58 bps).
- Forensics: chain verified, head `6a745b30316fbb15…`; tampered copy detected at line 1. SHA-256: audit `91d708952e2eacc0…`, ticks `4b59d91b8127dbf3…`, summary `784ebf159f267eb3…`, state `ab7a26b940874192…`. Compact summary: `reports/live_paper_summary.json` (4,463 bytes, no absolute paths).
- Raw `artifacts/live_latest/` files purged after verification.

---

## 35. Post-Audit Phase 1 — `v0.2.2` Core, Sidecar, Forensics & X-Ray Hardening

| Field | Value |
| :--- | :--- |
| Local time | 2026-11-28T17:00:00+0330 |
| UTC time | 2026-11-28T13:30:00Z |
| Checkpoint | `fix(core): harden close accounting, audit ordering, and xray semantics for v0.2.2` |

Findings and fixes:

- **Partial close silently released zero unrealized PnL.** `RiskCore.on_fill` now requires an explicit finite `released_unrealized_pnl` for every partial close and every close that does not count for Canary. The only omission allowed is a completed Canary-counting close on a sleeve with at most one confirmed position. Invalid fills set `recon_mismatch=True`.
- **Eight-character UUID order IDs.** Replaced the 32-bit prefix with the full `uuid.uuid4().hex`; a regression patches two UUIDs sharing the same first eight characters and proves both reservations survive.
- **Persist-before-audit split-brain.** Sidecar mutations now snapshot core state, append and fsync the audit record, then persist atomically. Audit or persist failure restores the pre-mutation core, sets `recon_mismatch=True`, and returns HTTP 500. The documented guarantee is audit-first: the audit log may be ahead of `state.json` after a persist failure, never behind a persisted mutation.
- **Permissive JSON and missing socket timeout.** HTTP parsing rejects bare `NaN`, `Infinity`, and `-Infinity`; request reads use a 10-second handler timeout and return a clean rejection on timeout or truncation. Loading an existing state with a conflicting explicit `RiskConfig` now raises `ValueError`.
- **Forensics blind spots.** Internal blank audit lines now invalidate the chain at the exact line. Added `canary_fill_entries`, `sizing_shaved_pct`, `total_rejected_notional`, and `blank_lines`; `canary_triggers` remains for compatibility.
- **X-Ray trim discontinuity and zero-loss warning.** The top-three trim now keeps at least three observations (`k = min(3, max(0, n - 3))`), and all-positive streams receive `NO_LOSING_TRADES_OBSERVED`.

Regressions added to `test_hardening.py`: partial-close release contract, full UUID reservation identity, sidecar audit-failure rollback, conflicting persisted config, blank-line/Canary-fill/sizing forensics, and X-Ray trim plus zero-loss flag.

Verification: `python3 test_hardening.py` passed; `python3 test_invariants.py` completed 5,000 steps with zero violations; `python3 test_fault_injection.py` passed all drills; `python3 run_all.py` passed all 11 suites; `python3 pipeline_demo.py` kept the baseline (Honest Trend raw $134,729 / protected $27,872; Tail-Bomb blocked; Overfit Scalper cold-start Canary). The Phase 1 commit is tagged `v0.2.2`.

---

## 36. Post-Audit Phase 2 — Path A Research Harness Corrections

| Field | Value |
| :--- | :--- |
| Local time | 2026-11-28T17:30:00+0330 |
| UTC time | 2026-11-28T14:00:00Z |
| Checkpoint | `fix(research): remove look-ahead and align Path A replay accounting` |

Findings and fixes:

- **Look-ahead leak.** Stage 5 passed `asset_returns[index]` into the snapshot before evaluating the open at `bars[index].open`. It now passes `asset_returns[max(0, index - 1)]`; a regression captures every snapshot observation and proves `[0.10, 0.20, 0.30]` becomes `[0.10, 0.10, 0.20]`.
- **Dead dual-sleeve parameter and contradictory docstring.** Removed the unused `trend_bars` argument and replaced the discarded `carry_config` with explicit `dual_config`. Stage 5 passes the carry plan config when deployable. The docstring now states that both sleeves intentionally share the global BTC/hyperliquid/USDC `S_struct` bulkhead.
- **Trend fee mismatch.** Added one exact `_trend_net_return` helper used by both `trend_trades` and `_replay`; the exit fee is charged on exit notional rather than entry notional.
- **Same-day action overwrite.** Daily plans are now ordered lists. Exits are processed before entries, and same-day entry/exit collisions are counted in `same_day_skipped` instead of silently overwritten.
- **Stage 5 metadata.** Added `sweep_every`, the active dual-sleeve config, and an explicit carry risk representation note. The shared fault key remains documented rather than pretending the sleeves have independent `S_struct` capacity.
- **Plateau and dead code.** Trend plateau neighbors use `max(1, int(round(v)))`; removed the dead `_neighbors` helper and the dead `fetch_public_data` argument branch. The closed-candle predicate is now consistently `T < now_ms`.

Regressions added to `research/test_research.py`: no current-close look-ahead, explicit dual config wiring, exact trend fee parity, and same-day action ordering.

Verification: `python3 research/test_research.py` passed; `python3 run_all.py` passed all 11 suites.

---

## 37. Post-Audit Phase 3 — Paper Runner Quantiles, Volatility, and Funding

| Field | Value |
| :--- | :--- |
| Local time | 2026-11-28T08:06:00+0330 |
| UTC time | 2026-11-28T04:36:00Z |
| Checkpoint | `fix(paper): correct quantiles, volatility refresh, and funding accounting` |

Findings and fixes:

- **`_stats` p95 inversion on small samples.** The old index formula returned the minimum for `n = 2`, so `p95 < median` could appear in a live summary. Replaced it with R-7 linear interpolation: `pos = 0.95 * (n - 1)`, `lo = floor(pos)`, `hi = ceil(pos)`.
- **Frozen volatility during sessions.** `_snapshot` now accepts an optional `asset_daily_return` and forwards it as `asset_daily_returns`. `PaperSession._observe_market_volatility` emits one realized observation per UTC-day rollover plus an hourly-rate-limited intraday shock that must exceed the current daily volatility, so two-second noise cannot masquerade as a daily return.
- **Hourly funding is now simulated.** `PaperBroker.apply_funding` books a signed cashflow to cash and to the open position. `PaperSession._apply_hourly_funding` applies one cashflow per crossed UTC hour using `-signed_notional * funding_hourly` (a long pays positive funding) and mirrors it through `/fill` with `is_close=False, counts_for_canary=False`, so the broker ledger and core sleeve ledger stay aligned and Canary counters are untouched.
- **End-of-run close hardening.** `_close_at_end` rejects a final book whose `exchange_time_ms` moved backwards, and after a partial exit it refreshes `pending_action` with the new `decision_mid`/`decision_ts` so retries keep a genuine decision reference.
- **Adapter decoupling.** `_apply_exit` now derives the released unrealized mark from `broker.mark(book.mid)` instead of reading `engine.core.sleeves[...]` internals. Entry action records carry `partial`.
- **L2 sort validation and CLI finiteness.** `fetch_book` rejects bids that are not descending and asks that are not ascending. `run_paper_session` rejects non-finite timing parameters (`duration`, `poll_sec`, `context_sec`, `lookback_sec`, `max_hold_sec`, `timeout_sec`, `stale_action_sec`, `book_freshness_sec`, `context_stale_sec`, `backoff_base_sec`, `backoff_max_sec`).
- **Summary honesty.** `paper_assumptions.funding_payments` documents the hourly model, and the summary reports `latest_daily_return`, `broker.funding_total`, `broker.funding_fills`, and per-trade `funding`.

Regressions added to `test_hardening.py`: ordered quantiles for `n = 1, 2, 3, 20, 100`, funding cashflow with zero broker/core gap, day-rollover volatility refresh, backwards end-of-run exchange time, unsorted L2 rejection, and non-finite session parameters. `test_fault_injection.py` gains `drill_funding_boundary_zero_gap`, which proves the ledger gap stays zero across a funding boundary.

Verification: `python3 test_hardening.py` passed; `python3 test_fault_injection.py` passed all eight drills; `python3 run_all.py` passed all 11 suites.

---

## 38. Post-Audit Phase 4 — Adapters, Demo, CLI, and Solidity Guard

| Field | Value |
| :--- | :--- |
| Local time | 2026-11-28T08:20:00+0330 |
| UTC time | 2026-11-28T04:50:00Z |
| Checkpoint | `fix(adapters): correct timestamps, CLI validation, and guard contract` |

Findings and fixes:

- **Adapter clock advance.** `GuardedExchange.create_order` sent the fill at `ts + 0.1`, advancing `clock_high_water` by 100 ms and rejecting two orders issued 10 ms apart. It now sends `timestamp=ts`. Added `is_final_close` (defaulting to `reduce_only`) so a partial close can pass `counts_for_canary=False` while still requiring an explicit released mark.
- **Mock short slippage direction.** `_MockExchange.create_order` applied `1 + slippage` to both sides, making a short fill favorable. Shorts now fill at `expected_price * (1 - slippage_pct)`.
- **Pipeline demo look-ahead.** The protected replay fed `abs(r)` (today's return) into `on_snapshot` before trading that step. It now passes `abs(oos_returns[t - 1])`, and `None` on the first step. The comment now matches the 100 simulation loops.
- **Reference bot carry Canary semantics.** Daily carry accrual is now an opening-style fill (`is_close=False, counts_for_canary=False, raw_return=0.0`); the completed carry position reports its cumulative return once with `is_close=True, counts_for_canary=True`. Trend exit fees are charged on exit notional `t_not * (1 + gross_r)`.
- **CLI validation.** `cmd_eval` validates `--now` exactly like `cmd_init`. `cmd_eval`/`cmd_init` parse JSON with a `parse_constant` hook that rejects bare `NaN`/`Infinity`. `cmd_init` validates that the plan is an object with an object `config` and that each `--sleeve` is `id:equity` with finite equity.
- **Solidity guard.** `checkAndRecordTrade` rejects zero notional and future oracle timestamps (`InvalidInput`), which would otherwise underflow the lease comparison. Added `setOperator(address)` with a zero-address guard and `OperatorUpdated` event.

Regressions added to `test_hardening.py`: consecutive adapter orders 10 ms apart with adverse short slippage, partial close not counting for Canary, CLI rejection of non-finite `--now` and raw `NaN` JSON, and CLI rejection of malformed plan/sleeve input. Added `foundry.toml` and `test/ExAnteRiskGuard.t.sol`; `~/.foundry/bin/forge test` passes 15 tests (the `forge` on `PATH` is an unrelated tool, so the Foundry binary is invoked by absolute path).

Baseline note: removing the pipeline look-ahead leak changes the protected Honest Trend median from `$27,872` to `$64,578` (raw median stays `$134,729`). The Tail-Bomb remains blocked at `$10,000`; the Overfit Scalper remains in cold-start Canary at `$9,744`. `docs/03` Experiment 3 is updated in the Phase 5 documentation pass.

Verification: `python3 test_hardening.py` passed; `python3 run_all.py` passed all 11 suites; `~/.foundry/bin/forge test` passed 15/15.

---

## 39. Post-Audit Phase 5 — Documentation Reconciliation and Hygiene Gate

| Field | Value |
| :--- | :--- |
| Local time | 2026-11-28T08:40:00+0330 |
| UTC time | 2026-11-28T05:10:00Z |
| Checkpoint | `docs(audit): reconcile v0.2.2 behavior, Path A, and live v6 evidence` |

Findings and fixes:

- **v5 transcription errors.** `LIVE_AUDIT_REPORT.md` §9.5 and `docs/03` Experiment 15 said `60 / 4` audit events and `CAPPED_BY_S_PRICE`; the stored summary says 460 events and the entry `S_price` (22.18–22.22) is far above `min_s_price=10.0`, so the binding cap was `CAPPED_BY_S_STRUCT`.
- **Suite-count drift.** `README.md` said `10-Suite` while `run_all.py` runs 11.
- **Sidecar clock drift.** `docs/05` described the HTTP handler as passing `time.time()`; it passes the shared `LocalMonotonicClock`.
- **`v0.2.2` behavior.** Added a `1c` section to `docs/05` and expanded `docs/02` with the explicit close-release contract, full UUID order IDs, audit-first sidecar ordering with rollback, strict JSON plus socket timeout, forensics detail, and the X-Ray trim/zero-loss flag.
- **Paper-runner contract.** `docs/05` and `docs/02` now document hourly funding, the volatility refresh cadence, and the remaining funding limitations.
- **Pipeline baseline.** `docs/03` Experiment 3 records the corrected protected Honest Trend result (`$64,578`, p10 `$23,459`, max DD `28.3%`) and explains that the earlier `$27,872` came from feeding the current step's return into the snapshot.
- **Hygiene gate.** `test_hygiene.py` now also checks the suite count in `README.md`, validates `min <= median <= p95 <= max` for every non-empty stats block in `reports/live_paper_summary.json`, and flags raw run logs, caches, and dataset dumps that leak into `git status`. The new stats check immediately caught the stale v5 summary (`p95=22.18 < median=22.2` for `n=2`), which the fresh v6 run fixed.
- **Foundry.** Added `foundry.toml` and `test/ExAnteRiskGuard.t.sol` to the repository map; `out/` and `cache/` are git-ignored. The `forge` on `PATH` is an unrelated tool, so the Foundry binary is invoked as `~/.foundry/bin/forge`.

Verification: `python3 test_hygiene.py` passed; `python3 run_all.py` passed all 11 suites; `~/.foundry/bin/forge test` passed 15/15.

---

## 40. Post-Audit Phase 6 — Fresh Path A and Live v6 Evidence

| Field | Value |
| :--- | :--- |
| Local time | 2026-11-28T08:45:00+0330 |
| UTC time | 2026-11-28T05:15:00Z |
| Checkpoint | `docs(audit): reconcile v0.2.2 behavior, Path A, and live v6 evidence` |

Fresh public read-only runs after the `v0.2.2` freeze:

- **Dataset.** `python3 research/fetch_public_data.py --clean` fetched BTC/ETH/SOL daily candles (2,001 bars each, 2021-06-06 → 2026-11-27) and hourly funding (30,539 records per asset), with a SHA-256 manifest. Zero-volume pre-Hyperliquid backfill candles: BTC 630, ETH 630, SOL 636.
- **Path A.** `python3 research/strategy_research.py --clean` ran twice with identical `metrics_sha256 = cd5b40ca9f18dece796b9f90c9916028a1d34ab0fe9417a08467338deba8b9cc`. Trend IS: all 9 cells top-3-driven, blocked. Carry IS: 6 eligible cells (transcription corrected in §42; an earlier revision said four), 19.5%/5.0% selected, zero holdout trades, blocked for insufficient sample. Stage 5 through frozen `v0.2.2`: trend raw -13.88% vs protected -3.44% (max DD 31.3% → 12.8%), dual-sleeve trend +2.45% (5 trades), carry 0.00%. All chains valid, `clock_skew_rejects=0`, `recon_halts=0`; tampered copies detected at line 22 (trend) and line 60 (dual). Compact summary: `reports/path_a_summary.json` (21,454 bytes, no absolute paths).
- **Live v6.** `python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean` ran 901.174 s with 449 ticks, 455 audit events, 2 evaluations, 1 trade. Actions: 1 `RESIZE` (`CAPPED_BY_S_STRUCT`), 1 `ALLOW` (`REDUCE_ONLY_ALWAYS_ALLOWED`). Exit slippage `0.083387` bps (decision mid 59,961.5 → fill 59,962.0), recomputed independently from `ticks.jsonl` and `audit.jsonl`. Broker cash = core sleeve = `$9,996.79975983`, gap `0.0`. Forensics head `e772616087be0aa0…`, tampered copy detected at line 241. SHA-256: audit `1e65857030eab8f00…`, ticks `bc4f254e649dba55…`, summary `e721a9ea8f2e1b9a…`, state `8dcce7bf10d55945…`. Compact summary: `reports/live_paper_summary.json` (3,995 bytes).
- **Retention.** Raw `artifacts/live_latest/`, `research/data/*.json`, `research/results/*.jsonl`, `research/results/*_state.json`, and `__pycache__` were purged after verification. Tracked tree: 785,217 bytes across 38 files (under 1 MB).

Verification: `python3 run_all.py` passed all 11 suites; `python3 pipeline_demo.py` (Honest Trend raw `$134,729` / protected `$64,578`; Tail-Bomb blocked; Overfit cold-start Canary); `python3 test_invariants.py` 5,000 steps with zero violations; `python3 test_fault_injection.py` passed 8 drills; `python3 research/test_research.py` passed; `python3 test_hygiene.py` passed; `~/.foundry/bin/forge test` passed 15/15. CLI smoke: `xray --out` on `sample_trades.csv` and a negative-edge CSV (strict JSON with `"Infinity"`), `init --now 1234.5`, `eval --reduce-only` with `0.001` dust (`ALLOW 0.001`).

---

## 41. Post-Audit v0.2.3 Phase 1 — Core, Sidecar and Forensics Hardening

| Field | Value |
| :--- | :--- |
| Local time | 2026-11-28T10:05:00+0330 |
| UTC time | 2026-11-28T06:35:00Z |
| Checkpoint | `fix(core): harden return seeding, recon persistence, and forensics fill-1 canary for v0.2.3` |

Findings and fixes:

- **Non-atomic seed returns.** `RiskCore.observe_returns` applied each element of a batch before validating the next, so `[0.05, 0.08, NaN]` raised `ValueError` after already moving `sigma_fast`/`sigma_slow`. The batch is now validated into a finite list first and applied only if every element passes. `SidecarEngine.handle("/seed_returns", ...)` also restores the captured `pre_state` on rejection.
- **Partial mutation on every rejected mutating route.** `_reject` now accepts the route's `pre_state` and restores the core before auditing, so a mid-mutation `ValueError` cannot leave half-applied state. Fail-closed rejections (`/snapshot`, `/fill`, malformed bodies) persist the halt flag after the audit append.
- **Halt flag lost on restart.** `RiskCore.dump_state` now serializes `recon_mismatch`; `load_state` restores it, accepts legacy state without the field as `False`, and rejects non-boolean values. A malformed `/snapshot` or `/fill` therefore keeps the sidecar halted across a restart until a reconciled snapshot clears it.
- **Strict state JSON.** `RiskCore.load_state` passes a `parse_constant` hook that rejects bare `NaN`/`Infinity`/`-Infinity` tokens.
- **Reject-path I/O safety.** `_reject` returns a clean HTTP 500 JSON payload if the audit append or halt persist fails, keeps `recon_mismatch=True` in memory, and `do_POST` no longer lets `reject_malformed` crash the handler thread.
- **Forensics first-fill Canary.** `analyze_audit_log` initializes `last_canary[sid]=False` on `register_sleeve` and counts a fill as an entry when it flips a registered sleeve into Canary, including the very first fill after registration. Consecutive fills inside Canary do not double-count, and a sleeve already shown in Canary by an earlier `CANARY` evaluation is not falsely counted.

Regressions added to `test_hardening.py`: `test_seed_returns_is_atomic_and_sidecar_restores_pre_state`, `test_recon_mismatch_roundtrip_legacy_and_strict_state_json`, `test_malformed_snapshot_fill_persists_halt_across_restart`, `test_reject_malformed_audit_io_failure_returns_500`, `test_forensics_counts_first_fill_canary_entry`, `test_forensics_does_not_count_preexisting_canary_fill`.

Verification: `python3 test_hardening.py`, `python3 test_invariants.py` (5,000 steps, zero violations), `python3 test_fault_injection.py` (8 drills), and `python3 run_all.py` (11 suites) all passed. Core re-frozen as `v0.2.3`.

---

## 42. Post-Audit v0.2.3 Phases 2–5 — Paper Runner, Research, CLI, Fresh Evidence

| Field | Value |
| :--- | :--- |
| Local time | 2026-11-28T12:50:00+0330 |
| UTC time | 2026-11-28T09:20:00Z |
| Checkpoint | `fix(paper)…`, `fix(research,cli,bot)…`, `docs(audit): record v0.2.3 freeze, post-audit fixes, Path A, and live v7 evidence` |

Findings and fixes:

- **Paper volatility replay.** `_observe_market_volatility` returned `self.latest_daily_return`, so after one rollover or shock every 2-second tick re-sent the same return into `/snapshot` and collapsed `sigma_fast`/`sigma_slow` onto it. It now returns only a fresh `candidate`. Peak-only shock tracking became symmetric (`intraday_peak_mid` and `intraday_trough_mid`), and the threshold uses un-stressed `max(sigma_fast, sigma_slow, vol_floor)` instead of `sigma_eff`, which had been inflated by up to `3x` during stress.
- **Partial-exit Canary return.** A multi-slice exit reported only the final slice's `raw_return`. The final `/fill` now reports `(prior gross PnL + slice gross - initial fee - all exit fees + funding) / initial_notional`; non-final slices report `0.0`.
- **Funding atomicity.** `_apply_hourly_funding` mutated the broker before `/fill`; the order is reversed, so a rejected fill leaves `broker.cash`, `funding_total`, and `position.funding_cashflow` untouched. Added `drill_funding_fill_failure_preserves_broker_ledger`.
- **Strict client JSON and summary detail.** `HyperliquidPublicClient._post` rejects bare `NaN`/`Infinity` via the shared `json_utils.reject_nonfinite_constant`; `summary["risk"]` now includes `canary_fill_entries`.
- **Path A Stage 5 zero-return decay.** `asset_returns[max(0, index - 1)]` fed a synthetic `0.0` on OOS days 0 and 1. `_prior_completed_returns` now aligns each bar with the last completed close-to-close return (last IS return for day 0, `oos[0]/is[-1]-1` for day 1), `_snapshot` omits `asset_daily_returns` when the value is `None`, and negative replay equity raises `RuntimeError` instead of being clamped to zero. Module docstring updated to `v0.2.3`.
- **Reference bot short exit fee.** `exit_notional = t_not * (1 + gross_r)` was long-only; `_trend_exit_accounting` now uses `t_not * price / t_entry` and reports entry fee, exit fee, and net return explicitly.
- **CLI plan booleans.** `cmd_init` requires real `bool` values for `deploy` and `start_in_canary`; `"false"` and `1` are rejected before the deploy refusal.
- **Transcription corrections.** Earlier entries in this log said "four carry cells" and "audit events = 60"; the correct values are six eligible carry cells and 460 audit events in the v5 session. Both are corrected in place above with a pointer to this section.
- **Hygiene gate.** `test_hygiene.py` now validates `reports/path_a_summary.json` (required keys, SHA-256 length, `eligible_counts` matching the grid) and rejects the stale docs/05 claim that the paper runner does not model funding.

Fresh evidence after the `v0.2.3` freeze:

- **Path A.** `python3 research/fetch_public_data.py --clean` fetched BTC/ETH/SOL daily candles (2,001 bars, 2021-06-06 → 2026-11-27) and 30,543 hourly funding records per asset (common window 2023-05-12 → 2026-11-28); 630/630/636 zero-volume backfill candles disclosed; complete funding days 1,266 per coin. `python3 research/strategy_research.py --clean` ran twice with identical `metrics_sha256 = cd5b40ca9f18dece796b9f90c9916028a1d34ab0fe9417a08467338deba8b9cc`. Trend: 0 of 9 cells eligible, holdout 9 trades at -13.88%, `DANGEROUS`, t=-0.38 vs noise bar 3.40, blocked. Carry: 6 of 9 cells eligible, 19.5%/5.0% selected, 0 holdout trades, `BLOCKED_INSUFFICIENT_HOLDOUT_SAMPLE`. Stage 5: trend raw -13.88% vs protected -3.44% (max DD 31.3% → 12.8%); dual-sleeve trend +2.45% (5 trades), carry 0.00%. Chains valid (`a434cf97…`, `1a04db04…`), `clock_skew_rejects=0`, `recon_halts=0`; tampered copies detected at lines 21 and 59. The corrected volatility path gives seeded `sigma_fast` 0.009972, old path 0.007693, corrected path 0.029205; realized PnL is unchanged because the first trend entry is on OOS day 17. Compact summary: `reports/path_a_summary.json` (23,442 bytes, no absolute paths).
- **Live v7.** `python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean` ran 900.08 s (12:28:12 → 12:43:12 local), 450 ticks / 450 valid books, 456 audit events, 2 evaluations (`s_struct_on_decisions.n = 2`), 1 trade. Actions: 1 `RESIZE` (`CAPPED_BY_S_STRUCT`), 1 `ALLOW` (`REDUCE_ONLY_ALWAYS_ALLOWED`). `sigma_eff` 0.0300 at all 450 ticks with `latest_daily_return = null` (no per-tick replay). Spread median 0.167815 bps (max 1.67774); book latency median 412 ms (max 795); context latency median 904 ms (max 1,272); context age median 4.51 s (max 9.93); max inter-tick gap 3.29 s. Trade: long 59,609.0 → 59,591.0 VWAP, `MAX_HOLD` after 123.8 s, net -$3.9055, entry/exit `levels_consumed=1`, exit slippage 0.083905 bps (recomputed from `exit_fills` and the audit `/fill` record, whose sell-side sign is -0.083905). Broker cash = core sleeve = $9,996.09454948, gap 0.0. Forensics head `e894293086ff010e…`, tampered copy detected at line 234, `clock_skew_rejects=0`, `canary_fill_entries=0`. SHA-256: audit `a888a4bacf469f87…`, ticks `31433742eafea723…`, summary `4513c93db7d25ad3…`, state `9be6098416723b0b…`. Compact summary: `reports/live_paper_summary.json` (4,902 bytes). Raw `artifacts/live_latest/` files purged after verification.
- **Retention.** Raw `research/data/*.json`, `research/results/*.jsonl`, `research/results/*_state.json`, `artifacts/live_latest/`, and `__pycache__` were purged after verification.

Verification: `python3 run_all.py` passed all 11 suites; `python3 pipeline_demo.py` unchanged (Honest Trend raw `$134,729` / protected `$64,578`; Tail-Bomb blocked; Overfit cold-start Canary at `$9,744`); `python3 test_invariants.py` 5,000 steps with zero violations; `python3 test_fault_injection.py` passed 9 drills; `python3 research/test_research.py` passed; `python3 test_hygiene.py` passed; `~/.foundry/bin/forge test` passed 15/15.

---

## 43. Post-Audit v0.2.4 Remediation, Core Freeze, Path A and Live v8

| Field | Value |
| :--- | :--- |
| Local time | 2026-11-28T17:10:00+0330 |
| UTC time | 2026-11-28T13:40:00Z |
| Checkpoint | `fix(core): harden runtime rollback, fault halts, and risk boundaries for v0.2.4`; `fix(contract): isolate reduce-only exposure and timelock vault sweeps`; `fix(research,paper,bot): remove OOS plan leakage and harden live session boundaries`; `fix(cli,adapter): persist fail-closed state and reconcile ambiguous fills`; `docs(audit): record v0.2.4 freeze, post-audit fixes, Path A, and live v8 evidence` |

Findings and fixes:

- **Runtime rollback destroyed live state.** `SidecarEngine._commit` and `_reject` restored `dump_state()`, which intentionally omits `positions`, `in_flight`, `last_snapshot_ts`, and `market_stress_mult`. Any rejected `/cancel`, `/config`, `/capital_flow`, `/register_sleeve`, or `/seed_returns` therefore wiped open positions and reservations and reset the lease. Added `RiskCore.snapshot_runtime_state()` / `restore_runtime_state()`; disk `dump_state` / `load_state` remain fail-closed for cold restarts.
- **HTTP clock race.** `engine.clock()` was read outside `self.lock`, so concurrent `ThreadingHTTPServer` requests could be timestamped out of lock order and trip `CLOCK_SKEW_DETECTED`. `handle()` now reads the clock inside the lock when `now is None`; `do_GET` / `do_POST` pass `now=None`.
- **Transient drift cleared sticky halts.** `on_snapshot` overwrote `recon_mismatch` unconditionally. Added persisted `fault_halted` / `fault_reason`, `mark_fault`, and `acknowledge_fault`. A valid snapshot may clear reconciliation drift but never the fault halt; non-reduce-only intents return `FAULT_HALT_OPERATOR_RESET_REQUIRED`; `reduce_only` remains always allowed. Added audited `POST /acknowledge_fault` with a mandatory reason.
- **Look-through root double-prefix.** `risk_roots=("root:ETH",)` became `root:root:ETH`. Roots containing `:` are now used verbatim; bare names are prefixed once.
- **Permanent Canary trap at high floors.** The floor-breach buffer was `0.02 * max(equity, 1.0)`, which could exceed the remaining cushion near `initial_floor_ratio = 0.98`. It is now `min(0.02 * equity, 0.25 * (1 - initial_floor_ratio) * equity)`.
- **Zero-division and stressed slippage brake.** `_available_price_notional` guards `alpha * sig > 0`. The Reality-Gap brake uses un-stressed `max(sigma_fast, sigma_slow, vol_floor)` instead of `sigma_eff`, so market stress cannot make the brake more permissive.
- **Pending config activation ordering.** `request_config_update` activates a matured pending config before deciding whether a new request loosens or tightens.
- **Forensics/X-Ray boundary.** `forensics.py` exits `1` on an invalid chain and `0` on a valid chain. X-Ray caps `safe_left_f <= 0.15` when no losing trades were observed.
- **Solidity blueprint.** `reduceOnly` runs before venue approval and oracle freshness checks, requires a recorded position, and reduces only that `(venue, asset, side)` registry entry. Dollar-vol and hedged residual use ceiling division. `recordVaultSweep` was replaced by timelocked `requestVaultSweep` / `executeVaultSweep` with a zero-floor rejection. Foundry: 22/22 tests pass.
- **Path A OOS→OOS leakage.** Stage 4 derived `DeploymentPlan` from holdout returns and Stage 5 reused that config on the same holdout window. The plan is now derived strictly from in-sample returns with `num_trials = M`; the holdout X-Ray is a diagnostic only. A diagnostic cell that failed IS gates is never marked deployable, even if its IS X-Ray looks benign.
- **Same-day exit+enter and trailing volatility.** `_replay` emits a fresh snapshot after an exit settles and before a same-day entry, skips entries on non-positive sleeve equity, and seeds `_stress_proxy` with trailing in-sample history.
- **Reference bot carry accounting.** Carry entry and exit pay taker fees, the closing fill reports cumulative net return, and `BTC_CARRY` carries `risk_roots=("BTC",)` so cross-sleeve structural overlap is enforced.
- **Paper runner boundaries.** The sidecar shares the session `LocalMonotonicClock`. Stale context expires pending entries and blocks new entry evaluation while reduce-only exits proceed. Entry evaluation is skipped on non-positive sleeve equity. `_close_at_end` retries transient book-fetch errors across three attempts, books crossed funding first, records frozen-book age, preserves a pending exit's `decision_mid`, and clears stale error state on success.
- **CLI fail-closed persistence.** `cli.py forensics` exits non-zero on an invalid chain. `cmd_eval` persists `core.dump_state()` atomically before exiting when `on_snapshot` raises. `cmd_init` sets `clock_high_water = now` when starting in Canary. Snapshot timestamps must be finite and not later than `--now`.
- **Adapter transport ambiguity.** A definite venue rejection releases the in-flight reservation. An ambiguous `TimeoutError` / `ConnectionError` keeps it and sets a sticky fault halt for reconciliation. A post-fill `on_fill` failure also marks a sticky fault and surfaces a reconciliation error. `horizon_days` and `risk_roots` are forwarded through snapshots and intents; `LocalMonotonicClock` is the default.
- **Hygiene gate.** `test_hygiene.py` now requires the `v0.2.4` notes and `/acknowledge_fault` in docs/05, `v0.2.4` in README, and IS-derived `plan_source` plus both X-Ray diagnostic blocks in `reports/path_a_summary.json`.

Fresh evidence after the `v0.2.4` freeze:

- **Path A.** Fresh public snapshot: 2,001 daily candles per coin (2021-06-06 → 2026-11-27) and 30,548 hourly funding records per coin (common window 2023-05-12 → 2026-11-28); 630/630/636 zero-volume backfill candles disclosed; 1,266 complete funding days per coin. `python3 research/strategy_research.py --clean` ran twice with identical `metrics_sha256 = 58cec047a96cb5daca321808311b0977cb48ba9d6c5d8424c0a8dc6ca51dfa70`. Trend: 0 of 9 cells eligible, holdout 9 trades at -13.88%, `DANGEROUS`; the IS plan is `CAUTION` but `deploy=false` because the cell failed IS gates. Carry: 6 of 9 cells eligible, 19.5%/5.0% selected, IS plan `DEPLOY_COLD_START_CANARY`, 0 holdout trades, Stage 5 `NO_OOS_TRADES`. Stage 5: trend raw -13.88% vs protected -3.41% (max DD 31.3% → 12.8%); dual-sleeve trend +0.59% (5 trades), carry 0.00%, max DD 2.4%. Chains valid (`62306f1b…`, `9c397646…`), `clock_skew_rejects=0`, `recon_halts=0`; tampered copies detected with exit code 1. Compact summary: `reports/path_a_summary.json` (25,275 bytes, no absolute paths).
- **Live v8.** `python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/live_latest --clean` ran 900.611 s (16:52:49 → 17:07:50 local), 451 ticks / 451 valid books, 474 audit events, 10 evaluations (`s_struct_on_decisions.n = 10`), 5 trades. Actions: 5 `RESIZE` (`CAPPED_BY_S_STRUCT`), 5 `ALLOW` (`REDUCE_ONLY_ALWAYS_ALLOWED`). `sigma_eff` 0.0300 at all 450 observations with `latest_daily_return = null`. Spread median 0.168955 bps (max 2.533591); book latency median 399 ms (max 1,105); context latency median 909 ms (max 1,084); context age median 4.69 s (max 10.05); max inter-tick gap 3.357 s. Trades: 4 `MAX_HOLD`, 1 `MOMENTUM_FLIP`, 1 `END_OF_RUN` close; 1 win; gross +$4.92, fees $14.99, net -$10.08. Exit slippage 0.084470, 0.084395, 0.084352, 0.084454, 0.084537 bps, each recomputed independently from `decision_mid` and `fill_price` in both ticks and audit. Broker cash = core sleeve = $9,989.9230229, gap 0.0. Forensics head `df7a94863af4…`, tampered copy detected at line 159, `clock_skew_rejects=0`, `canary_fill_entries=0`. SHA-256: audit `4f2d707198adc77d…`, ticks `01b7f6fa9f1fe36a…`, summary `b3f747ed63d39d45…`, state `097ac26f093a6b83…`. Compact summary: `reports/live_paper_summary.json` (9,416 bytes). Raw `artifacts/live_latest/` files purged after verification.
- **Retention.** Raw `research/data/*.json`, `research/results/*.jsonl`, `research/results/*_state.json`, `artifacts/live_latest/`, and `__pycache__` were purged after verification.

Verification: `python3 run_all.py` passed all 11 suites; `python3 pipeline_demo.py` produced Honest Trend raw `$134,729` / protected `$64,578`, Tail-Bomb blocked, Overfit cold-start Canary at `$9,744`; `python3 test_invariants.py` 5,000 steps with zero violations; `python3 test_fault_injection.py` passed 9 drills; `python3 research/test_research.py` passed; `python3 test_hygiene.py` passed; `~/.foundry/bin/forge test` passed 22/22.
