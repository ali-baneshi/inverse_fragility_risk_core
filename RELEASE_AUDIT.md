# Pre-release issue and verification record

This is a working evidence map, not a release certification. “Fixed” describes
the current implementation; the named tests are the closest verified automated
checks, not necessarily a recorded failing-before reproduction. Where an
individual branch lacks a focused regression, it is called out explicitly.
The verification and live-soak evidence below concerns this working tree; it is
not an external audit or a guarantee of live-trading performance.

## Repository map

| Previous location | Current location |
| --- | --- |
| Root Python runtime modules (`risk_core.py`, `sidecar.py`, `cli.py`, `forensics.py`, `hyperliquid_paper.py`, `market_stress.py`, `xray.py` and helpers) | `inverse_fragility/` |
| Root Python test modules | `tests/` |
| Root adapter, demos, bot and sample CSV | `examples/` |
| Root Solidity source, `test/` and `foundry.toml` | `contracts/src/`, `contracts/test/`, `contracts/foundry.toml` |
| Offline research, documentation and compact reports | `research/`, `docs/`, `reports/` |

Run the root `run_all.py` from any working directory, or invoke the package
with `python3 -m inverse_fragility.cli`, `python3 -m inverse_fragility.sidecar`,
`python3 -m inverse_fragility.forensics` and
`python3 -m inverse_fragility.hyperliquid_paper`. The editable installation
also exposes the four `inverse-fragility*` console commands.

## Risk core and stress

| Finding | Status | Implementation | Regression evidence |
| --- | --- | --- | --- |
| Multi-leg floating-point close reconciliation | Fixed | `inverse_fragility/risk_core.py` | `tests/test_core_release_regressions.py::test_closes_reconcile_tolerated_leg_rounding`, `test_close_accepts_representational_release_overshoot` |
| Entry-fill asset canonicalization | Fixed | `inverse_fragility/risk_core.py` | `tests/test_core_release_regressions.py::test_synthetic_entry_does_not_block_identified_close` evaluates `btc` and fills `BTC` |
| Close-replay asset aliases | Fixed | `inverse_fragility/risk_core.py` | `tests/test_close_replay.py::test_asset_case_alias_retry_survives_restart`, `test_legacy_raw_asset_digest_keeps_exact_retry`; old raw lowercase digests still require their original spelling for a safe retry. |
| Synthetic entry blocking identified close | Fixed | `inverse_fragility/risk_core.py` | `test_synthetic_entry_does_not_block_identified_close` also checks checkpoint recovery |
| Floor-deficit recovery and cash-flow gaming | Fixed | `inverse_fragility/risk_core.py` | `test_underwater_deposit_and_withdrawal_round_trip`, `test_recovery_tracks_deposits_after_intervening_profit`, `test_withdrawal_redeposit_restores_floor_after_intervening_loss` in `tests/test_core_release_regressions.py` |
| Cash-flow retry after clock advances | Fixed | `inverse_fragility/risk_core.py` | `tests/test_core_release_regressions.py::test_cashflow_retry_precedes_clock_check` |
| Canary breach buffer | Fixed | `inverse_fragility/risk_core.py` | `tests/test_core_release_regressions.py::test_canary_breach_buffer_respects_unlock_floor` |
| Pending configuration during drift or fault | Fixed | `inverse_fragility/risk_core.py` | `tests/test_core_release_regressions.py::test_pending_config_does_not_activate_on_drift_or_fault` |
| Stress rounding and huge integer overflow | Fixed | `inverse_fragility/market_stress.py` | `tests/test_core_release_regressions.py::test_stress_bound_and_overflow` |

## Sidecar, forensics, CLI, adapter

| Finding | Status | Implementation | Regression evidence |
| --- | --- | --- | --- |
| Empty-body HTTP framing and missing state fields | Fixed | `inverse_fragility/sidecar.py` | `tests/test_release_interfaces.py::test_empty_body_config_and_missing_accounting_fields` |
| Unknown top-level keys | Fixed | `inverse_fragility/sidecar.py` | `tests/test_release_interfaces.py::test_unknown_fields_and_disabled_audit_are_visible`; HTTP loopback drill below |
| Audit-disabled readiness | Fixed | `inverse_fragility/sidecar.py` | `test_unknown_fields_and_disabled_audit_are_visible` |
| Reservation growth | Fixed | `inverse_fragility/risk_core.py` | `tests/test_core_release_regressions.py::test_reservation_limit_preserves_existing_orders_and_allows_exit` |
| Fault timestamp and strict lowercase SHA-256 | Fixed | `inverse_fragility/sidecar.py`, `inverse_fragility/forensics.py` | `tests/test_release_interfaces.py::test_strict_hash_and_fault_timestamp` |
| Saturated 503 socket handling | Fixed | `inverse_fragility/sidecar.py` | `tests/test_release_interfaces.py::test_saturated_503_write_error_does_not_escape_acceptor` |
| Snapshot malformed and transport errors | Fixed | `inverse_fragility/sidecar.py`, `examples/adapter_example.py` | `tests/test_sidecar_loopback.py::test_accounting_framing_is_audited_after_authentication`, `tests/test_release_interfaces.py::test_snapshot_fetch_timeout_does_not_fault_and_string_roots_rejected` |
| Bearer-token exposure | Fixed | `inverse_fragility/sidecar.py`, `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md` | `tests/test_hardening.py::test_sidecar_auth_role_separation_and_unauth_dos_immunity`; environment-variable practice is documented. |
| Empty audit | Fixed | `inverse_fragility/forensics.py` | `tests/test_forensics_metrics.py::test_empty_is_not_verified_but_genesis_is_accepted`; library genesis state and CLI verdict intentionally differ. |
| No-op config count, mid-life Canary inference, head state hash | Fixed | `inverse_fragility/forensics.py` | `tests/test_release_interfaces.py::test_config_noop_not_counted`, `test_strict_hash_and_fault_timestamp`; `tests/test_hardening.py::test_forensics_does_not_count_preexisting_canary_fill` |
| CLI validation and persisted failure | Fixed | `inverse_fragility/cli.py` | `tests/test_release_interfaces.py::test_cli_invalid_snapshot_faults_persisted_state`, `tests/test_cli_init_safety.py::test_cli_rejects_duplicate_snapshot_keys_and_faults` |
| String risk roots and transient fetch | Fixed | `examples/adapter_example.py` | `tests/test_release_interfaces.py::test_snapshot_fetch_timeout_does_not_fault_and_string_roots_rejected` |
| Adapter expected price and quantity | Fixed | `examples/adapter_example.py` | `tests/test_hardening.py::test_adapter_rejects_invalid_expected_price_without_reservation`, `tests/test_release_interfaces.py::test_adapter_invalid_computed_quantity_cancels_reservation` |
| Adapter fill-asset canonicalization | Fixed | `examples/adapter_example.py` | `tests/test_release_interfaces.py::test_adapter_accepts_case_alias_in_confirmed_fill` |

## Public-data paper runner

| Finding | Status | Implementation | Regression evidence |
| --- | --- | --- | --- |
| Degraded shutdown close retries | Fixed | `inverse_fragility/hyperliquid_paper.py` | `tests/test_paper_release_regressions.py::test_degraded_shutdown_retries_before_latching_fault` |
| Funding boundary uses exchange time and guards skew | Fixed | `inverse_fragility/hyperliquid_paper.py` | `test_funding_boundary_uses_exchange_time`, `test_funding_rejects_local_hour_ahead_of_exchange_with_exposure` in `tests/test_paper_release_regressions.py` |
| Closed daily candle window and skew | Fixed | `inverse_fragility/hyperliquid_paper.py` | `test_seed_request_covers_closed_days_at_midday`, `test_seed_request_rejects_fewer_than_requested_closed_days`; `tests/test_paper_candle_integrity.py::test_midnight_clock_skew_accepts_unambiguous_closed_history`, `test_future_day_and_malformed_member_fail_closed`. The two-second-ahead case failed before the five-second closure watermark. |
| Approval cancellation and invalid clock | Fixed | `inverse_fragility/hyperliquid_paper.py` | `tests/test_paper_release_regressions.py::test_quantization_error_cancels_reservation`, `test_invalid_clock_cancels_entry_without_invalid_timestamp` |
| Benign expiry around durable execution evidence | Fixed | `inverse_fragility/hyperliquid_paper.py` | `tests/test_paper_feed_health.py::test_entry_does_not_use_book_aged_during_approval`, `test_entry_does_not_use_context_aged_during_approval`, `test_entry_does_not_cross_a_funding_boundary_during_approval` |
| Bounded in-memory summaries | Fixed | `inverse_fragility/hyperliquid_paper.py` | `tests/test_paper_release_regressions.py::test_stats_memory_does_not_scale_with_sample_count`, `test_session_history_is_disk_backed`; exact quantiles use disk-backed history, so disk use grows with samples. |
| Retry-After, null mid, synthetic clock, funding mark | Fixed | `inverse_fragility/hyperliquid_paper.py` | `tests/test_paper_rate_limit.py::test_invalid_retry_after_recovers_after_conservative_cooldown`; `tests/test_paper_release_regressions.py::test_null_context_mid_uses_mark_price`, `test_first_shock_is_detected_before_synthetic_hour_one`; `tests/test_paper_funding_guard.py::test_fresh_context_at_boundary_is_accepted` |

## X-Ray, replay, research, contracts

| Finding | Status | Implementation | Regression evidence |
| --- | --- | --- | --- |
| X-Ray moments, zero variance, Sharpe variance, DSR message and small-M maximum | Fixed | `inverse_fragility/xray.py` | `tests/test_release_research.py::test_standardized_moments_satisfy_pearson_inequality`, `test_constant_positive_returns_have_nonzero_deflated_probability`, `test_overfit_diagnostics_only_report_failed_comparisons`, `test_expected_maximum_for_two_normals` |
| Daily volatility units and deployment block | Fixed | `examples/pipeline_demo.py`, `inverse_fragility/cli.py` | `tests/test_release_research.py::test_daily_volatility_and_blocking_flags`, `test_deployment_requires_holding_period`, `test_cli_missing_holding_period_is_diagnostic_only` |
| Fixed forward bootstrap horizon | Fixed | `inverse_fragility/xray.py` | `tests/test_release_research.py::test_default_bootstrap_horizon_does_not_track_sample_length`; `tests/test_hardening.py::test_xray_block_bootstrap_small_kelly_and_safe_plan` |
| Carry Canary lifecycle | Fixed | `examples/reference_bot.py`, `research/strategy_research.py` | `tests/test_hardening.py::test_reference_bot_carry_exit_does_not_double_step_canary`, `tests/test_release_research.py::test_terminal_carry_includes_last_day_funding` |
| Vault producer sequencing, rejection and wealth accounting | Fixed | `research/strategy_research.py` | `tests/test_release_research.py::test_profitable_vault_sweep_preserves_total_wealth`, `test_vaulted_wealth_counts_in_equity` |
| First-bar drawdown and vaulted wealth baseline | Fixed | `research/strategy_research.py` | `tests/test_release_research.py::test_drawdown_includes_first_bar_and_vaulted_capital`; a first-bar loss formerly understated drawdown by using the first marked value as the initial peak. |
| Funding day completeness and duplicate UTC hours | Fixed | `research/fetch_public_data.py`, `research/strategy_research.py` | `tests/test_release_research.py::test_daily_funding_requires_distinct_utc_hour_buckets` rejects duplicate-hour records, marks a 23-hour day incomplete, and tests distinct next-day attribution. |
| Missing funding while carry is open | Fixed | `research/strategy_research.py` | `tests/test_release_research.py::test_carry_generation_rejects_incomplete_funding_while_exposed`, `test_carry_replay_rejects_incomplete_funding_while_exposed`; both raise instead of booking zero or inventing a hindsight exit. |
| Day-zero observation and planned config | Fixed | `research/strategy_research.py` | `research/test_research.py::test_day0_stress_proxy_has_no_lookahead`, `test_dual_sleeve_uses_explicit_config` |
| Terminal close, funding and rejected exits | Fixed | `research/strategy_research.py` | `tests/test_release_research.py::test_terminal_close_uses_close_price_and_full_trade_pnl`, `test_terminal_carry_includes_last_day_funding`, `test_replay_fails_loudly_when_exit_evaluation_is_rejected` |
| Parameter corners, sibling sample count and bulkhead explanation | Fixed | `research/strategy_research.py` | `tests/test_release_research.py::test_stage3_never_probes_inverted_corner_parameters`, `test_stage3_rejects_single_trade_sibling_transfer`; `research/test_research.py::test_research_summary_selection_counts_match_grids` |
| Dataset validation before replace and manifest verification | Fixed | `research/fetch_public_data.py`, `research/strategy_research.py` | `tests/test_release_research.py::test_invalid_fetched_dataset_does_not_replace_its_previous_file`, `test_empty_snapshot_manifest_is_rejected`; `research/test_research.py::test_full_harness_on_synthetic_fixture` |
| OOS funding leakage | Fixed | `research/strategy_research.py`, `research/test_research.py`, `tests/test_release_research.py` | `test_stage4_plan_ignores_out_of_sample_returns` perturbs OOS prices and funding; `test_stage3_does_not_read_out_of_sample_funding` covers incomplete OOS funding during IS selection. |
| Dynamic contract exposure repricing | Fixed | `contracts/src/ExAnteRiskGuard.sol` | `contracts/test/ExAnteRiskGuard.t.sol::testOpenExposureRepricedOnSigmaSpike`, `testOpenExposureRepricedOnVolFloorIncrease`, `testEveryOpenAssetNeedsFreshMarkForEntry` |
| Oracle age overflow | Fixed | `contracts/src/ExAnteRiskGuard.sol` | `contracts/test/ExAnteRiskGuard.t.sol::testMaximumOracleAgeDoesNotOverflow` |
| Contract floor, zero asset, and portfolio structure | Fixed | `contracts/src/ExAnteRiskGuard.sol` | `testVaultFloorRoundsUp`, `testConstructorRejectsZeroFloor`, `testZeroAssetRejected`, `testExistingVenueBreachBlocksNewExposure` in `contracts/test/ExAnteRiskGuard.t.sol` |

## Deterministic evidence

- `python3 -m unittest -v tests.test_paper_release_regressions tests.test_paper_funding_guard tests.test_paper_feed_health tests.test_paper_close_outcome`: 78 tests passed, including exchange-versus-local timestamp skew and degraded-feed shutdown retry.
- `python3 -m unittest -v tests.test_release_interfaces tests.test_sidecar_loopback tests.test_sidecar_io_integrity tests.test_forensics_metrics`: 31 tests passed.
- `python3 -m unittest -v tests.test_release_interfaces tests.test_release_research` and the same command with `python3 -O`: 24 tests passed in each run after the added focused regressions. `ruff check tests/test_release_interfaces.py tests/test_release_research.py` passed.
- `python3 -m unittest -v tests.test_release_research tests.test_paper_release_regressions` and the same command with `python3 -O`: 31 tests passed in each run after adding low-clock, exit-rejection, corner and sibling-count regressions. Ruff passed for both test files.
- `python3 -c 'from tests.test_invariants import run_invariant_fuzzer; [run_invariant_fuzzer(steps=12000, seed=seed) for seed in (1,2,3)]'`: the same calls passed 36,000 adversarial steps. Seed 4 completed 12,000 steps without an invariant violation but failed its end-of-run coverage requirement because random sampling did not hit structural binding; the deterministic `_check_binding_paths` separately checks that path.
- A temporary synthetic-return CLI drill ran `xray --holding-period-days 1 --out`, `init --plan`, and `eval`; the plan was deployable and evaluation returned `ALLOW`. The resulting reservation was canceled through an audited sidecar and `cli forensics` returned `VERIFIED` with the head state hash. CLI evaluation itself does not generate an audit log.
- A real loopback HTTP drill checked unauthorized and wrong-role rejection, audited ready health, empty-body configuration, unknown-key rejection, a deposit and vault sweep, an empty accounting snapshot causing a fault, acknowledgement and re-snapshot, zero remaining reservations, and forensic verification. Modifying the first audit event caused `TAMPERED` with exit status 1.
- `~/.foundry/bin/forge test --root contracts`: 61 passed, 0 failed, 0 skipped. On the audited machine, the first program named `forge` on `PATH` is unrelated to Foundry.
- An independent seeded capital-flow check completed 29,233 of 30,000 generated paths after discarding paths whose accumulated deposits could not be withdrawn without overdrawing. Each path interleaved 15 public capital-flow and realized-cashflow events, occasional checkpoint/reload, and restoration of zero net external flow. None reduced the original 80-unit floor or produced an unloadable final checkpoint. A second seeded check completed 28,807 paths while also varying unrealized marks and authoritative snapshots; it found no floor reduction or unloadable checkpoint. These sampled checks do not prove the property for all possible sequences.

The first sampled check can be reproduced from the repository root:

```sh
python3 - <<'PY'
import random
from inverse_fragility.risk_core import RiskCore

generator = random.Random(739)
completed = 0
for trial in range(30000):
    core = RiskCore()
    core.register_sleeve('A', 100.0)
    core.on_snapshot(1.0, 100.0, [])
    net = 0.0
    flow_sequence = pnl_sequence = 0
    timestamp = 1.0
    for step in range(15):
        equity = core.sleeves['A'].equity
        timestamp += 1
        if generator.random() < 0.55:
            amount = generator.uniform(-min(equity * 0.8, 80), 100)
            flow_sequence += 1
            net += amount
            core.record_capital_flow('A', amount, False, 'bank', flow_sequence, timestamp)
        else:
            amount = generator.uniform(-min(equity * 0.6, 60), 80)
            pnl_sequence += 1
            core.on_fill(None, 'A', amount, 0, timestamp, is_close=False,
                         counts_for_canary=False, cashflow_producer='pnl',
                         cashflow_sequence=pnl_sequence)
        if generator.random() < 0.1:
            core = RiskCore.load_state(core.dump_state())
    if net > core.sleeves['A'].equity:
        continue
    flow_sequence += 1
    core.record_capital_flow('A', -net, False, 'bank', flow_sequence, timestamp + 1)
    completed += 1
    if core.sleeves['A'].floor < 80.0 - 1e-7:
        raise AssertionError(f'floor reduced on trial {trial}')
    RiskCore.load_state(core.dump_state())
print(f'PASS {completed} completed paths')
PY
```

## Continuous public-data soak

The final-code public Hyperliquid paper session ran on 2026-12-01 from
09:56:02.809871 to 10:27:02.990737 UTC, for 1,860.181 seconds (monitor wall
time 1,861.865 seconds). It exited 0 after 930 ticks, eight completed paper
trades, 981 audit events and 1,087 successful HTTP requests, with no retries,
reported request failures, rejected requests, faults, or broker-ledger gap.
Book latency was 337.744 ms minimum, 406.0775 ms median, 602.04155 ms p95,
and 823.127 ms maximum. Of 126 monitor samples, no observed state was faulted,
over the reservation limit, or inconsistent with the checked floor invariants.
Initialized/peak/last sampled RSS was 36,596 / 37,404 / 37,404 KiB; the
monitor's first 24 KiB reading preceded initialization. This observation is
not a proof of constant memory under every workload.

Forensics returned `VERIFIED`, and independent checks matched both the audit
head to the checkpoint and the audit head-state hash to the canonical state
digest `22f2f5eeb934480881df2ae9ff3537c1efe3e7ba7bc22e67e9c62482c8db35ef`.
The final state was flat with zero in-flight reservations and no fault. The
audit hash chain is unkeyed and unanchored; verification does not establish
authenticity against an attacker who can rewrite all artifacts. The UTC hour
boundary was crossed flat; deterministic regression tests cover exchange/local
skew and exposed-boundary behavior. The ignored run artifacts are under
`artifacts/soak_release_final_v2/`.

An earlier pre-final-code live run crossed 10:00 UTC while exposed and correctly
latched `FUNDING_SETTLEMENT_UNRESOLVED`: it exited 1 after 1,856.603 paper
seconds with one open position and zero reservations. Its chain and checkpoint
binding verified, but it is not counted as the clean release soak. Separately,
midnight-candle review found a local-clock-ahead regression; the new test failed
before the five-second closure watermark and passed afterward. The final soak
started after that runtime correction.

Each fetched dataset is validated before its own replacement, but a refresh
updates several files sequentially. If a later fetch or validation fails after
an earlier file was replaced, the previous manifest can disagree with the
partly refreshed dataset. `verify_snapshot()` detects the mismatch and refuses
research use; the previous complete snapshot is not transactionally preserved.

Research groups funding records by their recorded timestamp into the half-open
UTC day `[00:00, next 00:00)`, accepting at most one record in each UTC hour
and treating only all 24 distinct hours as a complete day. The replay models
positions at daily resolution and assumes this timestamp mapping; whether an
entry exactly at a settlement timestamp earns that payment is not established
by this research model. A missing funding day while carry is open aborts trade
generation or replay rather than inventing a settlement. The model is not a
reconstruction of exact venue settlement cashflows.

Candidate selection and IS calibration generate trades from IS bars alone, with
any open position closed at the IS terminal close. OOS trade generation retains
earlier bars for signal history and excludes trades spanning the split. This
terminal-close convention can change historical IS metrics and selections.
