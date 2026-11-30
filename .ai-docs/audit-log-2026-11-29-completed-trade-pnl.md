# Historical audit: completed-trade PnL

On 2026-11-29, a completed close could be rejected because its final fill's PnL had the opposite sign from the complete trade. The historical reproduction closed three short units at a $15 gain and seven at a $7 loss. The optional `trade_realized_pnl` now supplies whole-trade PnL for sign validation while the current fill alone changes equity; the adapter's aggregate is not independently verified.

The then-targeted five tests and 11-suite runner were reported passing. Original cases, limitations and verification: `git show 4d11ea2:.ai-docs/audit-log-2026-11-29-completed-trade-pnl.md`.
