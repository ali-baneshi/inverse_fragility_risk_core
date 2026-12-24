# Research workflows and reproducibility

Run from the repository root. The historical harness calls the checked-out
`SidecarEngine` in-process, not over HTTP. The core does not import this
harness. Public collectors use network access but do not send orders.
For a study-by-study index see the [documentation map](../docs/README.md).

## Choose the task

| Goal | Input | Action |
| --- | --- | --- |
| Check a retained run offline | Complete experiment directory | `python3 -m research.verify DIRECTORY` |
| Compare published December records | Local store or restored ZIP | `python3 -m research.evidence --store research_store` |
| Exercise synthetic wiring | Fresh output path, no network | `python3 -m research.active --smoke --out-dir research_store/smoke` |
| Study historical development | Validated snapshot | Use expanding folds below; do not consume the reserve. |
| Monitor a running matched study | Existing directory | Use `--status`, not `--out-dir`. |
| Test Linux host continuity offline | Fresh directory, uninterrupted power | [Clock rehearsal](#clock-rehearsal) |

Experiment runs create an exclusive output directory with
`specification.json` and `provenance.json`. A completed run has
`status.json` with SHA-256 digests; lock files are excluded. A caught
failure can leave `failed.json`. A hard interruption may leave neither
manifest; such a directory is explicitly `incomplete / halted`, must be
preserved, and is never eligible for completion verification or pooled
analysis. See [the system review register](../docs/SYSTEM_REVIEW.md).
Keep the whole directory. Never edit or complete a manifest by hand.
The manifest detects drift, not a coordinated rewrite; symlinked roots,
symlinked artifacts and non-regular entries are rejected rather than followed
or ignored. Offline status readers apply the same filesystem boundary before
reading manifests or slot data. Verify against a separately trusted digest
before accepting a transferred archive.

For the December review freeze, verify the separately recorded digest of
`research_store/review_freeze-v1-20261224/bundle-sha256.txt`, then run
`(cd research_store/review_freeze-v1-20261224 && tail -n +2 bundle-sha256.txt | sha256sum -c -)`.
The first manifest line is a historical self-hash and is intentionally excluded
from this check; do not rewrite the frozen file to make it self-consistent.

## Synthetic research closure

`PREREGISTRATION.md` fixes the separate offline synthetic study;
`../reports/FINDINGS.md` contains its results and exact reproduction and
comparison commands, and `../reports/synthetic_closure.json` retains all paired
paths. For exact reproduction, follow the [frozen-source instructions](../reports/FINDINGS.md)
using CPython 3.12.8. Running `python3 -m research.synthetic_closure --output
<new-output.json>` in the current checkout instead tests current code. The
command uses no network and refuses an existing output file. All three registered plans block before
trading, so their gated outcomes are no-trade cash. This is a simulation result,
not evidence of a live edge or a loss guarantee. The Path A summary described
below is historical evidence with missing original inputs, not a reproduction
of this synthetic study.

## Active synthetic comparison

Use fresh output directories. Keep the same interpreter, relevant source
hashes and Git revision between pilot and confirmation. A smoke run cannot
size confirmation. The full study is CPU-intensive; `--workers` controls
concurrency. Only the clustered specification is confirmatory. See the
[active protocol](ACTIVE_PROTOCOL.md) before interpreting any interval.

```bash
python3 -m research.test_research
python3 -m research.active --out-dir research_store/pilot
python3 -m research.verify research_store/pilot
python3 -m research.active --pilot research_store/pilot --out-dir research_store/confirmation
python3 -m research.verify research_store/confirmation
```

Each group file retains training identity, policy decisions summarized by
action counts and paired path outcomes. Verification checks identities,
participation and reconstructed summary values. It does not simulate each
path again. Use the deployment policy to assess screen participation; use
kernel minus matched for the primary intervention comparison. Exposure is
matched on training observations, not forced equal after evaluation.

## Historical development

The fetch prints the snapshot directory. Set `snapshot` to that full
path, or point to an existing snapshot to work offline. Skip the fetch
when reproducing a particular input.

```bash
python3 -m research.fetch_public_data
snapshot=research_store/datasets/REPLACE_WITH_PRINTED_ID
python3 -m research.fetch_public_data --verify "$snapshot"
python3 -m research.walk_forward --dataset "$snapshot" --out-dir research_store/development
python3 -m research.verify research_store/development
```

The public fetch stages a new content-addressed snapshot. Keep the entire
ignored store: hashes cannot recover missing data. Historical verification
checks artifact integrity and, for expanding v2, reconstructs daily drawdown,
checks fold boundaries and reconciles final balances against audited state.
It does not independently reconstruct fills from market data. The alternative single
split (`python3 -m research.strategy_research --dataset "$snapshot" --out-dir research_store/single`)
uses the full dataset; do not run it on a reserved window. The expanding
study reserves the last 90 days, restarts flat each fold and uses only the
common training suffix following the last initial funding gap. See
`../reports/RESEARCH_UPDATE.md` for limitations and results.

Funding observations are grouped into half-open UTC days and require one
record in each of the 24 UTC hour buckets. An incomplete day while carry is
open aborts generation or replay; unknown funding is not treated as zero.
The daily model does not establish whether an entry exactly at a settlement
timestamp receives that payment. In-sample selection uses only in-sample bars
and closes remaining exposure at the final in-sample close; out-of-sample
signals retain earlier history but exclude split-spanning trades. These
conventions can change metrics relative to archived results.

## Read-only market observations

```bash
python3 -m research.observe --count 3 --interval 2 --out-dir research_store/observations
python3 -m research.verify research_store/observations
```

The public collector resolves UBTC/USDC from spot metadata and records
separate spot and BTC perpetual depth, mark context and recent funding
responses. Use a synchronized UTC clock. The interval is a pause between
samples, not a fixed sampling frequency. Each sample must complete in 10 s;
books must be at most 5 s old, no more than 2 s apart, and advance between
samples. Requests are sequential, not atomic. Mark timestamps bound local
request and receipt only, not the exchange calculation time. Indicative
funding is distinct from historical rates; deduplicate settlements by event
time across samples. Neither rate proves an account payment.

Entry basis compares perpetual bid to spot ask; exit compares perpetual ask
to spot bid. These top-of-book ratios exclude depth, fees and execution delay.
UBTC is a distinct instrument, not independently custodied BTC. Preserve
failed directories and use a fresh path for each run.

## Live settlement boundaries

```bash
python3 -m research.boundaries --hours 2 --out-dir research_store/live-pairs
python3 -m research.verify research_store/live-pairs
```

The foreground process waits for 1–24 UTC hour boundaries, allowing at least
one minute of lead time. Keep the machine awake and the checkout unchanged.
It requests public observations 30 seconds before and after each hour.
Starts more than five seconds late count as missed. No retries replace
failures. Both books must be on the expected side of the boundary, and the
latest funding record must belong to the preceding or current hour,
respectively. A missing publication at +30 seconds does not imply that
funding was never settled. Inspect both the paired count and the per-attempt
reasons in `coverage.json`; successful verification can mean zero valid pairs.
An interrupted process without `status.json` is not a completed experiment.

From another terminal, inspect without starting a second collector:

```bash
python3 -m research.boundaries --status research_store/live-pairs
```

The UTC schedule distinguishes pending slots, due slots and missing files
more than 15 seconds overdue. A slow request may still finish after that
threshold. A recorded file is provisional until the archive is complete.
The status command verifies completed archives and reconstructs the paired
count; it does not infer process health from file presence.

## Paired depth diagnostics

After the archive is complete, run
`python3 -m research.boundary_depth research_store/live-pairs`. The analyzer
verifies the archive, retains failed boundaries and requires both pre-event
books to precede the actual settlement timestamp and both post-event books
to follow it. Book offsets are in milliseconds, ordered spot and perpetual
before, then spot and perpetual after.

Each scenario buys spot and sells perpetual before settlement and reverses
both afterward. It walks displayed depth for 0.001, 0.01, 0.1 and 1 unit
independently. Incomplete legs exclude the scenario from return calculations.
The signed break-even credit is the quote currency needed to offset the
price difference and assumed 5 bp fees on each of four fills. Negative means
a surplus before funding. Basis points use initial spot cost, not total
capital. The reported funding rate is not credited: the observations do
not prove the settlement notional, eligibility, fills or actual payments.
The books are asynchronous and cannot guarantee simultaneous execution.
Add `--evidence` to include the price and size levels used in the scenarios
for offline cost reconciliation. This subset cannot replace the full archive
for verifying data freshness, provenance or funding timestamps.

## Matched timing pilot

[The matched protocol](MATCHED_PROTOCOL.md) fixes six UTC hours, three durations and a later
non-settlement control. The collector uses 61 unique paired snapshots;
shared endpoints are not new independent observations. It takes roughly
six to seven hours. Use a fresh directory, a synchronized clock and
unchanged source. Do not restart to replace missing data.

The [December 20, 2026 pilot](../reports/RESEARCH_UPDATE.md#matched-timing-pilot-v1)
finished with **insufficient coverage**: 4/6 primary pairs, below the
required five. The frozen collector at `7058f99` recorded all 61 slots
from 03:45–09:45 UTC (07:15–13:15 Tehran), not continuous quotes.
Preserve the original directory. Inspect its status or verify it offline:

```bash
python3 -m research.matched --status research_store/experiments/matched-v1
python3 -m research.verify research_store/experiments/matched-v1
python3 -m research.matched_latency research_store/experiments/matched-v1
```

The latency command requires a completed, verified V1 archive. It prints
JSON to stdout; redirect only **outside** the archive. Match the manifest
digest to the published record. Join `comparisons[].targets` to
`slots[].target` by UTC epoch millisecond. Each unique slot contributes once
to `slot_counts` and at most once to `summary_ms`. A slot with different
outcomes across uses is marked `mixed`; the comparison retains each reason.
Pair-level exclusions such as insufficient depth need not imply a bad slot.

The timing denominator includes rejected samples with complete, ordered
timestamps. Each request measures receipt minus send; `span` includes gaps
from the first send to the final receipt. `over_limit` counts spans strictly
above 10,000 ms. Missing or disordered timings are null, not zero. Failed
requests retain exception types but not which stage failed. These wall-clock
measurements cannot identify the cause of a delay.

To start a separately authorized replication, use `python3 -m research.matched
--out-dir NEW_DIRECTORY`. The first center is the first whole UTC hour
strictly more than 16 minutes after launch. The primary comparison uses
10 minutes; 1 and 30 minutes are descriptive. Each control is centered
30 minutes later. Shared endpoints are sampled once. Only the
completed archive supports verification. In `matched.json`, the reasons
and target times are ordered event entry, event exit, control entry,
control exit. A positive difference favors event timing before funding;
`feasible` only indicates sufficient primary coverage, not a profitable trade.

For completed runs, verification also rebuilds the 61-slot schedule and
18 pairings, then independently walks the retained depth with decimal
arithmetic for rows that reached execution modeling. It checks quantities,
prices, fees, partial fills, event-minus-control differences, observed counts,
means and the five-of-six primary coverage threshold. This second pass uses
the main verifier's endpoint exclusions. It does not independently establish
timestamp accuracy, funding eligibility or real execution. A successful
archive check with insufficient coverage is still an inconclusive pilot.

### Matched V2 operations

The [December 20 V2 archive](../reports/RESEARCH_UPDATE.md#matched-timing-v2)
verified with only three usable primary pairs. Recheck it from the
repository root using the original source, **not this newer checkout**:

```sh
(cd research_store/source-2ab9929 && /usr/bin/python3 -E -s -B -m research.verify ../experiments/matched-v2)
```

The [prospective V2 protocol](MATCHED_PROTOCOL_V2.md) records the design
at the time of its freeze. The [runner](matched_v2.py) and
[audit](matched_v2_audit.py) now implement that design. Their availability
does not authorize collection. Do not pool results with V1 or restart an
interrupted run. The V1 commands do not produce V2 data.

For an existing V2 directory, these commands are offline:

```bash
python3 -m research.matched_v2 --status DIRECTORY
python3 -m research.verify DIRECTORY
```

While incomplete, status reports unverified file counts and the first
missing target, not outcomes. Even 61 recorded slots are insufficient
without the completion manifest. Preserve failed or interrupted directories.
After completion both commands check file digests, the source hash map,
both frozen protocol digests and the schedule. Use the original source
tree, including research Markdown files, for verification. A newer checkout
may fail the source check. Retain the source and manifest digest separately;
local checks do not authenticate the writer or the clock.

The verifier rebuilds all 18 comparisons with V1 rules, runs the separate
decimal depth audit, and recomputes timing summaries from 61 unique traces.
In `matched.json`, `rows` links UTC millisecond targets to affected pairs.
`timing` reports monotonic nanoseconds, not timestamps. A complete request
sequence can still fail the wall-clock or book checks. Interrupted requests
contribute timings up to and including the failed stage; missed slots
contribute no durations. Only the five-of-six primary pair rule determines
feasibility.

**New collection only:** after separate review and explicit authorization,
use a synchronized host and a frozen checkout for the full run. Invoke
`python3 -m research.matched_v2 --allow-live --out-dir NEW_DIRECTORY` once
with a nonexistent destination. This starts public network requests, not
orders. Allow up to seven hours plus startup and finalization. The runner
does not retry, resume, replace targets or relax the capture limits.

### Matched V3 operations

The [V3 protocol](MATCHED_PROTOCOL_V3.md) removes the context request only.
The sequential requests are spot book, perpetual book and settled BTC
funding history. Neither mark nor indicative rate is collected or inferred.
The [V2 timings](../reports/RESEARCH_UPDATE.md#matched-timing-v2) motivate
this change but cannot predict V3 coverage. The [December 20–21 V3 run](../reports/RESEARCH_UPDATE.md#matched-timing-v3)
verified with 59 accepted snapshots and all six primary pairs. Recheck it
from the repository root using the frozen source, not the current checkout:

```sh
(cd research_store/source-0f4a4e9 && /usr/bin/python3 -E -s -B -m research.verify ../experiments/matched-v3)
```

Run the offline rehearsal from the repository root:

```sh
python3 -B -m unittest tests.test_research_infrastructure -k matched_v3
```

For an **existing** V3 run, use its frozen source directory and replace
`DIRECTORY` with the absolute path of the experiment. Both commands are
offline. Use the second only after `status.json` exists.

```sh
python3 -B -m research.matched_v3 --status DIRECTORY
python3 -B -m research.verify DIRECTORY
```

Status reports unverified progress until completion. Missing or failed
manifests do not support interpretation. Verification checks the original
source map (including research Markdown), all three protocol hashes,
the 61-slot schedule, request traces and 18 comparisons. The timing audit
counts each target once, including successful stages before an interruption.
The decimal audit reconstructs depth and costs but shares endpoint
exclusions with the primary analysis. Neither verifies venue truth.

**Only after separate authorization and review**, on a synchronized host
with frozen sources, use `python3 -B -m research.matched_v3 --allow-live
--out-dir NEW_DIRECTORY` once. The destination must not exist. Retain
the source snapshot and final manifest digest separately. Do not retry,
replace slots, resume, pool earlier studies or use a different duration
to meet the five-of-six 10-minute threshold. Even a passing result
establishes collection feasibility only.

### Matched V4 operations

This section is the historical 72-hour protocol; the current pending protocol
is documented separately under [Matched V4-24h operations](#matched-v4-24h-operations).

For the separate December 23–26, 2026 replication, use the
[V4-R1 launch record and monitoring commands](../reports/RESEARCH_UPDATE.md#matched-timing-v4-r1-launch).
Its directory is `matched-v4-r1`, not `matched-v4`.

The December 21, 2026 run was interrupted. See the [incident record and
recovery commands](../reports/RESEARCH_UPDATE.md#matched-timing-v4-interruption).
Use only `--status` for this archive; there is no completion manifest.

The [72-hour replication](MATCHED_PROTOCOL_V4.md) keeps V3's three
sequential requests and eligibility checks. A single schedule covers
72 consecutive UTC event centers, grouped in twelve six-hour blocks
starting at the first center, not at calendar boundaries. The 216 pairs
use 721 distinct targets. The last target of each nonfinal block is also
the first target of the next. Count it once overall and once in each
affected block. Do not add block timing counts to obtain global counts.

Run the simulated schedule, failure and integrity checks offline from
the repository root:

```sh
python3 -B -m unittest tests.test_research_infrastructure -k matched_v4
```

For an existing run, work from its frozen source root and replace
`DIRECTORY` with the absolute experiment path. Use the first command
for progress; run the second only after `status.json` exists.

```sh
python3 -E -s -B -m research.matched_v4 --status DIRECTORY
python3 -E -s -B -m research.verify DIRECTORY
```

Progress reports unverified file counts, not outcomes. An interrupted
run remains incomplete. On completion both commands check the manifest,
source map, frozen protocols, raw traces and comparisons. The separate
audit reconstructs the schedule, shared targets, timing distributions,
decimal depth costs and coverage. It shares the primary endpoint checks;
it cannot establish venue truth. See `matched.json` for all rows, targets,
reasons and differences. Overall means use individual usable pairs, not
block averages. Empty means are null.

**Pass only if all 12 blocks pass.** Each requires at least five usable
10-minute pairs. Sixty of 72 can pass if each block loses exactly one;
70 of 72 fails if both losses occur in one block. The 1- and 30-minute
windows cannot rescue a failed block. Verification success is not a
feasibility decision or a trading recommendation.

The historical 72-hour protocol is frozen. Do not launch it, resume it,
backfill it, replace a block or pool it with another study.

### Matched V4-24h operations

The pending replacement protocol is documented in
[`MATCHED_PROTOCOL_V4_24H.md`](MATCHED_PROTOCOL_V4_24H.md). It measures 24
consecutive UTC event-center hours in four six-hour blocks, using 72
comparisons and 241 distinct targets. Every block needs at least five usable
10-minute pairs. The first-to-last target span is 24 hours; UTC alignment lead
time is separate and must be recorded.

Run the simulated schedule, failure and integrity checks offline from the
repository root:

```sh
python3 -B -m unittest tests.test_research_infrastructure -k matched_v4_24h
```

For an existing archive, use only the frozen-source status and verifier
commands after a completion manifest exists:

```sh
python3 -E -s -B -m research.matched_v4_24h --status DIRECTORY
python3 -E -s -B -m research.verify DIRECTORY
```

No live V4-24h collection is currently authorized. A future launch requires
the preauthorization gates in `docs/LIVE_RUN_AUTHORIZATION.md`, a fresh source
snapshot, explicit user approval and a new nonexistent destination. Never
resume, backfill, replace slots or pool studies.

## Clock rehearsal

This Linux-only diagnostic tests whether the host can keep a process on
schedule through an overnight window. It does not access the network,
inhibit sleep, modify power settings or start a market study. For the
completed December run, see the [results and recovery commands](../reports/RESEARCH_UPDATE.md#clock-rehearsal-v1).

For a new rehearsal, start from a frozen checkout with a synchronized
clock, a fresh output path and no automatic restart. Choose a start time
that spans the intended overnight interval. From that checkout:

```sh
python3 -E -s -B -m research.clock_rehearsal --out-dir NEW_DIRECTORY
```

The baseline fixes 1,440 one-minute deadlines over 24 hours. Each tick
records boot time (including suspend), monotonic time (excluding suspend)
and wall time in nanoseconds. The first violation ends the rehearsal:

- Boot-time lateness exceeds five seconds.
- Wall time differs from the scheduled instant by more than five seconds.
- Elapsed boot and monotonic times differ by more than 100 ms. This flags
  possible suspend or a pause between reads, not a diagnosis of the cause.

Run `python3 -E -s -B -m research.clock_rehearsal --status DIRECTORY`
from the same frozen source. Before completion, counts include only
newline-terminated records. The overdue flag compares the current wall
clock with the next deadline plus five seconds; check the process too.
Do not resume an interrupted run. After `status.json` exists, both
`--status` and `python3 -E -s -B -m research.verify DIRECTORY` verify
the manifest, compare source hashes and replay the readings. A verified
archive can have `passed: false`. Only `passed: true` means all ticks met
the limits. This is not evidence of network reliability or 72-hour uptime.

## Historical settlement coverage

```bash
python3 -m research.settlements --hours 72 --out-dir research_store/settlements
python3 -m research.verify research_store/settlements
```

Use a fresh directory. The rolling window covers 1–72 hourly boundaries
with two completed minutes after the last boundary. For a settlement in
the first minute of the hour, compare the previous minute's close with
the following minute's close, excluding the event minute. Require trades
on both legs in both bars. Basis is 10,000 × (perpetual close / spot close
− 1). Missing or late events and missing or inactive legs remain in the
denominator; one rejected hour can have multiple reasons. Duplicate events
or bars invalidate the run. The verifier reconstructs coverage offline.
Matching buckets do not establish simultaneous trades or executable prices.

## Two-leg carry sensitivity

Run `python3 -m research.carry_legs --dataset "$snapshot" --history research_store/development --out-dir research_store/legs`
against the matching expanding study. This reuses diagnostic opportunities
without changing the screen or accessing reserved observations for signals.
The snapshot contains perpetual candles, not an independent spot series.
Assume equal entry prices and quantities, discount spot at exit, and pay
7 bp per side per leg on actual modeled notionals. Capital includes spot,
isolated short margin and entry fees. Approximate daily funding using closing
notional; exclude open-exit days. Test maintenance at the daily high before
funding and again at close after funding. An opening exit only tests the open.
At or below 5% maintenance, close both legs at the modeled breach mark,
charge 2% extra on the short, and retain any deficit. This is a sensitivity
test, not a reconstruction of intraday liquidation or venue rules.

## Joint gap sensitivity

`python3 -m research.stress --out-dir research_store/gaps` applies ten
one-step scenarios at four capital fractions. At full scale, 4,000 buys
ETH, 4,000 buys BTC and 2,000 margins a matching short BTC perpetual.
Unused capital stays outside the venue. A 5% maintenance breach adds 2%
forced-close cost; negative margin remains a liability. Venue impairment
applies only to positive residual margin. These are illustrative assumptions,
not exchange rules, calibrated probabilities or kernel performance tests.

## Path A selection and replay

1. `HYPOTHESES` fixes causal stories before parameter evaluation.
2. The single-split study uses chronological 70/30 windows. Expanding folds instead use explicit cutoff dates. Carry history starts no earlier than 2023-06-08. All 18 in-sample trials count toward `M`.
3. In-sample gates test ±30% neighbours (edge neighbours are probes, not extra trials), doubled friction, unmodified ETH/SOL transfer, top-three-outlier removal and minimum trade counts.
4. `xray.py` and `derive_deployment_plan` use in-sample returns with `num_trials=M`. One-shot holdout does not determine Stage 5 config or Canary state; no retuning follows.
5. Compare `trend_deployment` and `carry_deployment` with their diagnostics. A blocked sleeve stays in cash; an admitted sleeve can still have no opportunities. `dual_sleeve` is diagnostic. `portfolio_deployment` uses eligible plans only; incompatible shared configurations produce `INCOMPATIBLE_SHARED_CONFIG`.

Open exits precede entries; closing exits follow entries. Same-day
open-to-close trades are representable, but same-day open-to-open pairs
are skipped. Raw and protected outcomes use daily closing marks, including
tracked vault cash. The reference ledger checks model arithmetic, not
venue fills. Daily marks do not bound intraday loss. The two-leg sensitivity
is a separate analysis and does not replace Path A's simplified carry model.

## Historical outcome (see `reports/path_a_summary.json`)

No deployable strategy is established. No trend cell passed in-sample; all had negative mean without the top three trades. The best-mean diagnostic was blocked as `DANGEROUS`. Six carry cells passed, but the 19.5% entry / 5.0% exit candidate had zero holdout trades in 381 days. Its plan used in-sample returns; the shared-window dual-sleeve replay was effectively trend-only.

`metrics_sha256` covers deterministic metrics only; audit heads are run-specific, not reproducible byte values. Previous research text: `git show 4afa9b6:research/README.md`; full historical results and methodology: `git show 4d11ea2:docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md`.
