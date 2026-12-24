# Matched V4-24h — 24-hour prospective collection replication

**Decision:** collection is feasible only if all four consecutive six-hour
blocks each have at least five complete 10-minute matched pairs. This is a
24-hour measurement-window reliability check, not a launch authorization,
profitability test, or production-readiness claim.

## Fixed schedule

Use study ID `matched_timing_v4_24h`, fresh exclusive storage, frozen source,
and the digests of this document and all protocols inherited from V3 and V4.
Take the first whole UTC hour strictly more than 16 minutes after launch and
the next 23 whole hours. Group event centers chronologically in four sets of
six starting at the first center, not by calendar date. Do not reset the
collector at block boundaries.

Compare each event to the control centered 30 minutes later, sampling half a
window on either side of each center at durations of 1, 10 and 30 minutes.
The first target is 15 minutes before the first hour and the last target is
45 minutes after the last hour. Attempt each distinct target once in
chronological order. The 72 comparisons use 241 unique targets: 61 per block
less three shared cross-block endpoints. Reuse each observation or failure
wherever its target occurs, including within a pair.

## Unchanged V4 measurement

Apply V4 fully except for the shorter schedule and four-block decision.
Resolve metadata once. Use a fresh zero-retry client for each due target:
UBTC/USDC spot book, BTC perpetual book, then two-hour settled BTC funding
history, sequentially. No context, extra targets, retries, replacement
hours, restarts, adaptive sizing or early stopping. Interrupted archives are
incomplete. A missed slot is a retained exclusion, not a shorter study.

Keep the inherited V4 start, send, age, skew, side, settlement, funding,
depth, fee and timing checks. Report event minus control after fees and before
funding, each in bp of initial spot cost. Record observed settled rates
separately, not as credits.

## Reporting and audit

Keep all rows, target references, endpoint reasons, pair exclusions and
differences. For each block and overall report by duration the usable count
and arithmetic mean over usable pairs (null if empty). Never average block
means to form an overall mean. Count exclusions once per rejected pair by
reason. Report block decisions and the number of passing blocks. Only the
10-minute comparison determines feasibility.

Retain V3 monotonic timing traces and summarize successful, failed and missed
sequences separately. Include shared targets once in each affected block but
only once overall. Before interpretation verify the manifest and frozen
source, reconstruct the schedule and traces, and independently reconcile
decimal costs, paired differences, means, block assignment and the all-block
decision. Do not pool runs or infer independence across blocks, causality,
fills, profitability or deployment readiness.
