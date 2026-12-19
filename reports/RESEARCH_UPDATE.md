# Research update — December 19, 2026

## Decision

Do not promote a strategy. The kernel reduced mean maximum drawdown in the
specified synthetic comparison, but the evidence does not establish that it
preserves growth. Historical deployment did not participate.

## Paired synthetic study

The clustered pilot and confirmation each used 30 independently calibrated
groups of 100 paired 252-day paths. The pilot selected the minimum 30 groups;
none passed the deployment screen. In confirmation 5 of 30 passed. The
unscreened kernel made 754,868 resize and 1,132 canary decisions. Comparing
that kernel with the fixed fraction matched on **training** exposure:

| Confirmation endpoint | Kernel minus matched | Hierarchical 95% interval |
|---|---:|---:|
| Maximum drawdown (percentage points) | −0.5616 | [−0.7624, −0.3190] |
| Daily log growth | +0.00000225 | [−0.00000493, +0.00001049] |

Mean drawdowns were 14.1171% and 14.6787%. The growth interval crosses zero,
so the joint test is **inconclusive**. These are simulated results, not a
live forecast. The 3,000 paths are not 3,000 independent calibrations.
The protocol was local, not independently timestamped. Source hashes in the
summaries describe working files at execution; the base Git revision alone
does not identify those files. Do not tune on these outcomes.

## Historical development

The first attempt stopped on missing funding during exposure on July 2,
2023. The revised exploratory study began training August 16, 2024 after
the last initial training gap across assets. Both sleeves stayed in cash
in all three expanding 90-day evaluation folds from December 24, 2025 to
September 19, 2026. Zero drawdown here is not evidence of protection.
The final September 20–December 18, 2026 window was reserved by this runner;
overlap with prior work precludes calling this an independent blind test.
Carry uses simplified funding and basis costs, not full two-leg liquidation.

## Evidence and next decision

See `registry.json` for summary hashes, `../research/ACTIVE_PROTOCOL.md`
for endpoints and `../research/README.md` for commands. Only summaries are
tracked for these runs. Raw inputs, group outcomes, audits and manifests
remain local in `research_store/`; verification requires those files.
Archive them externally before relying on reproducibility. Freeze a new
protocol before any sensitivity or prospective evaluation. Require independent
broker reconciliation and explicit leg-level economics before deployment.
