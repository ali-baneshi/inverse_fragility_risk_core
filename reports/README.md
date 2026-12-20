# Reports — historical summaries and retention

Summaries are historical, not automatically updated or proof of readiness. Choose an output directory, verify and securely retain evidence, and manage capacity: the runner does not rotate or purge logs, create tracked reports, or independently verify execution. `artifacts/`, `research/data/*.json`, and listed `research/results/` outputs are git-ignored; arbitrary paths may not be. `--clean` can delete evidence; consult the runbook first.

See `registry.json` for evidence status. Historical raw and protected drawdowns used different clocks; do not use them to estimate an intervention effect.

Tracked summaries:

- `boundaries-v1.json`: two live settlement pairs and the displayed levels used for modeled fills. See `RESEARCH_UPDATE.md` for limitations.

- `FINDINGS.md` and `synthetic_closure.json`: registered cash-versus-1× study, frozen code at `a9007c4`.

- `path_a_summary.json`: Path A 5-stage real-data study.
- `live_paper_summary.json`: public-data paper session.

`tests/test_hygiene.py` in `run_all.py` checks the 250-KiB tracked per-file and <1,600,000-byte non-source total limits, excludes tracked `ticks.jsonl`/`audit.jsonl`, and checks home paths in tracked JSON/Markdown. The total budget accommodates the package, regression suite and governance documents while retaining a finite bloat gate. It does not verify report accuracy, external data or untracked artifacts. Previous text: `git show 4afa9b6:reports/README.md`.
