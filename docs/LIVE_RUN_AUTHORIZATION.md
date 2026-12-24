# Bounded Live Research Authorization

Authorization ID: `matched-v4-24h-r1-20261224`
Status: **authorized for one bounded public-data collection only**
Issued: **2026-12-24**

The user explicitly authorized this one read-only 24-hour measurement-window
collection after the review, protocol implementation and validation gates
completed. This is not production or trading approval, and it does not permit
any second run or any change to the frozen scope.

## Fixed scope

- Protocol: `research/MATCHED_PROTOCOL_V4_24H.md`, study
  `matched_timing_v4_24h`.
- Measurement window: 24 consecutive UTC event-center hours, four six-hour
  blocks, 72 comparisons and 241 distinct targets.
- Decision: every block must contain at least five complete 10-minute matched
  pairs. The alignment wait before the first target is documented separately;
  the first-to-last target measurement span is 24 hours.
- Network behavior: public read-only requests only; no orders, credentials,
  account access, retries, adaptive sampling, replacement targets, resume or
  backfill.
- Source: an immutable snapshot made from the final unsigned commit after all
  review gates pass. The exact commit, snapshot digest and Python executable
  must be recorded in the eventual authorization.
- Destination: a new, nonexistent directory under
  `research_store/experiments/`; never reuse `matched-v4-r1` or any prior run.

## Launch evidence

- Source snapshot, archive digest, host preflight and destination are recorded
  in `research_store/live_authorizations/matched-v4-24h-r1-20261224.json`.
- The frozen source snapshot is made from the final unsigned commit immediately
  before launch.
- The preserved V4-R1 archive remains incomplete and is not resumed, backfilled
  or pooled with this run.

## Interruption policy

- Automatic restart is disabled (`Restart=no`); an exit, kill, power loss,
  suspend or missed target halts the run permanently.
- Preserve the directory exactly as found, including partial slots and any
  `failed.json`. A missing `status.json` means `incomplete / halted`.
- Do not backfill, replace slots, alter the schedule, pool runs or interpret a
  partial archive as a result.

## Verification gate

Before completion, use `--status` only. After `status.json` exists, verify from
the frozen source snapshot with the eventual run directory:

```sh
cd research_store/SOURCE_SNAPSHOT
/usr/bin/python3 -E -s -B -m research.matched_v4_24h --status ../experiments/NEW_DIRECTORY
/usr/bin/python3 -E -s -B -m research.verify ../experiments/NEW_DIRECTORY
```

The second command must report `verified matched V4-24h windows`; otherwise the
archive is not interpretable. Preserve the source snapshot, authorization,
completion-manifest digest and verifier output together.

This authorization is void for a changed protocol, source snapshot, host,
destination or second run. Any further collection requires a new review and
explicit authorization.
