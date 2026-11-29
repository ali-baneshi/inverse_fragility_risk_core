# Audit: concurrent sidecars bypassed risk reservations

- Local time: 2026-11-29T12:43:55+03:30
- Area: `SidecarEngine` ownership in `sidecar.py`, CLI state access, and paper/research cleanup.
- Historical context: the previous audits fixed ambiguous submissions, completed-trade PnL, opening-fill exposure, and destructive CLI initialization. The initialization audit explicitly left concurrent sidecar ownership unresolved. This change preserves the existing reservation, checkpoint, fault, and create-only initialization decisions.

## Finding and skepticism checks

`SidecarEngine` used an instance-local thread lock but had no ownership across instances or processes. Two engines loaded the same $10,000 state and each received a valid empty snapshot. Both approved a $3,000 order against the same 30% structural limit, leaving only one reservation in the last state write; their audit entries also forked the hash chain. Both approvals were returned successfully before restart could detect the corrupted chain. The reproduction used completed local requests, not an ambiguous exchange outcome or a missing entry fill.

Atomic replacement prevents torn state files but does not serialize independent in-memory books. Startup hash verification likewise cannot prevent two already-started writers. Different state files sharing one audit also corrupt the chain, while the same state paired with different audits still duplicates risk. CLI initialization and paper/research cleanup can otherwise mutate files while an owner is running.

## Decision and trade-offs

Engines now hold nonblocking exclusive advisory locks for both canonical paths from before loading until explicit close, including failed initialization and shutdown. CLI state operations and the paper/research cleanup paths use the same locks. The engine rejects calls after closure, and symlink paths resolve to their targets so atomic replacement cannot silently change the lock identity. Persistent sibling lock files are never removed by normal cleanup. Existing restart tests now close the previous owner first.

This chooses temporary unavailability over duplicate approvals and requires callers to close in-process engines. Advisory locks cover cooperating processes using a filesystem with reliable shared `flock`; they cannot protect against uncooperative writers, lock-file deletion, separate copies, or hard-link aliases. State and audit names ending in `.lock` are rejected to prevent collision with ownership files. No distributed coordinator, order registry, audit format change, or state migration was added.

## Verification

- Before the fix, `python3 -m unittest -v test_sidecar_ownership` failed because the second engine started successfully. A separate direct reproduction approved $6,000 total and produced an invalid audit chain.
- After the fix, the seven targeted tests passed, covering same-process and cross-process contention, state and audit ownership independently, partial lock-acquisition cleanup, process termination, initialization failure, symlink aliases, CLI access, closed engines, and cleanup protection. The surviving owner retained its reservation and valid audit chain.
- `python3 run_all.py` passed all 11 suites, including the 5,000-step invariant fuzzer, hardening, fault injection, and offline research replay. The final additional partial-acquisition assertion passed in the targeted run.
- `/home/manjaruhp/.foundry/bin/forge test` passed all 46 Solidity tests. The unrelated `forge` executable earlier on `PATH` is not Foundry.
- `git diff --check` passed before staging.
