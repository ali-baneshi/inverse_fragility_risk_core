# Audit: ambiguous exchange order outcomes

- Local time: 2026-11-29T11:45:02+03:30
- Area: `GuardedExchange.create_order` in `adapter_example.py`
- Historical context: `docs/06_IMPLEMENTATION_LOG.md` section 43 records the earlier timeout and connection-error halt. The uncommitted `docs/07_FIX_ENTRY_FILL_POSITION_TRACKING.md` records a separate entry-fill accounting fix; this audit preserves it. No dedicated AI documentation directory existed before this audit.

## Finding and checks

The adapter previously retained its reservation and halted only for built-in `TimeoutError` and `ConnectionError`. Every other exception from the exchange call released the reservation without a halt, although an exchange or client can raise such an exception after accepting an order. With $10,000 equity and a 30% structural cap, a simulated exchange accepted a $3,000 order and raised a generic HTTP 503 error; the adapter released the reservation and the core approved another $3,000. The possible $6,000 exposure exceeded the $3,000 cap.

This is distinct from the already-documented filled-entry accounting problem: the exchange call raises before `on_fill`, and no successful fill is reported to the core. The earlier transport fix covers two Python exception types but does not establish that all other exceptions mean rejection. A snapshot cannot resolve an unknown submission outcome by itself unless the operator also reconciles open orders and fills.

## Decision and trade-offs

An integration may raise `ExchangeOrderRejectedError` only when it knows that the order did not execute. That case releases the reservation. All other `Exception` instances retain the reservation and set the existing sticky fault halt before propagating the original exception. An ambiguous reduce-only submission also halts new risk; reduce-only decisions remain available. The existing fault reason is retained for compatibility.

This conservative default can require operator intervention even for a harmless error. That availability cost is preferable to silently opening further risk. The explicit rejection type preserves immediate recovery for integrations with definitive evidence. No exchange-specific error taxonomy, retry machinery, or new order registry was introduced. The halt is in memory unless the embedding application persists core state; reconciliation still requires checking the venue, resolving the reservation, acknowledging the fault, and refreshing the snapshot.

## Verification

- Before the fix, the targeted regression failed because the accepted $3,000 order left $0 reserved.
- After the fix, `python3 -m unittest -v test_adapter_order_failures` passed four tests covering the adapter demo, the generic post-execution error, explicit rejection, built-in transport errors, reconciliation, and reduce-only decisions.
- `python3 run_all.py` passed all 11 suites in the existing working tree, including the new adapter regressions and the 5,000-step invariant fuzzer.
- The selectively staged changes were exported over `HEAD` into an independent temporary Git repository. The targeted tests and all 11 suites passed there as well. An initial export without Git metadata caused the hygiene check to fail; initializing the temporary repository resolved that test-environment issue.
