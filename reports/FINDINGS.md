# Findings: preregistered synthetic closure study

## Result

In the registered trend comparison, the mean maximum drawdown of the gated
outcome minus the always-exposed 1× replay was **−39.4858 percentage points**,
with a paired 95% bootstrap interval of **[−41.4736, −37.5918]** percentage
points. The interval is entirely below zero and therefore supports lower mean
drawdown in this simulated comparison, conditional on this generator and one
fixed calibration.

The deployment plan blocked **all three scenarios before trading**. Every gated
outcome is exactly the no-trade cash outcome: terminal equity 10,000 and zero
maximum drawdown. The primary result compares cash with the 1× trend replay; it
does not measure the effect of dynamic position management. The gated trend
outcome also had much lower mean terminal equity than 1× in this simulation.
Neither result establishes live-market performance, profitability, or a bound on
realized losses.

## Design and prior knowledge

The question, generators, 100 seeds per scenario, single seed-7 calibration,
baselines, and analysis were fixed in `research/PREREGISTRATION.md`, committed as
`05e3ffd7b4486cd0bb8d1df792f3c93fa72333d1` before the harness and before these
evaluation outcomes. The earlier seed-7 calibration and prior synthetic results,
including the blocked trend example, were already visible. This was prospective
registration of the new seeds and analysis, not independent timestamping or a
blind research program.

The frozen code revision is `a9007c43b632fdd128e5ec3b6e50b08198336e06`.
The saved `reports/synthetic_closure.json` contains all 300 paired path outcomes,
parameters, plan decisions, policy means, paired differences, and intervals.
The 95% percentile intervals use 10,000 paired resamples of the same 100 path
indices, with shared index vectors across comparisons and metrics. Only trend
maximum drawdown is primary; the remaining comparisons are descriptive.

In calibration, the trend plan was blocked because its X-Ray bootstrap estimate
of the 1× drawdown-hit probability was 54.05%, exceeding the plan's 50% block
threshold. The tail-bomb calibration was classified `DANGEROUS`; the overfit
calibration had an `LAB_OVERFIT_RISK` flag. The returned default configuration
for a blocked plan was not used to take trades. The generator's one-day
calibration input and two-hour replay clock are fixed modeling assumptions.

## Policy means

Terminal equity is in synthetic equity units; drawdown is the maximum observed
path drawdown in percent. Each row summarizes 100 matched paths.

| Scenario | Policy | Mean terminal equity | Mean maximum drawdown |
| --- | --- | ---: | ---: |
| Trend | Always-exposed 1× | 254,154.91 | 39.4858% |
| Trend | Gated | 10,000.00 | 0.0000% |
| Trend | Cash | 10,000.00 | 0.0000% |
| Tail bomb | Always-exposed 1× | 5,015.16 | 83.8459% |
| Tail bomb | Gated | 10,000.00 | 0.0000% |
| Tail bomb | Cash | 10,000.00 | 0.0000% |
| Overfit | Always-exposed 1× | 6,200.90 | 41.3839% |
| Overfit | Gated | 10,000.00 | 0.0000% |
| Overfit | Cash | 10,000.00 | 0.0000% |

## Paired differences

Intervals are paired bootstrap 95% intervals. Drawdown differences are in
percentage points; terminal-equity differences use synthetic equity units.

| Scenario | Comparison | Mean terminal difference [95% interval] | Mean drawdown difference [95% interval] |
| --- | --- | ---: | ---: |
| Trend | Gated − 1× | −244,154.91 [−302,251.19, −193,045.57] | −39.4858 [−41.4736, −37.5918] |
| Trend | Gated − cash | 0.00 [0.00, 0.00] | 0.0000 [0.0000, 0.0000] |
| Tail bomb | Gated − 1× | 4,984.84 [3,481.13, 6,224.42] | −83.8459 [−86.1751, −81.4653] |
| Tail bomb | Gated − cash | 0.00 [0.00, 0.00] | 0.0000 [0.0000, 0.0000] |
| Overfit | Gated − 1× | 3,799.10 [3,563.15, 4,030.99] | −41.3839 [−43.3738, −39.3926] |
| Overfit | Gated − cash | 0.00 [0.00, 0.00] | 0.0000 [0.0000, 0.0000] |

## Reproduce

From the current repository with the reference JSON present, use CPython 3.12.8 and choose two new output paths outside
the checkout. The study uses only the Python standard library, does not download
data, and refuses to overwrite an existing output file. For example, from the
repository root:

```sh
python3 -c "import platform; assert platform.python_implementation() == 'CPython' and platform.python_version() == '3.12.8'"
study_dir=$(python3 -c 'import tempfile; print(tempfile.mkdtemp(prefix="inverse-fragility-study-"))')
mkdir "$study_dir/source"
git archive a9007c43b632fdd128e5ec3b6e50b08198336e06 | tar -x -C "$study_dir/source"
(cd "$study_dir/source" && python3 -m research.synthetic_closure --output "$study_dir/replay-1.json")
(cd "$study_dir/source" && python3 -m research.synthetic_closure --output "$study_dir/replay-2.json")
python3 - "$study_dir/replay-1.json" "$study_dir/replay-2.json" reports/synthetic_closure.json <<'PY'
import json
import math
import sys
from pathlib import Path

def compare(left, right):
    if isinstance(left, dict):
        assert isinstance(right, dict) and left.keys() == right.keys()
        for key in left:
            compare(left[key], right[key])
    elif isinstance(left, list):
        assert isinstance(right, list) and len(left) == len(right)
        for first, second in zip(left, right):
            compare(first, second)
    elif isinstance(left, float):
        assert isinstance(right, float) and math.isclose(left, right, rel_tol=1e-12, abs_tol=1e-8)
    else:
        assert type(left) is type(right) and left == right

reference = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
for filename in sys.argv[2:]:
    compare(reference, json.loads(Path(filename).read_text(encoding='utf-8')))
print('All values match within the registered tolerance.')
PY
```

Both registered runs used CPython 3.12.8 and matched byte for byte. A separate
check recomputed every policy mean, paired mean, and bootstrap interval from the
saved path outcomes. Exact equality is stronger than the registered numerical
tolerance for these two runs; other environments are not covered by that result.

## Input hashes

These SHA-256 digests are also in the result JSON. The frozen revision is recorded
separately above; the result data contain no current Git HEAD or timestamps.

| Input | SHA-256 |
| --- | --- |
| `research/PREREGISTRATION.md` | `22d94370d8761f27c409e02ecff49b89b91f25ccccc9d74e265cd62d78d53351` |
| `research/synthetic_closure.py` | `d76a57fe073bb82175490f35c1a7ae8fcb444bbd84100f057a30f313a222b75e` |
| `examples/pipeline_demo.py` | `a4e4677492a4ab86e34689c32198f2b50e00f7d4b7d32943f621e3c1f8fa38de` |
| `examples/__init__.py` | `6e9f8d36d65e229d5e5809a24757ec5a6375e905e46edfa2e1ea8b8f9338eef4` |
| `inverse_fragility/xray.py` | `316ddb6b063d95b3b84798bcb8e215539d3b533a764107ce88581149acf1c8bc` |
| `inverse_fragility/risk_core.py` | `8ff6c0651cc080d0fd33f2e403c0a80488d45d511e39d69c6e417cd6dcba20c9` |
| `inverse_fragility/json_utils.py` | `373ffd7ba39ba5ec3e8fb1a7aca02a99e2e8c3305aa1f534cbafebcd59dc1e40` |
| `inverse_fragility/__init__.py` | `3c6a3df6f6e4e034da682994c807d949e36cbc10b858f9d1fda30409e271ae3f` |
