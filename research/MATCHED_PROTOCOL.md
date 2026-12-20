# Matched settlement timing pilot v1 — December 20, 2026

This local prospective protocol follows the two-hour feasibility study.
Do not pool those observations here. No independent timestamp is claimed.

## Design

Use the first eligible whole UTC hour strictly more than 16 minutes after
launch and the next five consecutive hours. For each hour compare a BTC
funding event centered on the hour with a control centered 30 minutes later.
Use fixed 1, 10 and 30 minute durations, sampling at half-duration on
either side of each center. The primary duration is 10 minutes. All windows
are shorter than the funding interval so controls avoid settlement.
Deduplicate coincident endpoints (61 unique requests for paired snapshots).
A shared timestamp contributes the same observation everywhere it is used.
No extra hours, replacement samples, retries, adaptive sizing or early stopping.

Reuse the read-only UBTC/USDC and BTC perpetual collector. Apply its
existing 5 s start tolerance, 10 s sample span, 5 s book age, 2 s book skew,
funding-history and book validation. Each book must be on the intended
side of the target center. Event entries require the prior hour's funding
record; event exits and both control snapshots require the current hour's
record. Require the identical current event time and rate across the three
observations. Both entry books must strictly precede the actual event and
both exit books must strictly follow it. Both control entry books must
already be past that event. Reject inconsistent or missing records.
Keep all scheduled rows and reasons. An interrupted run is incomplete.

## Estimand and decision

Independently walk four displayed legs for 0.01 BTC equivalent, long spot
and short perpetual at entry, reversed at exit. Require the full quantity
on each leg. Charge 5 bp on each modeled fill's own notional. Express net
price P&L before funding in bp of initial spot cost. For each matched pair,
subtract control from event. Positive means lower modeled cost or better
price change around settlement. Record the observed funding rate separately;
do not convert it to a payment or assume account eligibility.

Report the arithmetic mean of complete paired differences by duration,
including counts and each difference. No complete pair means null, not zero.
Require at least five of six primary pairs for collection feasibility;
otherwise report insufficient coverage. Other horizons are descriptive,
not alternatives to select. Hours, overlapping windows and shared endpoints
are dependent. No inference of causal effect, profitability, actual fills or
deployment readiness. The control always follows the event and is therefore
sensitive to time trends. Any changes require a separate protocol.
