# Reports — historical summaries and retention

Summaries are historical, not automatically updated or proof of readiness. Choose an output directory, verify and securely retain evidence, and manage capacity: the runner does not rotate or purge logs, create tracked reports, or independently verify execution. `artifacts/`, `research/data/*.json`, and listed `research/results/` outputs are git-ignored; arbitrary paths may not be. `--clean` can delete evidence; consult the runbook first.

Tracked summaries:

- `path_a_summary.json`: Path A 5-stage real-data study.
- `live_paper_summary.json`: public-data paper session.

`tests/test_hygiene.py` in `run_all.py` checks the 250-KiB tracked per-file and <1,600,000-byte total limits, excludes tracked `ticks.jsonl`/`audit.jsonl`, and checks home paths in tracked JSON/Markdown. The total budget accommodates the package, regression suite and governance documents while retaining a finite bloat gate. It does not verify report accuracy, external data or untracked artifacts. Previous text: `git show 4afa9b6:reports/README.md`.
