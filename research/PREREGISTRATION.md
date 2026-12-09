# Preregistration: synthetic closure study

## Question and prior knowledge

In the existing synthetic trend regime, what is the mean difference in maximum
drawdown, gated pipeline minus always-exposed 1× replay, over 100 matched fresh
simulated paths? The sole primary comparison is this drawdown difference, in
percentage points. Terminal-equity differences and both outcomes against a
no-trade cash baseline are secondary; the other two regimes are descriptive.

The seed-7 calibration and earlier synthetic replay results were visible before
this registration. In particular, the earlier trend example was blocked before
trading and its gated result was cash. This registers the new evaluation seeds
and analysis prospectively; it is not independently timestamped and does not
claim that the broader research program was blind.

## Fixed calibration

Use the generators and order in `examples/pipeline_demo.py`, with one shared
`random.Random(7)` instance and 250 returns per scenario, generated sequentially:

```python
trend = [abs(rng.gauss(0.08, 0.03)) if rng.random() < 0.38
         else -abs(rng.gauss(0.03, 0.01)) for _ in range(250)]
bomb = [-0.30 if rng.random() < 0.035 else rng.gauss(0.012, 0.003)
        for _ in range(250)]
overfit = [rng.gauss(0.0018, 0.012) for _ in range(250)]
```

Call `run_xray` once per scenario with `ruin_dd=0.25` and respectively 5, 3,
and 500 trials. Its existing bootstrap uses seed 42, 2,000 simulations per
probability estimate, its existing block-length rule, and its 252-trade default
horizon. Call `derive_deployment_plan` with `ruin_dd=0.25`,
`max_s_struct=0.90`, and `holding_period_days=1.0`. Fix each resulting plan
across that scenario's evaluation paths. Record each deploy decision.

## Fresh matched paths and policies

For each scenario and each integer seed from 21000 through 21099 inclusive,
initialize a separate `random.Random(seed)` and generate 250 returns. Use
zero-based indices and exactly the existing out-of-sample generators:

```python
trend = [(abs(rng.gauss(0.08, 0.03)) if rng.random() < 0.38
          else -abs(rng.gauss(0.03, 0.01))) * (1.8 if 90 <= index <= 115 else 1.0)
         for index in range(250)]
bomb = [-0.35 if rng.random() < 0.04 else rng.gauss(0.012, 0.003)
        for index in range(250)]
overfit = [rng.gauss(-0.002, 0.012) for index in range(250)]
```

Use `replay_oos` for the paired always-exposed 1× and gated outcomes. Apply its
3% slippage shock at index 100 for trend, and no shock for the other regimes.
The replay's existing modeled fills, two-hour trade clock, prior-return
observation, position admission, and accounting rules remain unchanged. The
separate one-day holding period above is the existing calibration input, not a
claim that the trade clock represents daily observations.

The no-trade cash baseline starts and ends at 10,000 and has zero maximum
drawdown. When a plan blocks deployment, the gated outcome is no-trade cash;
zero drawdown in that case must not be credited to dynamic position management.
Retain all 100 paired path outcomes for every scenario. Do not exclude paths,
change seeds, retune settings, or revise the question after observing outcomes.
If a genuine implementation error invalidates a run, preserve and report the
failed attempt and stop instead of silently changing the study.

## Analysis

For each scenario and each of the 1×, gated, and cash policies, report mean
terminal equity and mean maximum drawdown. For gated minus 1× and gated minus
cash, report mean paired differences in terminal equity and maximum drawdown,
with drawdown differences in percentage points.

Create 10,000 bootstrap samples of 100 path indices, with replacement, using
one `random.Random(45931)` instance. Reuse each sampled index vector across
paired policy values, metrics, and scenarios. For each difference calculate the
sample mean, sort its 10,000 bootstrap estimates, and take the 2.5% and 97.5%
endpoints by linear interpolation at `(10000 - 1) * percentile`. Report these
95% intervals for each paired difference; only the trend drawdown comparison is
primary. This interval represents simulation variability conditional on this
generator and the single fixed calibration.

For the primary difference, an interval entirely below zero supports lower mean
simulated drawdown for the gated outcome; an interval spanning zero is
inconclusive; an interval entirely above zero contradicts that direction. None
of these outcomes establishes live-market performance, a trading edge, or a
bound on realized losses.

## Reproducibility and provenance

Use CPython 3.12.8 for the registered runs. The deterministic schema-version-1
JSON will record interpreter version, fixed parameters and seeds, plan
decisions, every paired outcome, means, differences, intervals, and SHA-256
digests for this preregistration and the study's input source files:
`research/synthetic_closure.py`, `examples/pipeline_demo.py`,
`examples/__init__.py`, `inverse_fragility/xray.py`,
`inverse_fragility/risk_core.py`, `inverse_fragility/json_utils.py`, and
`inverse_fragility/__init__.py`. It will not include wall-clock timestamps,
random order IDs, temporary paths, or the current Git HEAD. The findings will
separately identify the frozen code commit. Two fresh offline runs must agree
exactly on keys, strings, booleans, seeds, and list lengths, and their floats
must satisfy `math.isclose(rel_tol=1e-12, abs_tol=1e-8)`.
