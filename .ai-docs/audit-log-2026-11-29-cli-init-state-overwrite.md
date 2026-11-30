# Historical audit: CLI state overwrite

On 2026-11-29, repeated `cli.py init` erased existing fault, Canary and sidecar checkpoint state. A historical reproduction then approved $3,000 against a previously fault-halted sleeve. Initialization was changed to publish via same-directory hard link without replacing existing paths; an fsync error after publication remains ambiguous. Subsequent ownership locks add protection against cooperating sidecars.

The then-targeted seven tests and 11-suite runner were reported passing. This historical result does not verify current behavior. Original reproduction, trade-offs and verification: `git show 4d11ea2:.ai-docs/audit-log-2026-11-29-cli-init-state-overwrite.md`.
