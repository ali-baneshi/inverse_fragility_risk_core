# Historical audit: ambiguous order outcomes

On 2026-11-29, an exchange accepted a simulated $3,000 order and then raised a generic error; the adapter released its reservation and allowed a second $3,000 against a $3,000 cap. Only a definitive `ExchangeOrderRejectedError` now releases a reservation; other exceptions retain it and halt for reconciliation. This trades availability for safety and does not itself verify venue status or ensure durable embedding.

The then-targeted four tests and 11-suite runner were reported passing. Original reproduction, trade-offs and verification: `git show 4d11ea2:.ai-docs/audit-log-2026-11-29-order-outcomes.md`.
