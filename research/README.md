# Path A — Real-Data Structural-Edge Research

This directory is deliberately separate from the frozen risk core. Nothing here
is imported by `risk_core.py`; the study consumes the public core through the
normal `SidecarEngine` HTTP contract.

## Reproduce

```bash
python3 research/fetch_public_data.py --verify   # offline manifest check
python3 research/strategy_research.py            # full 5-stage study
python3 research/test_research.py                # fast deterministic check
```

`research/data/` holds the committed snapshot (Hyperliquid public `info`
endpoint, read-only, no keys): 2,001 daily candles and 30,526 funding records
per coin for BTC, ETH, and SOL, with a SHA-256 manifest.

## Stages

1. `HYPOTHESES` in `strategy_research.py` fixes the causal story for each sleeve
   before any parameter is evaluated.
2. Chronological 70/30 split; every in-sample trial counts toward `M = 18`.
3. In-sample gates only: ±30% parameter plateau, 2× friction, unmodified
   ETH/SOL transfer, top-3-outlier removal, minimum trade counts.
4. One-shot holdout read of the frozen candidate, fed straight into `xray.py`
   and `derive_deployment_plan`. No retuning after this point.
5. Holdout replay through the frozen `RiskCore v0.2.0` + `SidecarEngine` +
   `Forensics`, raw versus protected, plus an isolated dual-sleeve run.

## Honest outcome (see `results/path_a_summary.json`)

- Convex trend: no parameter set passed the in-sample gates. The best-mean
  diagnostic cell was read once on the holdout and was blocked pre-flight.
- Concave carry: one eligible candidate; the holdout verdict was `CAUTION`
  with `LAB_OVERFIT_RISK` (t-stat below the 18-trial noise bar), so the plan
  starts in cold-start Canary rather than full size.

`metrics_sha256` covers deterministic metrics only. The audit head hash is
run-specific integrity evidence, not a reproducible byte value.
