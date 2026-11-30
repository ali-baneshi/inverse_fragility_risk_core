# Reports — historical summaries and retention

The tracked summaries describe particular past runs; they are not updated by
every new run and do not establish the current system's readiness. The operator
must choose an output directory, verify and retain its raw evidence, and manage
disk capacity. The runner does not automatically rotate or purge logs, create a
tracked report, or independently verify exchange execution. `artifacts/`,
`research/data/*.json`, and the listed `research/results/` outputs are
git-ignored, but an arbitrary user-selected output directory need not be.
The `--clean` options can delete prior evidence; see the relevant runbook before
using them. Retain raw evidence securely for as long as the evaluation requires.

Tracked summaries:

- `path_a_summary.json` — a historical Path A real-data 5-stage study.
- `live_paper_summary.json` — a historical public-data paper session.

`test_hygiene.py` (wired into `run_all.py`) enforces that no tracked file
exceeds 250 KiB, that no files named `ticks.jsonl` or `audit.jsonl` are tracked,
that no home-directory
absolute paths leak into tracked JSON/Markdown, and that the whole tracked
working-tree file total is below 1,200,000 bytes. It does not verify the factual
accuracy of all reports, the integrity of external data, or untracked artifacts.
