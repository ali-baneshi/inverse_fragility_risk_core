# Audit: completed-trade returns rejected on final fills

- Local time: 2026-11-29T12:00:55+03:30
- Area: `RiskCore.on_fill`, sidecar `/fill`, and completed-trade callers.
- Historical context: the previous audit addressed uncertain exchange submission outcomes. `docs/06_IMPLEMENTATION_LOG.md` describes whole-trade Canary returns and partial fills; the existing uncommitted sign guard in `risk_core.py` aimed to reject contradictory fill returns. This audit preserves that guard's default behavior and the uncommitted entry-fill tracking fix documented in `docs/07_FIX_ENTRY_FILL_POSITION_TRACKING.md`.

## Finding and skepticism checks

`realized_pnl` is the cash movement for the current fill, while `raw_return` on a completed close describes the entire trade, including prior fills, fees, and funding. The existing guard compared their signs as though they described the same interval. A short opened at $100, partially closed three units at $95, and closed the remaining seven at $101 has $15 gross profit on the first slice and a $7 gross loss on the last slice. The complete trade remains profitable after fees, yet the last fill was rejected and the core fault-halted. The reverse combination and an entry fee that turns a positive closing fill into a losing trade failed for the same reason.

The rejection occurs in the real paper runner through sidecar `/fill`, not just in a synthetic calculation. The existing partial-close regression happened to use a final fill whose sign matched the complete trade. This is not the prior order-submission failure: the submission succeeds, but final-fill accounting is rejected afterwards. The broker ledger intentionally remains unchanged when the sidecar rejects the simulated fill; a real exchange integration would need to reconcile an already-executed close.

## Decision and trade-offs

The optional `trade_realized_pnl` supplies the complete trade's net PnL for sign validation when a closing fill counts for Canary. Without it, the prior fill-level validation remains unchanged. Only the current fill's `realized_pnl` updates sleeve equity. Sidecar records the supplied amount, and the paper runner and trend callers provide whole-trade values that match their existing return calculations. The adapter forwards a value supplied by its exchange integration.

The aggregate is asserted by the adapter and is not independently reconstructed or verified against trade history; like existing fill data, it requires a trustworthy integration. The core validates finiteness, applicable fill type, and sign consistency. This avoids a new position or trade registry, state migration, and double-booking earlier cashflows. Existing carry-return decisions are left unchanged.

## Verification

- Before the fix, the targeted paper-runner regression failed on both opposite-sign partial-exit scenarios and the entry-fee scenario, each with the sign-guard rejection.
- After the fix, `python3 -m unittest -v test_trade_realized_pnl` passed five tests covering both sign reversals, entry fees, Canary counting, the hash chain, ledger reconciliation, adapter forwarding, legacy behavior, and invalid aggregate inputs.
- `python3 run_all.py` passed all 11 verification suites, including the 5,000-step invariant fuzzer and the new regressions.
- The applicable sign guard and other code required by the fix are already uncommitted and absent from `HEAD`. A commit containing only this audit's changes cannot independently preserve and verify that guard without also staging pre-existing work. The index was left untouched and no commit was created.
