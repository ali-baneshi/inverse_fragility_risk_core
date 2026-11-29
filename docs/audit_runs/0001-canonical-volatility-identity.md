# 0001 — Canonical Volatility Asset Identity

## Problem and Root Cause

`RiskCore._observe_return` and `sigma_eff` keyed volatility by raw asset text, while structural exposure canonicalized asset identities. A snapshot observing `BTC` at 50% daily volatility followed by an intent for `btc` used the 5% unknown-asset default. With $10,000 equity, a $2,000 cushion, and default limits, the gate allowed $3,000 and reported `S_price=13.33`; applying the observed volatility gives `S_price=1.33`, below the required 10. The same scenario through the sidecar returned HTTP 200 with no reconciliation or fault halt. The structural cap restricts notional but does not enforce the price invariant.

## Decision, Fix and Trade-Offs

Volatility observations and lookups now use the same stripped, uppercased identity as structural assets. This includes price sizing for orders and existing positions, the fill slippage brake, sidecar seed responses, and paper-runner volatility reads. `get_vol_state` provides a common lookup for callers. Duplicate canonical asset keys in one snapshot are rejected before updating state. On loading legacy state, aliases merge by taking the maximum of each fast and slow estimate; the next persisted state uses canonical keys. This can temporarily reduce capacity but does not discard a higher stored estimate. No symbol registry, new dependency, or unrelated changes were added.

## Updated Codebase Docs

- `README.md`
- `docs/02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md`
- `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`

## Verification

- Before the fix, `python3 -m unittest test_volatility_identity` failed with eight failures across seven tests, including $3,000 approved where $400 was required.
- `python3 -m unittest test_volatility_identity` passed 10 tests, covering equivalent identities, existing positions, slippage, state migration, duplicate snapshots, sidecar audit/restart, and the offline paper runner.
- `python3 run_all.py` passed the first 10 suites, including the 5,000-step fuzzer, hardening, fault-injection, and offline research suites. The final hygiene suite failed because the pre-existing tracked `.ai-docs/audit-log-2026-11-29-sidecar-split-brain.md` contains a home-directory absolute path. `git show HEAD:.ai-docs/audit-log-2026-11-29-sidecar-split-brain.md` confirms the path predates this run; that unrelated note was not changed.
- `git diff --check` passed.
