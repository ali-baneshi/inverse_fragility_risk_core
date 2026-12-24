# Bounded Live Research Authorization

Authorization ID: `matched-v4-r2-20261224`
Status: **authorized for one bounded public-data collection only**
Issued: **2026-12-24**

This is an authorization for a read-only research collection, not a production
or trading approval. It permits one fresh `matched_timing_v4` run after the
committed source snapshot and machine-readable launch record are created.

## Fixed Scope

- Protocol: `research/MATCHED_PROTOCOL_V4.md`, with the inherited V3 protocol;
  the V4 digest is checked by `research.matched_v4.specification()`.
- Study: 72 consecutive UTC event-center hours, 721 distinct targets, twelve
  six-hour blocks, and the all-block five-of-six 10-minute-pair decision.
- Network behavior: public read-only requests only; no orders, credentials,
  account access, retries, adaptive sampling, replacement targets or resume.
- Source: an immutable snapshot made from the final unsigned commit immediately
  before launch. The exact commit, snapshot digest and Python executable are
  recorded in the run's `authorization.json`.
- Destination: a new, nonexistent directory under
  `research_store/experiments/`; never reuse `matched-v4-r1` or another run.

## Interruption Policy

- Automatic restart is disabled (`Restart=no`); the process is not resumed if
  it exits, is killed, loses power, or misses targets.
- Preserve the directory exactly as found, including any `failed.json`, partial
  slots and logs. A missing `status.json` means `incomplete / halted`.
- Do not backfill, replace slots, alter the schedule, pool runs or interpret a
  partial archive as a result.

## Verification Gate

Before completion, use `--status` only. After `status.json` exists, verify from
the frozen source snapshot with:

```sh
cd research_store/SOURCE_SNAPSHOT
/usr/bin/python3 -E -s -B -m research.matched_v4 --status ../experiments/matched-v4-r2-20261224
/usr/bin/python3 -E -s -B -m research.verify ../experiments/matched-v4-r2-20261224
```

The second command must report `verified matched V4 windows`; otherwise the
archive is not interpretable. Preserve the source snapshot, `authorization.json`,
the completion manifest digest and the verifier output together.

## Exit Condition

This authorization is void for any second run, a changed protocol, a changed
source snapshot, a new host, or a new destination policy. Any further live
collection requires a new review checkpoint and explicit authorization.
