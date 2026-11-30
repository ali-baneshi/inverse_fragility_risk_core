# Historical audit: competing sidecars

On 2026-11-29, two independent sidecars each approved $3,000 from the same state, exceeding a $3,000 structural cap and forking the audit chain. Engines now hold advisory locks on canonical state and audit paths until closed; this requires cooperating processes and reliable shared `flock`, and does not protect hard-link aliases or uncooperative writers.

The then-targeted seven tests, 11-suite runner and 46 Foundry tests were reported passing. Original reproduction, limitations and verification: `git show 4d11ea2:.ai-docs/audit-log-2026-11-29-sidecar-split-brain.md`.
