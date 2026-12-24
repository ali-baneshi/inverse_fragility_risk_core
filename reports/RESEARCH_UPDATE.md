# Research update — December 19–24, 2026

## Decision

Do not promote a strategy. The kernel reduced mean maximum drawdown in the
specified synthetic comparison, but the evidence does not establish that it
preserves growth. Historical deployment did not participate. The first two
matched timing runs missed their primary coverage threshold. V3 passed for
one six-hour window. The [V4 interruption](#matched-timing-v4-interruption)
left reliability across days unresolved. The [offline clock rehearsal](#clock-rehearsal-v1)
passed for 24 hours but did not test network access or market data.
The [V4-R1 replication](#matched-timing-v4-r1-launch) was a separate attempt;
it was halted on December 24, 2026 after 245 of 721 targets and remains an
incomplete archive with no coverage decision.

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
This is separate from the December ZIP. The subsequent pilot fixed its
horizons, fees, missing-data rules and controls before collection.

## Matched timing pilot V1

The [local protocol](../research/MATCHED_PROTOCOL.md) was committed at
`6d158f2` before launch. The collector ran from a frozen copy of `7058f99`
on December 20, 2026, from the first scheduled slot at 03:45 UTC through
the last at 09:45 UTC. **Archive verification passed; collection feasibility
did not.** Only four of six 10-minute pairs qualified; five were required.
The two earlier settlement hours are not part of this study.

Each cell is the event return minus the return around a control centered
30 minutes later, in basis points of each window's initial spot cost.
Both model 0.01 BTC long spot and short perpetual, with four displayed-depth
fills at 5 bp per fill, before funding. Positive favors the event. Letters
refer to excluded slots below, not zero returns. Means use unrounded values.

| Event center (UTC) | 1 min | 10 min (primary) | 30 min | Observed event rate (fraction) |
| --- | ---: | ---: | ---: | ---: |
| 04:00 | −0.452204 | −0.765178 | −1.068301 | 0.0000106682 |
| 05:00 | C | B | A | — |
| 06:00 | F | D, E | −3.073723 | 0.0000081799 |
| 07:00 | G | +0.025688 | −3.339995 | 0.0000125 |
| 08:00 | +0.390247 | −2.327235 | −3.101843 | 0.0000125 |
| 09:00 | H, I | +2.789433 | −1.456024 | 0.0000125 |
| Complete pairs | 2/6 | 4/6 | 5/6 | |
| Mean (bp) | −0.030978 | −0.069323 | −2.407977 | |

Rates are from complete pairs only; none qualified at 05:00. A published
rate is not an account credit. The 1- and 30-minute windows are descriptive,
not substitutes for the primary comparison. Shared observations, overlapping
windows, missing pairs and a control that always follows the event limit
interpretation. These results establish neither causality nor profitability.

### Exclusions and capture timing

Of 61 unique slots, 52 passed, six exceeded the 10,000 ms capture limit
and three requests failed. These nine slots excluded seven of 18 comparisons.
Slot A served as both event exit and control entry in the same 30-minute
pair. Count it once for timing. Durations are wall-clock milliseconds.

| ID | Target UTC | Spot | Perp | Context | Funding | Span or error |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| A | 05:15:00 | 5654 | 1640 | 2485 | 516 | 10295 |
| B | 05:25:00 | 10438 | 1742 | 3276 | 1126 | 16582 |
| C | 05:30:30 | 1059 | 409 | 16590 | 408 | 18466 |
| D | 05:55:00 | 6232 | 416 | 3511 | 484 | 10643 |
| E | 06:05:00 | 3956 | 801 | 2706 | 11172 | 18635 |
| F | 06:29:30 | — | — | — | — | `gaierror` |
| G | 06:59:30 | — | — | — | — | `TimeoutError` |
| H | 09:00:30 | 5387 | 716 | 21083 | 919 | 28105 |
| I | 09:30:30 | — | — | — | — | `TimeoutError` |
| Median (58 timed slots) | | 1152 | 463.5 | 1017 | 489.5 | 3263 |
| Maximum | | 10438 | 1742 | 21083 | 11172 | 28105 |

The span runs from spot send through funding receipt, including gaps.
The slowest stage varied. V1 retained no stage or partial timings on request
failure. These data cannot separate connection setup, network, server or
local delays. No failed slot was replaced.

Retain the complete local `research_store/experiments/matched-v1` directory
separately from the December ZIP. Its `status.json` SHA-256 is
`4b4a4196f04ba942bde0bc01736805098f0f66141d502c6a5899f3de7af7ab6e`.
Compare that digest before [offline verification](../research/README.md#matched-timing-pilot).
The decimal audit recomputes modeled costs and differences but uses the
main verifier's endpoint exclusions. Neither authenticates the venue clock.

## Matched timing V2

**Archive verification passed; collection feasibility failed.** Three of
six primary 10-minute pairs qualified, below the required five. Of 61
unique targets, none was missed, 56 returned all four responses and 51
passed endpoint checks. Ten rejected targets excluded seven comparisons.

As in V1, differences are event minus later control in bp after modeled
fees, before funding. Letters identify exclusions, not zero returns.
Means use unrounded paired differences. Rates are fractions from complete
pairs only, not payments. No duration qualified at 15:00.

| Event center (UTC) | 1 min | 10 min (primary) | 30 min | Observed event rate |
| --- | ---: | ---: | ---: | ---: |
| 11:00 | −2.570362 | −0.001926 | +1.994002 | −0.0000036507 |
| 12:00 | A | −0.208719 | +1.331345 | −0.0000012449 |
| 13:00 | +1.478312 | B | −0.124852 | +0.0000004811 |
| 14:00 | +0.813037 | C | +2.849065 | +0.0000125 |
| 15:00 | D | E, G | F | — |
| 16:00 | H, I, J | −0.648570 | −2.469163 | −0.0000008748 |
| Complete pairs | 3/6 | 3/6 | 5/6 | |
| Mean (bp) | −0.093004 | −0.286405 | +0.716079 | |

The 1- and 30-minute results are descriptive. The positive 30-minute
mean is not a substitute for primary coverage or evidence of profitability.
Shared targets, time trends and missing observations limit interpretation.

### V2 exclusions and timing

| ID | Target UTC | First failing check | Additional observed violation |
| --- | --- | --- | --- |
| A | 12:29:30 | Context timeout | — |
| B | 13:35:00 | 16,444 ms span | — |
| C | 14:25:00 | 16,357 ms span | 3,765 ms book skew |
| D | 15:00:30 | 12,302 ms span | — |
| E | 15:05:00 | Context timeout | — |
| F | 15:15:00 | 20,967 ms span | 8,203 ms skew; 7,827 ms spot age |
| G | 15:35:00 | 2,097 ms book skew | — |
| H | 16:00:30 | Context timeout | — |
| I | 16:29:30 | Spot timeout | — |
| J | 16:30:30 | Context timeout | — |

The span is wall-clock time from spot send through funding receipt.
F served as both event exit and control entry; count it once. Additional
violations are diagnostics from the raw timestamps, not extra exclusions.
In particular, both the 14:00 and 15:00 primary comparisons had excessive
skew independently of context latency.

Monotonic durations in seconds (median / maximum), rounded to milliseconds.
A stage success means a response returned, not that the slot qualified.
All five interruptions were `TimeoutError`. No subsequent stage ran after
a failed request.

| Stage | Attempts | Successful | Success seconds | Failed | Failure seconds |
| --- | ---: | ---: | ---: | ---: | ---: |
| Spot | 61 | 60 | 1.375 / 15.746 | 1 | 23.421 / 23.421 |
| Perpetual | 60 | 60 | 0.501 / 4.904 | 0 | — |
| Context | 60 | 56 | 1.120 / 9.424 | 4 | 22.825 / 30.369 |
| Funding | 56 | 56 | 0.511 / 2.171 | 0 | — |
| Entire sequence | 61 | 56 | 4.030 / 20.967 | 5 | 26.522 / 32.888 |

Context supplies the mark and indicative rate, neither used in the
matched return or settled funding comparison. Omitting that request is a
prospective reliability test, not a correction to V2. Failed requests
do not reveal how a subsequent funding request would have behaved.
These timings cannot identify the underlying network or venue cause.

### V2 provenance and verification

The [V2 protocol](../research/MATCHED_PROTOCOL_V2.md) was frozen before the
runner was completed. On December 20, 2026 at 10:15:00.743 UTC, the read-only
collector launched from an export of `2ab992921d6bc3e380de76bb11324c3e80dc5097`.
All 47 source hashes matched that revision. The export is isolated from
the parent Git checkout, so its recorded revision is null. The launch
record is local, not an independent timestamp or a completion claim.

The 61 targets spanned 10:45–16:45 UTC (14:15–20:15 Tehran). No automatic
restarts were enabled. Preserve V2 separately from V1 and the December ZIP.
The final `status.json` SHA-256 is
`c7c7bc01f3f3d3a11dabbd041fee97579ad7abb6804201e27ecd8c5321985852`.

Launch SHA-256 digests, separate from the final manifest:

| File | SHA-256 |
| --- | --- |
| `specification.json` | `028c7b3b4c39066419e8d46f0a7f3b96400b659f01ba45b66f5e3b28eeb58848` |
| `provenance.json` | `c627b4dd6673ee379c90a2e3f55ec960a0f177b6655ea4336c99326a17c0ccd4` |
| `metadata.json` | `42cfdfb55ade7e1cbf08c9fa53bc4fe2237b7a76c2450e04802c116bf188a718` |

From the repository root, verify the completed archive using the frozen source:

```sh
(cd research_store/source-2ab9929 && /usr/bin/python3 -E -s -B -m research.verify ../experiments/matched-v2)
```

See [V2 operations](../research/README.md#matched-v2-operations) for
interpretation and retention requirements.

## Matched timing V3

**Archive verification and collection feasibility passed.** All six
10-minute pairs qualified (five required). Of 61 unique scheduled targets,
none was missed, 60 returned all three responses and 59 passed endpoint
checks. Fifteen of 18 pairs qualified. Do not pool these hours with V1 or V2.

Each difference is event minus the later control in bp, after modeled
fees and before funding. Positive favors event timing. Rates are fractions,
not credited payments. Means use unrounded differences; letters are
exclusions, never zero returns.

| Event center (UTC) | 1 min | 10 min (primary) | 30 min | Observed event rate |
| --- | ---: | ---: | ---: | ---: |
| 18:00 | +1.042451 | +0.487723 | A | +0.0000125 |
| 19:00 | −0.727436 | +0.678819 | −0.636590 | +0.0000125 |
| 20:00 | +0.358984 | −2.360935 | B | +0.0000125 |
| 21:00 | −0.425739 | +2.379011 | B | +0.0000125 |
| 22:00 | +3.142446 | −1.618719 | +1.782385 | +0.0000125 |
| 23:00 | −1.317377 | −3.546949 | +0.691477 | −0.0000041999 |
| Complete pairs | 6/6 | 6/6 | 3/6 | |
| Mean (bp) | +0.345555 | −0.663508 | +0.612424 | |

- **A, 17:45 UTC:** the spot request timed out. No later stage ran.
- **B, 20:45 UTC:** the 13,919 ms wall-clock span exceeded 10,000 ms.
  This was both the 20:00 control exit and the 21:00 event entry at
  30 minutes. Count it once for timing and twice for pair exclusions.

Monotonic durations in seconds, rounded to milliseconds. Success here
means a response returned, not that the observation qualified.

| Stage | Attempts | Successful | Success median / max | Failed | Failure median / max |
| --- | ---: | ---: | ---: | ---: | ---: |
| Spot | 61 | 60 | 1.055 / 12.896 | 1 | 20.304 / 20.304 |
| Perpetual | 60 | 60 | 0.424 / 1.683 | 0 | — |
| Funding | 60 | 60 | 0.496 / 3.335 | 0 | — |
| Entire sequence | 61 | 60 | 2.070 / 13.919 | 1 | 20.304 / 20.304 |

V3 ran at different hours than V2; the change in coverage cannot be
attributed solely to dropping context. The primary mean was negative.
Neither descriptive horizon replaces it, and none establishes an economic
effect, actual execution or profitability.

### V3 provenance and verification

The [three-request protocol](../research/MATCHED_PROTOCOL_V3.md) was frozen
in `a109334`. The read-only collector launched on December 20, 2026 at
17:00:21.196 UTC from an export of `0f4a4e951a5887f2f35c227070a4b5e2912b98bb`.
All 49 recorded source files matched that commit. Git discovery was
isolated from the parent repository, so the recorded revision is null.
These records are local, not independently timestamped.

The targets spanned 17:45–23:45 UTC on December 20 (21:15 December 20
through 03:15 December 21 in Tehran). The final `status.json` SHA-256 is
`094979c43ad1f35fff5e9bf76c0f1c2646a41605136408d2b775ef57fb3fe9a4`.

| Launch file | SHA-256 |
| --- | --- |
| `specification.json` | `4cfb577d4a9325a6e03bd59d0a30698cf39aad0a603c0d1166e09a4d78630138` |
| `provenance.json` | `9c763778b18ee9d3572497695d9eb7b70dc29976347035fb38ea41630330d433` |
| `metadata.json` | `42cfdfb55ade7e1cbf08c9fa53bc4fe2237b7a76c2450e04802c116bf188a718` |

Verify the completed archive from the repository root:

```sh
(cd research_store/source-0f4a4e9 && /usr/bin/python3 -E -s -B -m research.verify ../experiments/matched-v3)
```

See [V3 operations](../research/README.md#matched-v3-operations) for the
difference between a recorded target and a valid comparison.

### V3 recovery bundle

The separate local `research_store/matched-v3.zip` contains 66 evidence
files and the 49 source files named in provenance, not the entire Git
checkout. Its size is 295,191 bytes; its SHA-256 is
`77d6b7de3383fb1e67022a1220b960b00412f46fadda6e6f454fa4b4c382096b`.
Copy it off-host separately. The ZIP is not in Git. Verify its digest
against this trusted record **before** extracting or running any code:

```sh
(
  set -e
  echo '77d6b7de3383fb1e67022a1220b960b00412f46fadda6e6f454fa4b4c382096b  research_store/matched-v3.zip' | sha256sum -c -
  restored=$(mktemp -d)
  python3 -m zipfile -e research_store/matched-v3.zip "$restored"
  cd "$restored/source-0f4a4e9"
  python3 -E -s -B -m research.verify ../experiments/matched-v3
)
```

To rebuild from the intact local evidence and frozen source, use
`python3 -m research.matched_bundle --output research_store/rebuilt-v3.zip`.
The exporter checks the pinned manifest, evidence and source hashes,
then verifies a temporary restoration before publishing a new file.
Compression may differ between environments.

## Matched timing V4 launch

The read-only collector started on December 21, 2026 at 03:12:32.327 UTC.
It resolved UBTC/USDC to `@142`. This is a launch record, not a result.
The [V4 protocol](../research/MATCHED_PROTOCOL_V4.md), frozen at `c0d2777`,
requires at least five of six complete 10-minute pairs in **each** of
twelve consecutive six-hour blocks. Overall coverage cannot compensate
for a failed block.

| Scheduled milestone | UTC | Tehran (UTC+03:30) |
| --- | --- | --- |
| First target | 2026-12-21 03:45 | 2026-12-21 07:15 |
| First event center | 2026-12-21 04:00 | 2026-12-21 07:30 |
| Last event center | 2026-12-24 03:00 | 2026-12-24 06:30 |
| Last target | 2026-12-24 03:45 | 2026-12-24 07:15 |

The 216 comparisons share 721 unique targets. The last target is not a
guaranteed completion time. Keep the host awake and online. The user
service `research-matched-v4` has automatic restarts disabled. If it
stops early, preserve the incomplete archive; do not resume or backfill.

All 53 source hashes matched Git revision
`6cea294cdc7b5d4ff45e9c995d54cb056e2656e7` before launch. The frozen
export is isolated from the parent checkout, so its provenance records
`revision: null`. The following local launch digests do not replace
verification of the final archive.

| File | SHA-256 |
| --- | --- |
| `specification.json` | `4bac9c6120ab059b2bb2a42a73eb6ad1b6d8267f01300818f81387cc2e7ab57e` |
| `provenance.json` | `f1c47829c91402062fac936628931ce35a348f7130e766a83a7eac8e9cb5b8ac` |
| `metadata.json` | `e2497ae726a2e21246e98b43f54c87a0b3a64c934734049bfc38223ea10d20a8` |

## Matched timing V4 interruption

**Incomplete, not a coverage decision.** On December 21 the host journal
records the user services freezing and the system entering suspend at
18:53:48 UTC (22:23:48 Tehran). The next boot's journal begins December 22
at 02:44 UTC (06:14 Tehran). The collector was no longer running. The
journal does not establish why the previous session did not resume.

The first 151 of 721 targets have consecutive records, from 03:45 through
18:45 UTC on December 21. Five record errors rather than samples. The first
absent target is 18:55 UTC (22:25 Tehran). The 570 absent files are not
recorded request failures. Neither `status.json` nor `failed.json` exists.
Do not run final verification, resume collection, backfill, or treat the
prefix as a shorter study. No block decision or timing effect is reported.

All three launch digests matched the record above. The 53 frozen source
files matched provenance and Git. The frozen reader checked the schedule
prefix and slot structure, not endpoint eligibility. Inspect the retained
count from the repository root on the collection host:

```sh
(cd research_store/source-6cea294 && /usr/bin/python3 -E -s -B -m research.matched_v4 --status ../experiments/matched-v4)
```

The local recovery ZIP contains 154 experiment files and 53 frozen source
files (391,905 compressed bytes). A temporary restoration matched all 207
files byte for byte and reproduced the incomplete status. Its digest pins
the recovered bytes, not a completed experiment. Copy the ZIP off-host;
it is not in Git. Check the digest before extracting or running code:

```sh
(
  set -e
  echo 'ea4762f84d4d286e4d77b6d34c5f9077e9cdd2f84474b75a7e44f9aa5b763420  research_store/matched-v4-interrupted.zip' | sha256sum -c -
  restored=$(mktemp -d)
  python3 -m zipfile -e research_store/matched-v4-interrupted.zip "$restored"
  cd "$restored/source-6cea294"
  python3 -E -s -B -m research.matched_v4 --status ../experiments/matched-v4
)
```

The interruption prompted a clock-only rehearsal covering the overnight
sleep window. Keep this incomplete attempt separate from any replication.

## Clock rehearsal V1

**Passed: 1,440 of 1,440 minute ticks met all three limits.** The
[offline host check](../research/README.md#clock-rehearsal) ran from
December 22 to December 23, 2026, starting and finishing at 02:53:02 UTC
(06:23:02 Tehran, to the second). It covered the time of night when V4
was interrupted. The host was on AC power with a synchronized clock at
launch. Automatic restarts were disabled. No market collector ran as
part of this check.

| Measurement | Maximum (ms) | Limit (ms) |
| --- | ---: | ---: |
| Boot-time lateness | 1.535676 | 5,000 |
| Absolute wall-clock error | 1.538564 | 5,000 |
| Absolute divergence of elapsed boot and monotonic times | 0.028600 | 100 |

An independent calculation from the baseline and raw ticks confirmed
strictly increasing readings on all three clocks, every deadline and
all three maxima. Both launch digests matched the original record in
`9e8c1c2`. The final `status.json` SHA-256 is
`797888fc05dca0db32c1917d2b8de5d3a76d736bbd344266e7e03dec80cfa959`.

All 54 provenance files matched the frozen export of
`b7462b18f3c33e395de41c34d9216b7b0a4fc4b4`. Git discovery was isolated
from the parent checkout. Local launch digests:

| File | SHA-256 |
| --- | --- |
| `specification.json` | `e4821de4911a1d642fcd0b5319d87be09b5a6db4bbe01a6d836a681161b75c2f` |
| `provenance.json` | `5b71fd3aa921f2a91dcc974c206d42dba509bdf59cbfd024bb84a440139f7313` |

Recheck the completed archive from the repository root:

```sh
(cd research_store/source-b7462b1 && /usr/bin/python3 -E -s -B -m research.verify ../experiments/clock-v1)
```

The local recovery ZIP contains four experiment files and 54 source
files (228,628 compressed bytes). A temporary restoration matched all
58 files byte for byte and reproduced the pass and maxima. Copy the ZIP
off-host; it is not in Git. Check its digest before extraction:

```sh
(
  set -e
  echo 'a32e1fea6b0addb5cd5d96dd03c67186509f11b260ac4973d3ccba9b2a39d499  research_store/clock-v1.zip' | sha256sum -c -
  restored=$(mktemp -d)
  python3 -m zipfile -e research_store/clock-v1.zip "$restored"
  cd "$restored/source-b7462b1"
  python3 -E -s -B -m research.verify ../experiments/clock-v1
)
```

One overnight pass does not establish 72-hour uptime or network reliability.

## Matched timing V4-R1 launch (historical record)

This section preserves the launch and intermediate checkpoints for audit
purposes. It is superseded by the [system review freeze](#system-review-freeze):
the service is stopped, the archive is incomplete, and none of the launch or
monitoring commands below authorizes a new collection.

The separate read-only replication started December 23, 2026 at
03:39:27.330 UTC (07:09:27.330 Tehran). The host reported AC power, a
synchronized clock and full network connectivity at launch. No sleep
settings were changed. The collector resolved UBTC/USDC to `@142`.

V4-R1 identifies this attempt, not a protocol change. It uses the same
[V4 rules](../research/MATCHED_PROTOCOL_V4.md) and study ID
`matched_timing_v4`, with a fresh schedule and directory. None of the
151 records from the [interrupted attempt](#matched-timing-v4-interruption)
count toward this run. The decision still requires five or more usable
10-minute pairs in **each** of twelve six-hour blocks. There is no
coverage decision at launch.

| Scheduled milestone | UTC | Tehran (UTC+03:30) |
| --- | --- | --- |
| First target | 2026-12-23 03:45 | 2026-12-23 07:15 |
| First event center | 2026-12-23 04:00 | 2026-12-23 07:30 |
| Last event center | 2026-12-26 03:00 | 2026-12-26 06:30 |
| Last target | 2026-12-26 03:45 | 2026-12-26 07:15 |

All 98 exported files matched Git revision
`6cea294cdc7b5d4ff45e9c995d54cb056e2656e7` before launch. The recorded
provenance covers 53 files and matched the isolated source export.
Local launch digests:

| File | SHA-256 |
| --- | --- |
| `specification.json` | `ab752c9af9cc4eaf6b8e1b868634386ef417566e9d21ab0f33eb34000355cd91` |
| `provenance.json` | `f1c47829c91402062fac936628931ce35a348f7130e766a83a7eac8e9cb5b8ac` |
| `metadata.json` | `e2497ae726a2e21246e98b43f54c87a0b3a64c934734049bfc38223ea10d20a8` |

From the repository root, check the service and unverified file count
separately. Zero of 721 targets is expected before the first deadline.
Keep the host awake, powered and connected. Automatic restarts are off.
If interrupted, preserve the archive; do not resume or backfill.

```sh
systemctl --user show research-matched-v4-r1 -p ActiveState -p SubState -p NRestarts
(cd research_store/source-6cea294 && /usr/bin/python3 -E -s -B -m research.matched_v4 --status ../experiments/matched-v4-r1)
```

The last target is not a completion guarantee. Only after
`research_store/experiments/matched-v4-r1/status.json` exists, run
the [final verification](../research/README.md#matched-v4-operations):

```sh
(cd research_store/source-6cea294 && /usr/bin/python3 -E -s -B -m research.verify ../experiments/matched-v4-r1)
```

### V4-R1 live checkpoint — first 24 hours

At December 24, 2026 03:45 UTC (07:15 Tehran), the service remained
active with zero restarts. The host journal shows one boot since launch.
The collector recorded the first 241 of 721 scheduled targets, through
03:45 UTC, and the next target is 03:55 UTC. Forty recorded slots contain
request errors; these are retained observations, not evidence of a
coverage decision. The stage counts were 241 spot attempts, 201 perpetual
attempts and 201 funding attempts. No results or means are reported
before the final manifest and audit.

The frozen source and launch files still match their recorded hashes.
This checkpoint is informational only. The process was later halted under the
system review freeze; do not restart, resume, backfill or pool this attempt
with the interrupted V4 archive.

## System review freeze

On December 24, 2026 at 04:10:43 UTC, the V4-R1 replication was halted for a
full maintainability and correctness review. The transient
`research-matched-v4-r1.service` had `Restart=no`; it was stopped together with
the status watcher, and no `research-*` user service or collector process
remained. The host was left running for offline inspection.

At halt, the archive contained 245 of 721 scheduled targets and reported no
completion manifest. It is therefore **incomplete / halted / not interpretable**
and must not be passed to final verification, resumed, backfilled or pooled.
The halted archive and frozen source export were copied to
`research_store/review_freeze-v1-20261224/`; the bundle manifest digest is
`eff31449aacdb7a44b1385e0c93c69829923ef646c4ca00105dc4fda280f87c9`.
The manifest contains 346 artifact entries plus a self-referential line. All
346 artifact entries pass `sha256sum -c` when that self-line is excluded; the
self-line records an older digest and fails if checked. Preserve the historical
file unchanged, verify the separately recorded manifest digest, then verify
the non-self entries.

The review register is `../docs/SYSTEM_REVIEW.md`. Its first confirmed findings
are the ghost-position reduce-only approval in `RiskCore`, fail-closed but
non-atomic sidecar audit/checkpoint commits, and the lack of an explicit
interruption manifest after hard termination. This freeze is an operational
checkpoint, not a strategy result or a readiness decision.

## Matched timing V4-24h R1 launch

After the review gates passed, the user explicitly authorized one bounded
24-hour measurement-window collection. The frozen source is commit
`f6b570c82762b101304fa7e3f57bb59354a43c68`, stored at
`research_store/source-f6b570c`, with archive digest
`b867f26b6c7b74120700ee70504c27b8279f16e70a3e427c70951bd151ab1852`.
Authorization is recorded at
`research_store/live_authorizations/matched-v4-24h-r1-20261224.json`.

The transient unit `research-matched-v4-24h-r1.service` started on December 24,
2026 at `15:41:40.926Z` with `Restart=no` and `KillMode=control-group`. It uses
`matched_timing_v4_24h`, four six-hour blocks, 241 targets and no resume,
backfill, retries or replacement slots. The fresh destination is
`research_store/experiments/matched-v4-24h-r1-20261224`.

At launch the first event center was `16:00Z` and the first target was
`15:45Z`. The archive is incomplete until all targets are recorded; the process
must not be restarted or interpreted early. Final interpretation requires the
frozen-source `--status` check and `research.verify` after `status.json` exists.

### Correctness review checkpoint

The first offline correctness tranche is complete. `RiskCore` now requires a
recorded position matching sleeve, canonical asset, venue, collateral and
opposing side before approving `reduce_only`; it rejects ghost and incompatible
reductions while still allowing a matched emergency close through ordinary
clock, telemetry and fault gates. The archive layer now classifies a directory
with artifacts but no completion manifest as `incomplete` with an explicit
interruption reason. Focused regression tests cover both changes. No result or
readiness claim follows from these code checks.

### Durability review checkpoint

The sidecar mutation path now writes a durable sibling `.commit` intent marker
before audit and checkpoint publication and removes it only after both writes
finish. Injected failures after audit append, state replacement and directory
sync leave the marker and force
`AUDIT_STATE_COMMIT_INCOMPLETE` on restart. The system remains fail-closed, but
this marker is not a distributed transaction and does not authenticate writers.
Focused I/O, cashflow and capital-flow replay suites pass. Shared
specification/status plumbing is extracted, and malformed JSON or invalid
encoding in failure/status manifests now produces explicit incomplete or
failed classifications. Boundary progress retains its legacy nested failure
field for compatibility. Archive status readers now reject symlinked roots,
artifacts and non-regular entries before reading manifests or slot data, and
ownership locks reject symlink paths without following their targets. Capture
refactoring and broader acceptance checks remain open.

### Validation checkpoint

On December 24, 2026, both `python3 run_all.py` and `python3 -O run_all.py`
passed all 11 verification suites. The run included 460 adapter/accounting
tests, the 6,000-step adversarial invariant fuzzer, core hardening,
fault-injection, research, hygiene and Foundry checks. `ruff check .` also
passed. Mypy is provisioned by CI because it is not installed in the base
environment; its version is pinned in project metadata.

An isolated Mypy 2.5.0 installation was then used without changing project
dependencies; the 16 files configured in `pyproject.toml` passed, including
the matched-protocol, audit and verification modules. The base environment
still does not provide Mypy, so CI remains responsible for reproducible
dependency provisioning.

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
