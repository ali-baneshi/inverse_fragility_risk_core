# 01 — First Principles & Philosophy of Inverse Fragility

This is design rationale, not a verified trading strategy or production-readiness certificate. The detailed historical discussion is preserved at `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/01_FIRST_PRINCIPLES_AND_PHILOSOPHY.md`. Current formulas and safety boundaries are in `docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md` and `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

## Uncertainty and compounding

A trading edge is uncertain, regimes change, and fees, spread, funding, market impact and operational failures can overwhelm it. Positive expected returns are not established by risk controls. Compounding is multiplicative: a 50% gain followed by a 50% loss leaves 75% of initial capital.

Under suitable moment and solvency assumptions, a local expansion is `E[log(1+fR)] = f E[R] - f² E[R²]/2 + ...`. For positive `μ = E[R]`, this quadratic peaks at `μ/E[R²]`; half that scale gives 75% of its modeled peak growth and double gives zero. Replacing `E[R²]` with the variance `σ²` additionally assumes `μ²` is negligible. These are approximation-specific, not universal survival guarantees. Distributional tails, changing parameters, liquidation and inability to recapitalize remain material.

Measurable historical risk is not the same as uncertainty about exchange failures, depegs, exploits or regime changes. Limits on modeled exposures do not eliminate those risks. Leverage and forced selling can drain liquidity precisely when many participants need to exit.

## Risk controls and research

A pre-trade gate can reject or resize an intent but cannot guarantee compliance by a venue or protect an existing position. Stops and forced liquidations can gap through liquidity; external interventions can also change a strategy's return distribution rather than preserving its edge. Virtual sleeves do not isolate custody or shared venue faults.

Historical backtest selection increases false-positive risk; report discarded trials and preserve a genuinely untouched holdout. Even the approximation `t ≈ SR × sqrt(T)` depends on independent returns and stable distributions. Smooth historical returns can hide negative skew and tail exposure; trend or long-volatility labels do not guarantee survival either.

The design asks which modeled shocks challenge the account rather than predicting their probabilities. Its price-survival and structural-concentration ratios are model-dependent admission checks, not guaranteed loss or liquidation bounds. Fast adverse updates and slower trust restoration are design aims, not instantaneous protection. Risk also depends on order size, collateral, the measurement currency and actual venue rules. The core can account for an externally executed withdrawal, but does not control custody.
