# Research update — December 19–20, 2026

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

## Follow-up: accounting and carry sensitivity

Independent recalculation checked 35 retained curves and reconciled 11
audit checkpoints across three folds. This verifies internal consistency,
not the accuracy of the original marks. Only three diagnostic carry trades
were available (1, 0 and 2 by fold); none were deployment trades.

At 10% isolated margin, two trades hit modeled forced exits. At 25% and
50%, none did. With 25% margin, a 10 bp assumed exit spot discount yielded
trade returns on committed capital of +0.109%, +0.241% and +0.172%.
At 50 bp all three became negative. These are scenarios using synthetic
spot prices, not measured basis. Do not select margin from this sample.
Collect independently timestamped spot and perpetual quotes, mark prices
and settlement observations before testing more realistic execution.

The first attempt stopped on floating-point differences below 2e-18.
The rerun required equal opportunity counts and absolute agreement within
1e-14 on legacy returns. Its local `legs-v2/outcomes.json` SHA-256 is
`128cd4ef669ddf33e82d868826c5b6761c9bb7d180832267c47439f18444736e`.
This exploratory run is separate from the original December ZIP.

## Public observation smoke test

On December 19, 2026, the local run `research_store/experiments/observations-v1`
recorded three UBTC/USDC and BTC perpetual book pairs with 547–1,090 ms
exchange-time separation. Verification reconstructed the summaries from
stored responses. All samples shared one historical funding settlement;
the mark response supplied no independent exchange timestamp. This tests
collection, not profitability. Before calibrating the model, collect across
multiple settlement boundaries and measure coverage and synchronization
failures. This run is not in the December ZIP.

## Historical settlement coverage

The historical backfill covered 72 hourly boundaries from December 16,
2026 at 19:00 UTC through December 19 at 18:00 UTC. All 72 had a BTC
funding record and active UBTC/USDC and BTC perpetual minute bars on both
sides of the settlement minute. The latest event timestamp offset was
97 ms after the hour. The median absolute change in closing basis across
the two bars was 1.1074 bp. This is descriptive, not a funding effect:
minute closes may represent different trade times. Live quote skew and
missed requests across boundaries remain unmeasured.

The local `research_store/experiments/settlements-v1/status.json` SHA-256 is
`4c7f1c101cc616b618f9654987696ca214a5f3d19d01f76373e9ecd3b644d9f6`.
The original December ZIP predates this capture.

## Live boundary follow-up — December 20, 2026

The December 19 observations at 19:00 and 20:00 UTC both bracketed their
actual funding events. All four scheduled requests for paired books passed;
spot and perpetual exchange timestamps differed by 525–1,144 ms. The books
were not simultaneous. Two consecutive hours cannot estimate long-run
availability, and four quantities on the same books are not independent.

Modeled round-trip results in basis points of initial spot cost, after
5 bp per fill on four fills, **before funding**:

| BTC-equivalent quantity | 19:00 UTC | 20:00 UTC |
|---:|---:|---:|
| 0.001 | −20.438 | −19.794 |
| 0.01 | −20.438 | −19.980 |
| 0.1 | −20.694 | −20.525 |
| 1 | −21.289 | −21.326 |

All legs fit displayed depth in these independent scenarios. The published
funding rates were 0.116405 and 0.125 bp of funding notional. Those rates
are not account credits and have a different denominator from the table.
At one unit the modeled break-even credits were 99.7152 and 99.9950 quote
units. No orders were submitted. The observations do not support deploying
a one-settlement round trip. They do not test longer holding periods.

The collector's 39 recorded source hashes match Git revision `6c37e6d`.
The tracked `boundaries-v1.json` retains the consumed levels, timestamps
relative to each event, modeled fills and the local manifest digest. Run
`python3 -m unittest tests.test_research_infrastructure.ResearchInfrastructure.test_published_boundary_costs_from_displayed_depth`
to recalculate costs independently using decimal arithmetic. With the local
archive, regenerate using `python3 -m research.boundary_depth research_store/experiments/boundaries-v1 --evidence`.
This is separate from the December ZIP. Before further collection, freeze
the holding horizon, fee assumptions, missing-data rules and matched
non-settlement comparison windows.

## Matched timing pilot — pending

The [local protocol](../research/MATCHED_PROTOCOL.md) was committed at
`6d158f2` before launch. The collector runs from a frozen copy of `7058f99`.
It schedules six consecutive event centers from 04:00 through 09:00 UTC
on December 20, 2026, each with a control 30 minutes later. The 61 scheduled
snapshots cover 18 comparisons, not 18 independent market events. The last
scheduled snapshot is at 09:45 UTC. No interim outcomes are reported.

After completion, verify the archive before interpreting any results.
Report failed endpoints and exclusions, the number of usable pairs at
each duration, and the event return minus the control return, both after
modeled fees and before funding. Five or more usable 10-minute pairs establish
collection feasibility only. The 1- and 30-minute results are descriptive.
Do not combine the two earlier settlement hours with this sample.

## December evidence recovery

The local `research_store/december-v1.zip` contains 144 files (6,682,612
compressed archive bytes). Its SHA-256 is
`6780cc5cb55166166c4b947a4c6c3a32a5dd98e95e06c1adaeb8076b729d4075`.
Keep a copy off-host; Git does not store this ZIP. Check the digest against
this trusted checkout before extracting to a fresh directory:

```sh
sha256sum research_store/december-v1.zip
restored=$(mktemp -d)
python3 -m zipfile -e research_store/december-v1.zip "$restored"
python3 -m research.evidence --store "$restored"
python3 -m research.verify "$restored/experiments/pilot-v1"
python3 -m research.verify "$restored/experiments/confirmation-v1"
python3 -m research.verify "$restored/experiments/history-v2"
```

To rebuild from the intact local store, run
`python3 -m research.bundle --output research_store/rebuilt.zip` in a checkout
containing commit `5a61d46c3ac8778b3d16a41ebdb7d40f3aab58ca`. The exporter
checks completed-study source hashes against that revision and validates a
temporary extraction before publishing to a new path. Two local builds were
byte-identical; compression may differ on other systems. The failed historical
attempt retains its published error and metadata, not its original runner.
Restoring and recomputing summaries checks retained outcomes, not whether the
simulation model or historical assumptions are correct.
