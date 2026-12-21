# Evidence inventory and retention

Summaries are historical, not automatically updated or proof of readiness. Choose an output directory, verify and securely retain evidence, and manage capacity: the runner does not rotate or purge logs, create tracked reports, or independently verify execution. `artifacts/`, `research/data/*.json`, and listed `research/results/` outputs are git-ignored; arbitrary paths may not be. `--clean` can delete evidence; consult the runbook first.

## What is available?

The [registry](registry.json) covers selected evidence, not every later
observation. The [research update](RESEARCH_UPDATE.md) records subsequent
work, assumptions, and local archive digests. Read paths below relative to
this directory unless prefixed by `research_store/` (repository root).

| Study | In Git | What else is required? |
| --- | --- | --- |
| Original synthetic closure | [Findings](FINDINGS.md) and [paired outcomes](synthetic_closure.json) | Frozen source at `a9007c4`, CPython 3.12.8 and fresh output paths for regeneration. |
| Active synthetic comparison | [Pilot](pilot-v1.json) and [confirmation](confirmation-v1.json) summaries | Group outcomes and status manifests in the local store or December ZIP. |
| Historical development | [Failed attempt](history-v1.json) and [revised study](history-v2.json) | Matching six data files, manifest, folds, state and audits. The failed attempt is not a completed backtest. |
| Legacy Path A | [Archived summary](path_a_summary.json) | Exact historical inputs are missing. Raw and protected drawdowns used different clocks; no valid intervention estimate. |
| Paper simulation | [Earlier summary](live_paper_summary.json) and [audit index](../docs/audit_runs/INDEX.md) | Local logs for independent review. Simulated accounting is not venue truth. |
| Two-boundary depth | [Eight modeled scenarios](boundaries-v1.json) | Retained levels suffice for the decimal cost test. Original responses are required for timing checks. |
| Other sensitivity and observation studies | Selected findings in the research update | Local experiment folders. These runs are outside the December ZIP. |
| Matched timing V1 | [Protocol](../research/MATCHED_PROTOCOL.md) and [all 18 comparisons](RESEARCH_UPDATE.md#matched-timing-pilot-v1) | Local `research_store/experiments/matched-v1` for verification, outside the December ZIP. All 61 slots were recorded; only 4/6 primary pairs qualified. |
| Matched timing V2 | [Protocol](../research/MATCHED_PROTOCOL_V2.md) and [comparisons, timings and digests](RESEARCH_UPDATE.md#matched-timing-v2) | Local `research_store/experiments/matched-v2` and frozen source `2ab9929`, outside the December ZIP. Only 3/6 primary pairs qualified. |
| Matched timing V3 | [Protocol](../research/MATCHED_PROTOCOL_V3.md) and [results and verification](RESEARCH_UPDATE.md#matched-timing-v3) | Local `research_store/experiments/matched-v3` and frozen source `0f4a4e9`, or the separate [V3 recovery bundle](RESEARCH_UPDATE.md#v3-recovery-bundle). All six primary pairs qualified. |

## Which verification do I need?

1. **Published records:** `python3 -m research.evidence --store research_store`
   compares four December records (pilot, confirmation and both historical
   attempts) with this checkout. It checks the pilot link and data identity,
   not every entry in the registry.
2. **Run integrity:** `python3 -m research.verify DIRECTORY` compares files
   with the run's manifest. Recognized designs also have study-specific
   checks described in the [workflow guide](../research/README.md). A result
   of `verified artifacts` means file integrity only, including for joint
   gaps and two-leg sensitivity.
3. **Regeneration:** obtain the recorded source and interpreter, inputs,
   configuration and seeds. Use a new directory. Compare deterministic
   outcomes separately from run-specific audit heads and timestamps.

For recovery, use the [December ZIP instructions](RESEARCH_UPDATE.md).
Store an independent copy of original inputs, failed attempts, source
hashes, outputs and manifests. Keep the trusted digest separately. Never
replace missing observations with a new download under the old run ID.
Check [historical privacy notes](GIT_HISTORY_PRIVACY_AUDIT.md) before
distributing a checkout or archive; excluding files from Git is not access
control.

`tests/test_hygiene.py` in `run_all.py` checks the 250-KiB tracked per-file and <1,600,000-byte non-source total limits, excludes tracked `ticks.jsonl`/`audit.jsonl`, and checks home paths in tracked JSON/Markdown. The total budget accommodates the package, regression suite and governance documents while retaining a finite bloat gate. It does not verify report accuracy, external data or untracked artifacts. Previous text: `git show 4afa9b6:reports/README.md`.
