# 01 — First Principles & Philosophy

Rationale, not a verified strategy or readiness claim. History: `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/01_FIRST_PRINCIPLES_AND_PHILOSOPHY.md`; current behavior: `docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md` and `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

## Wealth, participation and evidence

Compounding is multiplicative: a 50% gain followed by a 50% loss leaves
75% of starting wealth. For exposure fraction `f` and return `R`, the
second-order approximation `E[log(1+fR)] ≈ f E[R] - f² E[R²]/2` requires
positive wealth and suitably small changes. Replacing the second moment
with variance also drops the squared mean. Tail events can invalidate the
approximation; do not discard ruined paths to obtain a finite growth rate.

Distinguish three questions when reading any result:

1. **Participation:** did the screen admit a strategy, and were there
   eligible opportunities? Zero loss while blocked is the cash outcome.
2. **Incremental protection:** did the intervention reduce drawdown relative
   to a stated exposure baseline on the same paths and valuation clock?
   Report growth as well: smaller positions alone can reduce both.
3. **Execution:** could the chosen quantity be filled, settled and reconciled?
   A historical price, displayed book and confirmed fill are different evidence.

For example, wealth moving from 100 to 80 and back to 100 produces zero
total return but 20% maximum drawdown at those marks. A trade-close-only
series can hide that decline; daily marks can still miss intraday losses.

## Limits of an admission decision

The gate models exposure rather than predicting every shock; it cannot prevent venue failures, liquidation, gaps or forced selling, verify execution, isolate custody, transfer assets or guarantee bounded losses. Stops and interventions can alter returns. Backtest selection, dependence and changing regimes limit inference; preserve discarded trials and a genuinely untouched holdout. Paper results do not establish live edge or execution quality.

The modeled floor is a survival budget, not a guarantee: downside marks reduce the available cushion, while upside marks do not increase it. External capital can restore a deficit, but its subsequent withdrawal cannot erase the protected floor. Exposure reservations, concentration buckets and Canary probation constrain admissions based on supplied information; they cannot independently discover missing orders or positions.
