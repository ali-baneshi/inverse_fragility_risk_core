# Bounded Live Research Preauthorization

Status: **not authorized; operational review remains open**
Last reviewed: **2026-12-24**

This document is a preauthorization template only. No live collector may start
from it. A future run requires explicit user approval after the corrected
24-hour protocol, source snapshot, validation results and destination are
recorded in a new machine-readable authorization.

## Fixed scope for the pending review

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

## Required gates before authorization

1. The system remains halted and no research process or service is active.
2. The 24-hour protocol and verifier pass focused and full validation.
3. Current documents contain no active 72-hour authorization claim.
4. The preserved V4-R1 archive remains classified as incomplete.
5. A fresh source snapshot, digest, host preflight and destination are recorded.
6. The user explicitly authorizes the exact run after reviewing those records.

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

No authorization ID, launch command, destination or machine-readable approval
is valid until the user explicitly approves the completed review.
