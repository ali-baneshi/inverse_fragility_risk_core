# Path A — Real-Data Structural-Edge Research

`inverse_fragility/risk_core.py` does not import this harness. It calls the checked-out, unfrozen `SidecarEngine` in-process, not over HTTP.

## Synthetic research closure

`PREREGISTRATION.md` fixes the separate offline synthetic study;
`../reports/FINDINGS.md` contains its results and exact reproduction and
comparison commands, and `../reports/synthetic_closure.json` retains all paired
paths. With CPython 3.12.8, run `python3 -m research.synthetic_closure --output
<new-output.json>` to generate a result without fetching data; the command
refuses to overwrite an existing file. All three registered plans block before
trading, so their gated outcomes are no-trade cash. This is a simulation result,
not evidence of a live edge or a loss guarantee. The Path A summary described
below is historical evidence with missing original inputs, not a reproduction
of this synthetic study.

## Reproduce

```bash
python3 -m research.fetch_public_data            # fresh public snapshot + SHA-256 manifest
python3 -m research.strategy_research            # full 5-stage study
python3 -m research.test_research                 # fast offline checks (synthetic fixture)
```

Fetching uses Hyperliquid's public `info` endpoint without keys and overwrites named datasets and manifest in `research/data/`; `--clean` first deletes **all JSON files** there. The runner overwrites named state/audit outputs; its `--clean` deletes matching JSONL and state files in the results directory. Preserve evidence first. Default raw data/results are ignored, but older datasets remain in Git history. Their six candle/funding hashes do not match `reports/path_a_summary.json`; those blobs do not establish its inputs. Counts and outcomes depend on data and code. The offline test runs twice on a deterministic synthetic fixture; `run_all.py` needs no fetched data.

Downloads are validated before replacing dataset files; the study checks the nonempty snapshot manifest and dataset integrity before replay. A new fetch is a new dataset, not a reproduction of the archived summary. Retain inputs, manifest, code revision and invocation for any new claim.

Each dataset is replaced separately. An interrupted refresh can leave files
inconsistent with the previous manifest; verification rejects that snapshot,
but the previous complete dataset is not restored automatically.

Funding observations are grouped into half-open UTC days and require one
record in each of the 24 UTC hour buckets. An incomplete day while carry is
open aborts generation or replay; unknown funding is not treated as zero.
The daily model does not establish whether an entry exactly at a settlement
timestamp receives that payment. In-sample selection uses only in-sample bars
and closes remaining exposure at the final in-sample close; out-of-sample
signals retain earlier history but exclude split-spanning trades. These
conventions can change metrics relative to archived results.

## Stages

1. `HYPOTHESES` fixes causal stories before parameter evaluation.
2. Sleeves use chronological 70/30 splits; carry funding starts 2023-06-08. All 18 in-sample trials count toward `M`.
3. In-sample gates test ±30% neighbours (edge neighbours are probes, not extra trials), doubled friction, unmodified ETH/SOL transfer, top-three-outlier removal and minimum trade counts.
4. `xray.py` and `derive_deployment_plan` use in-sample returns with `num_trials=M`. One-shot holdout does not determine Stage 5 config or Canary state; no retuning follows.
5. `RiskCore`, `SidecarEngine` and `Forensics` replay protected trend/carry diagnostics, the actual carry plan and an isolated dual-sleeve run on a monotonic intraday clock.

## Historical outcome (see `reports/path_a_summary.json`)

No deployable strategy is established. No trend cell passed in-sample; all had negative mean without the top three trades. The best-mean diagnostic was blocked as `DANGEROUS`. Six carry cells passed, but the 19.5% entry / 5.0% exit candidate had zero holdout trades in 381 days. Its plan used in-sample returns; the shared-window dual-sleeve replay was effectively trend-only.

`metrics_sha256` covers deterministic metrics only; audit heads are run-specific, not reproducible byte values. Previous research text: `git show 4afa9b6:research/README.md`; full historical results and methodology: `git show 4d11ea2:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`.
