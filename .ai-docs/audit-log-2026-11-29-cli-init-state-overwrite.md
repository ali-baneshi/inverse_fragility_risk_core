# Audit: CLI initialization overwrote existing risk state

- Local time: 2026-11-29T12:27:11+03:30
- Area: `cmd_init` and `_atomic_write` in `cli.py`.
- Historical context: the previous audits fixed ambiguous exchange outcomes, completed-trade accounting, and opening-fill notional. This audit preserves the existing fail-closed fault, Canary, reservation, and sidecar checkpoint behavior.

## Finding and skepticism checks

`cli.py init` used the atomic replacement writer even when its state path already existed. A second initialization succeeded and erased a persisted sticky fault and Canary probation. After a fresh snapshot, the reset state approved a $3,000 order that the original fault-halted state would have blocked. The same command also replaced a sidecar-managed file and removed its `_sidecar` checkpoint. A sidecar restarted with the original audit correctly detected the missing checkpoint, but `cli.py eval` then accepted the replacement as ordinary CLI state and approved new risk.

This is not an audit-chain verification failure or the earlier missing-reservation restart bug: initialization destroyed the saved state before either recovery path could enforce its existing protections. Atomic replacement prevented torn files but did not prevent destructive replacement. An existence check before replacement would still permit concurrent initializers to race.

## Decision and trade-offs

Initialization writes and fsyncs a same-directory temporary file and atomically links it to the requested destination without replacing any existing path. Existing files, directories, and symlinks are refused; no force option was added. The temporary file is unlinked and the containing directory is fsynced after publication. Other uses of the existing atomic writer retain replacement behavior.

This requires same-directory hard-link support. If directory fsync fails after publication, the command reports failure but deliberately leaves the complete published file in place; an operator must inspect it before retrying. This narrowly scoped change does not add a process-wide sidecar lock, and initialization must not run concurrently with a sidecar starting on the same new path.

## Verification

- Before the fix, `python3 -m unittest -v test_cli_init_safety` failed because repeated initialization returned success for a fault-halted state.
- After the fix, the targeted suite passed seven tests covering new state creation, fault and Canary preservation, sidecar checkpoint and reservation preservation, malformed files, symlinks and directories, concurrent initializers, and failures before and after publication.
- `python3 run_all.py` passed all 11 verification suites, including the 5,000-step invariant fuzzer and the new CLI tests.
- `git diff --check` passed.
