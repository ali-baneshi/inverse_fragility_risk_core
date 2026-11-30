# 04 — Research, Execution & DeFi Playbook

These are research heuristics, not a verified strategy or guarantees enforced by the runner. The complete historical playbook is preserved at `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/04_RESEARCH_EXECUTION_AND_DEFI_PLAYBOOK.md`; exact implemented behavior is in `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

## Hypotheses and execution

Funding carry, liquidation reversion, trend and cross-venue dislocations are hypotheses, not proof of an edge. Funding reversal, basis, exchange failure, persistent dislocation, whipsaw, inventory lockup, bridges, liquidity, spread, fees and latency can erase returns. Diversifying payoff styles cannot guarantee independence or prevent simultaneous losses.

Compare returns with actual friction and examine selection bias between filled and unfilled signals. A 5–10× friction screen is a proposed heuristic, not a validated threshold. Slicing or private transaction routing cannot guarantee favorable execution. The paper runner does not simulate queue priority, hidden liquidity, MEV, post-approval price movement, liquidation or venue order management.

## Research discipline

State a causal hypothesis before exploring data; log all trials and lock a holdout. Test parameter sensitivity, increased costs, sibling assets and dependence on exceptional trades in-sample. Evaluate a frozen candidate once on the untouched holdout and apply X-Ray; do not retune against the same holdout. These steps reduce some forms of self-deception, not establish a durable edge. Canary results and paper fills cannot prove live execution quality.

For DeFi, model leverage, actual collateral and borrowing flows, executable exit liquidity, oracle and protocol dependencies, and shared `risk_roots`. LVR and stress estimates depend on assumptions and data; the runner does not observe liquidation walls. Neither virtual sleeves nor an advisory vault sweep isolate custody, transfer assets or prevent correlated failures.
