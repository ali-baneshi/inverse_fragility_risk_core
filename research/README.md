# Path A — Real-Data Structural-Edge Research

This research harness is separate from the risk core; `risk_core.py` does not
import it. The harness imports the checked-out `SidecarEngine` and calls it
in-process, rather than exercising the HTTP transport. The core is not frozen.

## Reproduce

```bash
python3 research/fetch_public_data.py            # fresh public snapshot + SHA-256 manifest
python3 research/strategy_research.py            # full 5-stage study
python3 research/test_research.py                # fast offline check (synthetic fixture)
```

Fetching uses Hyperliquid's public `info` endpoint without keys and overwrites
the named datasets and manifest in `research/data/`; the returned record counts
and study results depend on the data and checked-out code. `--clean` first
deletes all JSON files in that directory. The research runner also replaces its
named state and audit outputs; its `--clean` deletes matching JSONL and state
files in the results directory. Preserve evidence elsewhere before either
operation. Raw default data and results are git-ignored. The tracked
`reports/path_a_summary.json` describes a historical run, not the latest run
automatically. `research/test_research.py` runs the harness twice on a
deterministic synthetic fixture, so `run_all.py` needs no fetched datasets.

## Stages

1. `HYPOTHESES` fixes each causal story before evaluating parameters.
2. Each sleeve has its own chronological 70/30 split; carry funding begins 2023-06-08. All 18 in-sample trials count toward `M`.
3. In-sample gates test the ±30% neighbourhood (edge neighbours are probes, not additional trials), doubled friction, unmodified ETH/SOL transfer, top-three-outlier removal, and minimum trade counts.
4. `xray.py` and `derive_deployment_plan` use only in-sample returns with `num_trials=M`. The one-shot holdout diagnostic never determines Stage 5 config or Canary state; no retuning follows.
5. The checked-out `RiskCore`, `SidecarEngine`, and `Forensics` replay distinct protected trend and carry diagnostics, the actual carry plan, and an isolated dual-sleeve run on a monotonic intra-day clock.

## Historical outcome (see `reports/path_a_summary.json`)

These are saved historical results, not a fresh run or evidence of a deployable strategy. No trend cell passed in-sample gates; every cell had negative mean without its three largest trades. The best-mean diagnostic was `DANGEROUS` and blocked pre-flight. Six carry cells passed; the 19.5% entry / 5.0% exit candidate had zero holdout trades in the most recent 381 days, so no out-of-sample trade evidence. Its plan uses only in-sample returns; the shared-window dual-sleeve replay was effectively trend-only.

`metrics_sha256` covers deterministic metrics only. Audit heads are run-specific integrity evidence, not reproducible byte values. Full historical results and methodology remain at `git show 4d11ea2:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`.
