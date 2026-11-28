# Reports — compact, dated, verified summaries

This directory holds **only compact, dated summaries** of verified runs. Raw
run artifacts (`ticks.jsonl`, `audit.jsonl`, `state.json`, `run.log`) and raw
historical datasets (`research/data/*.json`) are ephemeral: they are generated
locally, verified with `forensics.py` and SHA-256, summarised here, and then
purged. They are git-ignored so the repository stays small and fast.

Retention policy:

- Every fresh run writes raw files to a git-ignored location (`artifacts/` for
  live paper runs, `research/data/` + `research/results/` for Path A).
- Verification (`forensics.py`, tamper test, SHA-256 digests) runs on the raw
  files.
- A single compact summary (< 25 KB, no absolute paths) is written here with the
  UTC + local timestamp, exact command/parameters, key metrics, forensics
  breakdown, head hash, and the SHA-256 digests of the verified raw files.
- The bulky raw files are then deleted (or left git-ignored and cleaned before
  committing).

Tracked summaries:

- `path_a_summary.json` — latest Path A real-data 5-stage study.
- `live_paper_summary.json` — latest live public-data paper session.

`test_hygiene.py` (wired into `run_all.py`) enforces that no tracked file
exceeds 250 KB, that no raw logs are tracked, that no home-directory
absolute paths leak into tracked JSON/Markdown, and that the whole tracked
working tree stays under 1 MB.
