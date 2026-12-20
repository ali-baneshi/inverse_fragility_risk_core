# 04 — Research, Execution & DeFi Playbook

Research heuristics, not verified strategies or guarantees. Original playbook: `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/04_RESEARCH_EXECUTION_AND_DEFI_PLAYBOOK.md`; implemented behavior: `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

Carry, reversion, trend and dislocations are hypotheses. Fees, latency, basis, liquidity, venue failure, regime changes and adverse selection can erase returns. A proposed friction screen, slicing, private routing or diversified payoff styles do not guarantee profitable execution. Paper omits queue priority, hidden liquidity, MEV, post-approval price changes, liquidation and venue order management.

Fix causal hypotheses before testing, record all trials, test in-sample sensitivity and costs, then evaluate frozen candidates once on an untouched holdout. Model DeFi collateral, executable exit liquidity, dependencies and shared `risk_roots`; LVR and stress estimates depend on assumptions. Virtual sleeves and advisory sweeps do not isolate custody, move assets or prevent correlated failure.

## Before collecting data

1. State the question, intervention, baseline, exposure unit, holding period
   and valuation clock. Choose one primary outcome or an explicit joint rule.
2. Freeze the universe, data cutoff, number of trials, training and evaluation
   windows, sample size, exclusions and stopping rule. Preserve rejected
   attempts. A revised design is a new study, not a repair of its predecessor.
3. Specify how to handle empty windows, partial fills, gaps, liquidation and
   nonpositive wealth. Missing funding while exposed is not a zero rate.
4. Identify shared calibration, calendar or market observations. Count these
   dependencies when reporting precision. A size sweep on one order book is
   one observed book, not a sample of independent execution opportunities.

## From a signal to a replay

Use decimal returns and an explicit holding period with the
[X-Ray CLI](05_API_CLI_AND_OPERATIONS_GUIDE.md). Count all trials that
influenced selection. Derive plans from training data only. A blocked
candidate can be studied as a labeled diagnostic, but its deployment curve
must remain cash. A permitted plan with no eligible opportunities is a
different outcome. Record both separately.

When comparing interventions, hold the opportunities, clock, capital and
execution model constant. Record each leg's quantity, direction, timestamps,
entry and exit notionals, fees and funding. Evaluate the full wealth path,
including any tracked swept cash. Reconcile against independently retained
marks or fills and state exactly what could not be checked. Do not use the
last reserved period to choose a replacement threshold.

## Execution and dependency review

For a spot/perpetual pair, compare the spot ask with the perpetual bid on
entry and reverse the sides on exit. Match quantity, not initial dollar
notional. A short margin deficit can force an exit despite a profitable spot
leg. The two legs may have different settlement, custody and collateral
risks. Four displayed fills do not demonstrate that an order would have
executed or that funding would have accrued.

For a wrapped asset, lending position or LP share, list the underlying
assets, protocols, collateral, oracle, bridge and exit route. Encode shared
asset dependencies with `risk_roots` where supported. Separately stress
dependencies not represented by the gate: correlated depegs, unavailable
withdrawals, stale oracles and loss of executable depth. Do not infer risk
isolation from a different wrapper name or sleeve ID.

## Publication checklist

Include the protocol revision, source hashes, interpreter, input identity,
attempt counts, unresolved failures and reproduction requirements. Report
the denominator and units next to each estimate. Distinguish modeled P&L
from actual account records. Preserve raw data subject to access and
redistribution restrictions. See the [evidence inventory](../reports/README.md)
and [run commands](../research/README.md). No live-money adapter is provided.
