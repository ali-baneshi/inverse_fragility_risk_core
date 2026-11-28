# Path A — Real-Data Structural-Edge Research

This directory is deliberately separate from the frozen risk core. Nothing here
is imported by `risk_core.py`; the study consumes the public core through the
normal `SidecarEngine` HTTP contract.

## Reproduce

```bash
python3 research/fetch_public_data.py --clean    # fresh public snapshot + SHA-256 manifest
python3 research/strategy_research.py --clean    # full 5-stage study
python3 research/test_research.py                # fast offline check (synthetic fixture)
```

`research/data/` holds the freshly fetched snapshot (Hyperliquid public `info`
endpoint, read-only, no keys): 2,001 daily candles and 30,538 funding records
per coin for BTC, ETH, and SOL, with a SHA-256 manifest. Raw data is
**git-ignored**; only the compact dated summary in `reports/path_a_summary.json`
is tracked. `research/test_research.py` runs the full harness twice on a
deterministic synthetic fixture, so `run_all.py` stays offline with no committed
data files.

## Stages

1. `HYPOTHESES` in `strategy_research.py` fixes the causal story for each sleeve
   before any parameter is evaluated.
2. Chronological 70/30 split on each sleeve's own window (trend on its candle
   window, carry on its hourly-funding window from 2023-06-08); every in-sample
   trial counts toward `M = 18`.
3. In-sample gates only: full ±30% neighbourhood plateau (edge neighbours probed
   at ±30%, not counted as trials), 2× friction, unmodified ETH/SOL transfer,
   top-3-outlier removal, minimum trade counts.
4. Deployment planning is derived strictly from **in-sample** trade returns via
   `xray.py` + `derive_deployment_plan` (with `num_trials = M`). The one-shot
   holdout is read as an out-of-sample diagnostic only (`holdout_xray`) and
   never feeds the Stage 5 `RiskConfig` or Canary state. No retuning after this
   point.
5. Holdout replay through the frozen `RiskCore v0.2.4` + `SidecarEngine` +
   `Forensics`, with genuinely distinct runs: `trend_diagnostic_protected`,
   `carry_default_protected`, `carry_plan_protected` (the actual Stage 4 plan),
   and an isolated `dual_sleeve` run with a strictly monotonic intra-day clock.

## Honest outcome (see `reports/path_a_summary.json`)

- Convex trend: no parameter set passed the in-sample gates. Every cell is
  top-3-driven (`mean_without_top3 < 0`); the best-mean diagnostic cell was read
  once on the holdout, was `DANGEROUS`, and was blocked pre-flight.
- Concave carry: six cells passed every IS gate; the higher IS mean selected
  19.5% entry / 5.0% exit. That candidate produced **zero** holdout trades in
  the most recent 381 days, so it has no out-of-sample evidence. Its Stage 5
  plan is derived from in-sample returns only and is reported separately from
  the empty holdout. The dual-sleeve replay is therefore effectively trend-only
  in the shared window.

`metrics_sha256` covers deterministic metrics only. The audit head hash is
run-specific integrity evidence, not a reproducible byte value.
