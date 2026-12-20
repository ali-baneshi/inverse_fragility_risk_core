# Matched settlement timing V2 — prospective follow-up

**Status: design and single-slot instrumentation only. No launch authorized.**
The [V1 result](../reports/RESEARCH_UPDATE.md#matched-timing-pilot-v1)
motivates a separate test of collection reliability. Instrumentation can
locate a delayed or failed request; it is not a latency fix. Do not pool
the runs, replace V1 slots or use this study to choose a holding duration.

## Frozen comparison

Use [V1](MATCHED_PROTOCOL.md) unchanged for scheduling, endpoint checks,
economics and the decision. Its SHA-256 is
`b9a2ba4639169ce00b60235f5121bc28b8f54db2b6bca4485864222b85dd671a`.
Before any launch, require a separately reviewed V2 runner and verifier,
record both protocol digests and source provenance, and use study ID
`matched_timing_v2` in a fresh exclusive directory. Never label V2 as V1.

- Start with the first whole UTC hour strictly more than 16 minutes after
  launch. Use six consecutive hourly BTC events and controls 30 minutes
  later. Center 1-, 10- and 30-minute windows symmetrically. Sample each of
  61 distinct targets once for 18 comparisons. Retain every scheduled row.
- Use read-only UBTC/USDC and BTC perpetual books. Keep the 5 s start,
  10 s wall-clock capture span, 5 s book age and 2 s book skew limits.
  Retain all V1 book, event-side, funding-history and settlement checks.
  No retries, extra hours, early stopping, replacement captures or resizing.
- Model 0.01 BTC equivalent, long spot and short perpetual, reversing at
  exit. Require full displayed depth and charge 5 bp on each fill's own
  notional. Report event minus control in bp of each window's initial spot
  cost, after fees and before funding. Report rates separately, not credits.
- Require at least **five of six complete 10-minute pairs** for feasibility.
  Report all differences, exclusions, counts and arithmetic means by
  duration; no complete pairs means null. Other durations are descriptive.
  An interrupted archive is incomplete, not a smaller completed study.

## Instrumentation and audit

Resolve metadata before sampling. For each due target use one fresh client
with zero retries. Keep the four sequential requests in order: spot book,
perpetual book, asset context, funding history. Preserve UTC epoch
milliseconds for scheduling, sample validation and exchange comparisons.
The [slot recorder](matched_v2.py) additionally records:

- `trace`: ordered stage names and elapsed integer nanoseconds around each
  attempted client call, measured with a monotonic clock. A failed call
  retains its exception type and duration, not exception text or response
  contents. Retain earlier timings; never fabricate later ones.
- `elapsed_ns`: monotonic duration of the collection call including gaps,
  ending on success or failure. A late start has an empty trace and null
  duration. It is not a network failure. Never use elapsed time as UTC or
  let it override any V1 acceptance rule.

Before analysis verify the manifest, provenance, schedule, timing structure
and all comparison rows. Require a complete four-stage trace for a returned
sample, or a prefix ending at the recorded error for a failed request.
Reject inconsistent traces rather than silently discarding them. Verify
the original depth arithmetic and coverage separately from timing summaries.

Report counts by stage and exception type, including missed slots separately.
For each stage report attempted, successful and failed counts and separate
median and maximum durations for successful and failed calls. Report total
elapsed durations separately for complete and interrupted calls. Use null
for empty groups. Count shared targets once for timing and list every
affected comparison. Do not infer network or venue causation from elapsed
time. This design cannot establish actual fills, profitability or readiness.
