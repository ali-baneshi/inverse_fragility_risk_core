# 04 — Research, Execution & DeFi Playbook

Research heuristics, not verified strategies or guarantees. Original playbook: `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/04_RESEARCH_EXECUTION_AND_DEFI_PLAYBOOK.md`; implemented behavior: `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.

Carry, reversion, trend and dislocations are hypotheses. Fees, latency, basis, liquidity, venue failure, regime changes and adverse selection can erase returns. A proposed friction screen, slicing, private routing or diversified payoff styles do not guarantee profitable execution. Paper omits queue priority, hidden liquidity, MEV, post-approval price changes, liquidation and venue order management.

Fix causal hypotheses before testing, record all trials, test in-sample sensitivity and costs, then evaluate frozen candidates once on an untouched holdout. Model DeFi collateral, executable exit liquidity, dependencies and shared `risk_roots`; LVR and stress estimates depend on assumptions. Virtual sleeves and advisory sweeps do not isolate custody, move assets or prevent correlated failure.

The current workflow is `python3 -m inverse_fragility.cli xray` with an explicit holding period, followed by independent validation of any deployable plan. See `research/README.md` for the historical-data workflow and `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md` for interface and accounting contracts. No live-money execution adapter is provided.
