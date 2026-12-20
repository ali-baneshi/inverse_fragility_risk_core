# Matched settlement timing V3 — prospective collection reliability

**Question:** can three sequential requests provide at least five complete
10-minute matched pairs over six consecutive hours? This is a separate,
local protocol, not a launch authorization or an independently timestamped
registration. The [V2 evidence](../reports/RESEARCH_UPDATE.md#matched-timing-v2)
motivates removing one request, not relaxing any threshold. V3 cannot
establish that a change in coverage was caused by removing context.

## Design and evidence

Use study ID `matched_timing_v3`, a fresh exclusive directory and frozen
source. Record provenance and SHA-256 digests of this protocol and the
inherited [V1 comparison](MATCHED_PROTOCOL.md) and [V2 timing](MATCHED_PROTOCOL_V2.md)
protocols. V3 supersedes only their context request and associated fields,
stage counts and validation. Never transform earlier runs into V3 data.

Choose the first whole UTC hour strictly more than 16 minutes after
launch and the next five hours. For each hour, center an event window
on the hour and a control 30 minutes later. Sample half a duration before
and after each center for 1, 10 and 30 minutes. Attempt the 61 distinct
targets once each, sharing coincident observations across all 18 pairs.
No retries, replacements, early stopping, extra hours or adaptive sizing.
Retain every scheduled row and exclusion. An interrupted run is incomplete.

Resolve UBTC/USDC metadata before sampling. Use one fresh public read-only
client per due target and exactly this order, stopping on the first failure:

1. UBTC/USDC spot book.
2. BTC perpetual book.
3. BTC funding history for the two hours ending at request send time.

Do not request, synthesize or impute market context, mark or indicative
funding. Require all three responses. Keep integer UTC millisecond send
and receive timestamps in order. Start and send the first request within
5 seconds of the target; allow at most 10 seconds from first send to last
receipt. Require valid uncrossed ordered books, age 0–5 seconds at receipt,
and at most 2 seconds of book timestamp skew. Retain V1 funding history,
settlement identity, event-side and control-side checks in full.

## Decision and audit

Walk displayed depth for 0.01 BTC equivalent, long spot and short perpetual
at entry, reversed at exit. Require full quantity on all legs. Charge 5 bp
on each fill's own notional. Subtract control return from event return
after fees and before funding, each in bp of its initial spot cost.
Report observed settled rates separately, never as payments.

Report every difference, exclusion, count and unweighted mean by duration.
Empty results are null. Require at least five of six complete 10-minute
pairs for feasibility. Other horizons are descriptive. Do not pool versions,
infer profitability, or select a different primary duration.

Record monotonic integer nanoseconds for each attempted stage and total
elapsed time including gaps. Retain successful prefixes and the failed
stage's exception type and duration, not exception text. Missed starts
have no stage trace entries and null elapsed time. Report attempts, failures
by exception, and successful and failed counts, medians and maxima per
stage. Separately summarize complete and interrupted calls and count missed
slots. Count each target once. A returned sequence can still fail validation.
Never use monotonic measurements to override UTC timing rules.

Check manifest, frozen sources, schedule, trace structure and paired
comparisons before interpretation. Independently reconstruct timing
summaries and reconcile depth, fees, paired differences and coverage
using decimal arithmetic for costs. Keep all evidence separate from V1/V2.
