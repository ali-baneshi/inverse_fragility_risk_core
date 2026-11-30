# Historical case study: filled entries and exposure

Previously an entry fill released its in-flight reservation without adding the filled position to the core's exposure view. A subsequent approval before the next snapshot could therefore ignore that position. The historical reproduction used a $10,000 sleeve, $2,000 cushion and 4% volatility: two $3,000 approvals looked safe individually while combined exposure breached both modeled price-survival and structural checks. The old fuzzer compared against the same incomplete internal view and missed the error.

The fix adds the settled position immediately, conservatively using the greater of reserved and filled notional; a later snapshot replaces that view. A partial close can retain prior notional until the next snapshot. These are accounting representations, not independently verified venue positions or guaranteed loss bounds. The core and paper broker are not atomically persisted together.

The complete historical reproduction, implementation notes and then-observed verification are preserved at `git show 2bd50f4f2f4d6c94c35b1e1c37605ac3218e2022:docs/07_FIX_ENTRY_FILL_POSITION_TRACKING.md`. The current contract and limitations are in `docs/05_API_CLI_AND_OPERATIONS_GUIDE.md`.
