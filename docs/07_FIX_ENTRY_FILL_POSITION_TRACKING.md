# Historical case study: filled entries and exposure

An entry fill once released its reservation without adding the position to core exposure, so approvals before the next snapshot ignored it. In a $10,000 sleeve with $2,000 cushion and 4% volatility, two $3,000 approvals appeared safe separately but together breached modeled price-survival and structural checks. The fuzzer reused that view and missed it.

On fill, the fix adds max(reserved, filled) notional until the next snapshot. Partial closes can retain prior notional until then. These exposures do not verify venue positions or bound losses. Core and paper-broker persistence is not atomic.

Full reproduction, implementation notes and then-observed verification: `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/07_FIX_ENTRY_FILL_POSITION_TRACKING.md`. Current contract and limitations: `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.
