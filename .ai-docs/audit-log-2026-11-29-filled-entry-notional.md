# Audit: opening fills understated execution exposure

- Local time: 2026-11-29T12:19:53+03:30
- Area: `RiskCore.on_fill`, sidecar `/fill`, and reservation-backed opening-fill callers.
- Historical context: the previous audits addressed ambiguous order outcomes and completed-trade PnL. `docs/07_FIX_ENTRY_FILL_POSITION_TRACKING.md` records the earlier decision to move settled opening reservations into `positions`; this fix preserves that decision and the fail-closed restart behavior.

## Finding and skepticism checks

The earlier entry fix copied the reserved notional into the position regardless of execution price. `GuardedExchange` submits a quantity calculated from the decision price, so the actual position notional can exceed that reservation. With $10,000 equity, a 30% structural cap, and no intervening snapshot, a $1,000 short at an expected $100 fills at $200. The resulting ten units are worth $2,000, but the core recorded $1,000 and approved a further $2,000 short at $200: actual exposure became $4,000 against a $3,000 cap. Favorable short slippage did not trigger Canary. The new regression failed before the change with the first position recorded at $1,000 instead of $2,000.

This is not the prior missing-entry bug: the position exists in the core, but its amount is wrong. It is not an ambiguous exchange failure or partial-fill assumption: the reproduction uses two complete, successful fills. A price-ratio-only inference was dismissed because the paper runner sizes entries by execution notional, while the example adapter submits fixed quantity; the fill API cannot infer which convention a caller used. Existing persisted in-flight reservations already survive restart, so no recovery redesign was needed.

## Decision and trade-offs

Reservation-backed opening fills must now supply finite positive `filled_notional`. The core tracks the greater of the reserved and executed amounts until the next authoritative snapshot; the sidecar records the input in its audit chain. The adapter computes execution notional from its submitted quantity and fill price, while the paper and research callers supply their own executed notionals. Missing or invalid values fail closed without settling the reservation. The API change requires existing integrations to update, but accepting an omitted value would leave the undercount intact. Reservation-free cashflows and closing fills do not provide the field.

The greater-of rule can temporarily overstate a fully settled partial fill. The caller must ensure no remainder remains live before settling the reservation; this change does not build partial-order tracking. The core also cannot reverse a fill that already exceeded a limit or continuously reprice other positions between snapshots. Timely venue snapshots remain necessary. A single validated field and existing position accounting avoid a new order registry, migration, or pricing subsystem.

## Verification

- Before implementation, `python3 -m unittest -v test_filled_notional` failed on the reproduced $1,000 versus $2,000 exposure mismatch.
- After implementation, `python3 -m unittest -v test_filled_notional` passed seven tests covering both sides, increased and decreased execution notionals, structural and price caps, reduce-only access, invalid inputs, persistent sidecar fault and reservation, audit integrity, and funding cashflows.
- `python3 run_all.py` passed all 11 suites, including the 5,000-step fuzzer, hardening regressions, fault injection, and offline research replay. The final additional over-cap/exit regression passed in the targeted run after the full suite.
- `git diff --check` passed.
