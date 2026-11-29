# Fix: Filled Entries Were Not Counted Until the Next Snapshot

## The Problem

`RiskCore` gates every new order against a live view of exposure:

```
active = self.positions + list(self.in_flight.values())
```

`self.in_flight` holds an order from `evaluate()` until the exchange confirms it.
`self.positions` is the confirmed book, refreshed by `on_snapshot()`.

The gap was at the fill boundary. `on_fill()` released the in-flight reservation
but never moved the now-confirmed entry into `self.positions`. Between the fill
and the next snapshot the position existed in **neither** list, so the core
under-counted exposure. Every subsequent `evaluate()` was sized against a book
that was missing the position that had just filled.

This is exactly the pattern the `GuardedExchange` adapter produces
(`evaluate -> create_order -> on_fill` with no snapshot in between), so a burst
of entries — or simply two orders in a row — could each be approved as if the
account were flat.

## Why It Is Serious

The two survival invariants are the whole point of the engine, and both are
computed from `active`:

- `S_price = Cushion / V_portfolio >= min_s_price`
- `S_struct = max(fault-domain exposure) / total_equity <= max_s_struct`

Concrete reproduction (sleeve equity 10000, floor 8000, cushion 2000,
`vol_floor=0.04`, `min_s_price=10`, `max_s_struct=0.30`):

1. First `evaluate(3000)` -> `ALLOW 3000` (S_price 16.67). Fill it.
2. Without a snapshot, `evaluate(3000)` again -> `ALLOW 3000` (still "16.67").
3. Real book is now 6000 notional: true `S_price = 2000 / (6000 * 0.04) = 8.33`
   (below the 10-sigma floor), and the single BTC/binance/USDC bucket is 6000
   against a 3000 structural cap.

So the engine could approve risk that breaches both invariants. In a crash this
is the difference between a bounded loss and a forced-liquidation cascade.

The existing 5,000-step fuzzer did not catch it because it validated the core's
decision against the core's *own* (stale) `positions + in_flight` view — a
circular check. The adapter demo also implicitly relied on the bug (it reused
one core and assumed the first filled order was forgotten).

## The Fix

In `RiskCore.on_fill`, when an **entry** fill settles a known reservation,
record it immediately:

```python
if not is_close and in_flight_position is not None:
    self.positions.append(in_flight_position)
```

The next authoritative `on_snapshot()` replaces `self.positions` wholesale, so
there is no double counting. The in-flight reservation now bridges
`evaluate -> fill`, and the fill bridges into the confirmed book.

### Deliberate non-changes (avoiding over-engineering)

- **Closes are not removed from the book.** The fill API does not carry the
  closed notional, so a partial close cannot be applied exactly. Leaving the
  position in place can only *increase* the measured dollar-vol
  (`max(long, short) + alpha * min(long, short)` is monotone in both legs), so
  it is conservative. The next snapshot reconciles it. Guessing a partial-close
  size, or adding a position registry / signed exposure deltas, would be a
  larger change for no safety gain.
- **No schema, API, or persistence change.** `self.positions` is still not
  persisted; a cold restart stays fail-closed until a fresh snapshot, as before.
- **Equity / reconciliation accounting is untouched.** The fix only affects the
  exposure book used for gating, not `sleeve.equity`, `confirmed_total_equity`,
  or the recon guard.

## Files Changed

- `risk_core.py` — record a settled entry fill in `self.positions`.
- `adapter_example.py` — demo rewritten into independent scenarios; it now
  asserts the filled entry is tracked and that the canary cap blocks stacking.
- `test_hardening.py` — new regression
  `test_entry_fill_is_counted_before_next_snapshot` (fails without the fix).
- `test_fault_injection.py` — canary drill entry sized under the 5% cap so it
  still exercises micro-sizing under the corrected total-exposure accounting.
- `research/test_research.py` — same-day collision test uses a wide structural
  cap (matching the real dual run) so both sleeves actually trade.

## Verification

- New regression fails on the pre-fix core (`filled entry was dropped`) and
  passes with the fix.
- Sidecar path: `evaluate -> fill -> evaluate` with no snapshot now returns
  `STRUCTURAL_BULKHEAD_FULL` instead of a second `ALLOW`.
- `python3 run_all.py`: all 11 verification suites pass, including the 5,000-step
  adversarial fuzzer, fault-injection drill, 1-year reference bot, sidecar
  tamper tests, and the offline Path A research harness.

## Residual Limitation

Between a partial close and the next snapshot the book over-counts the remaining
leg (conservative). Adapters that snapshot on their normal cadence (every tick
in the paper runner, daily in the reference bot) reconcile this within one
interval; the 30s dead-man's lease bounds the worst case.
