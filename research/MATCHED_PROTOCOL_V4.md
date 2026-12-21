# Matched V4 — 72-hour prospective collection replication

**Decision:** collection is feasible only if **all twelve** consecutive
six-hour blocks each have at least five complete 10-minute matched pairs.
Even 70/72 overall fails if two losses occur in one block. This is a
prospective reliability check, not a launch authorization, a profitability
test or an independently timestamped registration.

## Fixed schedule

Use study ID `matched_timing_v4`, fresh exclusive storage, frozen source,
and the digests of this document and all protocols inherited from
[V3](MATCHED_PROTOCOL_V3.md). Take the first whole UTC hour strictly more
than 16 minutes after launch and the next 71 whole hours. Group event
centers chronologically in sets of six starting at the first center,
not by calendar date. Do not reset the collector at block boundaries.

Compare each event to the control centered 30 minutes later, sampling
half a window on either side of each center at durations of 1, 10 and
30 minutes. The first target is 15 minutes before the first hour and
the last 45 minutes after the last hour. Attempt each distinct target
once in chronological order. The 216 comparisons use 721 unique targets:
61 per block less 11 shared cross-block endpoints. Reuse each observation
or failure wherever its target occurs, including within a pair.

## Unchanged V3 measurement

Apply V3 fully except for the longer schedule and block decision.
Resolve metadata once. Use a fresh zero-retry client for each due target:
UBTC/USDC spot book, BTC perpetual book, then two-hour settled BTC funding
history, sequentially. No context, extra targets, retries, replacement
hours, restarts, adaptive sizing or early stopping. Interrupted archives
are incomplete. A missed slot is a retained exclusion, not a shorter study.

Keep the 5-second start and first-send limit, 10-second wall-clock span,
5-second book age and 2-second book skew. Preserve all V3 side, settlement,
funding-history and depth checks. Require all four displayed legs per
window at 0.01 BTC equivalent and charge 5 bp on each fill's own notional.
Report event minus control after fees and before funding, each in bp of
initial spot cost. Record observed settled rates separately, not as credits.

## Reporting and audit

Keep all rows, target references, endpoint reasons, pair exclusions and
differences. For each block and overall report by duration the usable count
and arithmetic mean over usable pairs (null if empty). Never average block
means to form an overall mean. Count exclusions once per rejected pair
by reason. Report block decisions and the number of passing blocks.
Only the 10-minute comparison determines feasibility.

Retain V3 monotonic timing traces. Report attempts, successes, failures
by exception and separate successful and failed duration medians and maxima
per stage. Summarize complete and interrupted sequences separately, count
missed slots, and use null for empty timing distributions. Include shared
targets once in each affected block but only once overall.

Before interpretation verify the manifest and frozen source, reconstruct
the schedule and trace summaries, and independently reconcile decimal
execution costs, paired differences, means, block assignment and the
all-block decision. Do not pool runs or infer independence across blocks,
causality, fills, profitability or deployment readiness.
