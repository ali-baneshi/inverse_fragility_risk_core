# Historical audit: filled entry notional

On 2026-11-29, a $1,000 reservation filled as $2,000 of exposure but the core retained only $1,000, allowing further risk. Reservation-backed opening fills now require actual `filled_notional` and record the greater of execution and reserved notional until a snapshot. The adapter must settle only after no remainder is live; the core cannot undo a limit-breaching fill or independently verify execution.

The then-targeted seven tests and 11-suite runner were reported passing; a final extra regression was tested separately. Original reproduction and evidence: `git show 4d11ea2:.ai-docs/audit-log-2026-11-29-filled-entry-notional.md`.
