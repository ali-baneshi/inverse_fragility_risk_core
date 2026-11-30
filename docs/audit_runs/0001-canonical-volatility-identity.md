# 0001 — Canonical volatility identity

Before the fix, volatility observations keyed by raw asset text while structural exposure canonicalized it. A `BTC` observation at 50% followed by a `btc` intent used the 5% default: on a $10,000 sleeve with $2,000 cushion, the gate allowed $3,000 and reported `S_price=13.33`, whereas using observed volatility gave 1.33. The sidecar likewise accepted it without a fault.

Observations and lookups were changed to stripped uppercase identities, duplicate canonical snapshot keys are rejected, and legacy aliases merge using the larger component estimates. The then-recorded regression passed 10 tests after failing before the fix; `run_all.py` passed its first 10 suites but its hygiene suite failed on an unrelated pre-existing absolute path. These are historical observations, not current verification.

The complete root-cause analysis, file list, commands and observations remain at `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/audit_runs/0001-canonical-volatility-identity.md`.
