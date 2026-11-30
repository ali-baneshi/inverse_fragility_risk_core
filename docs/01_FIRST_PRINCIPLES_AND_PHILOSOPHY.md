# 01 — First Principles & Philosophy

Design rationale, not a verified strategy or production certification. The complete historical discussion is at `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/01_FIRST_PRINCIPLES_AND_PHILOSOPHY.md`; current behavior and boundaries are in `docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md` and `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

Strategy edges, regimes, fees, execution and operational failures are uncertain. Compounding is multiplicative: a 50% gain followed by a 50% loss leaves 75%. Under appropriate moment and solvency assumptions, `E[log(1+fR)] ≈ f E[R] - f² E[R²]/2`; replacing the second moment by variance additionally assumes negligible squared mean. This approximation is not a survival guarantee.

The gate models exposure rather than predicting every shock; it cannot prevent venue failures, liquidation, gaps or forced selling, verify execution, isolate custody, transfer assets or guarantee bounded losses. Stops and interventions can alter returns. Backtest selection, dependence and changing regimes limit inference; preserve discarded trials and a genuinely untouched holdout. Paper results do not establish live edge or execution quality.
