# System Review and Simplification Register

Status: **one bounded 24-hour live research run authorized; not production-ready**
Freeze timestamp: **2026-12-24T04:10:43Z**  
Review baseline: Git `71bcd09b82357a58e3c523256bd240990bf364a1`
Latest review checkpoint: current `HEAD` (unsigned commits)

This document is the canonical review register for the inverse-fragility
research infrastructure. It separates confirmed behavior, documented limits,
and maintainability debt. It must be updated at each review checkpoint; it is
not a release certificate.

## Freeze Record

- The transient user unit `research-matched-v4-r1.service` was active from
  2026-12-23T03:39:27Z until it was stopped on 2026-12-24 after recording
  245 of 721 targets.
- The unit had `Restart=no`, `KillMode=control-group`, and no persistent unit
  file. “Disable” is therefore not applicable; stopping the unit and verifying
  that no project process or timer remains is the correct control.
- The status is `incomplete`; no `status.json` or completion decision exists.
  The archive is not eligible for final verification or pooled analysis.
- The status watcher was also stopped. No `research-*` user service remains
  active, and the host remains running for offline review.
- The halted archive and frozen source export were copied to
  `research_store/review_freeze-v1-20261224/`. The bundle manifest digest is
  `eff31449aacdb7a44b1385e0c93c69829923ef646c4ca00105dc4fda280f87c9`.
- The manifest contains 346 artifact entries plus a self-referential line. All
  346 artifact entries pass `sha256sum -c` when the self-line is excluded; the
  self-line records an older digest and fails if checked. Do not rewrite this
  historical bundle. Verify the separately recorded manifest digest and then
  check the non-self entries.
- The original interrupted V4 archive remains separate and unchanged. V4-R1
  must never be resumed, backfilled, or combined with either archive.

## Review Rules

1. Do not start collectors, paper sessions, or network studies during review.
2. Treat existing evidence as read-only; use a separate review copy for
   experiments and never rewrite a historical archive.
3. Do not add trading capability, automatic resume, adaptive sampling, or new
   financial assumptions.
4. Classify every item as a correctness defect, durability defect, security
   limitation, reproducibility debt, maintainability debt, or scope issue.
5. Every accepted code change requires a focused regression test and an
   unsigned checkpoint commit (`git commit --no-gpg-sign`).

## Complete Component Inventory

| Area | Main components | State and interfaces | Primary risks | Review disposition |
| --- | --- | --- | --- | --- |
| Risk kernel | `inverse_fragility/risk_core.py`, `market_stress.py` | `RiskCore`, `TradeIntent`, `Position`, JSON checkpoint; caller-supplied snapshots and fills | Caller/venue truth, reduction identity, float arithmetic, clock and reconciliation state | Reduction boundary fixed; defer internal split behind a compatibility facade |
| Sidecar | `inverse_fragility/sidecar.py`, `forensics.py`, `file_ownership.py` | HTTP routes, serialized engine, JSON state, JSONL audit | Audit/checkpoint split-brain, plaintext transport, writer authenticity, large mixed-responsibility module | Durable commit/recovery protocol added; retain loopback-only scope |
| CLI and recovery | `cli.py`, `xray.py`, `recovery.py`, `deployment.py` | Operator commands and readiness gates | Commands can be mistaken for venue reconciliation; recovery is intentionally conservative | Document boundaries; add negative command tests before refactor |
| Paper runner | `hyperliquid_paper.py` | Public client, feed validation, simulated broker, session, funding, reports | No crash resume, modeled fills, funding ambiguity, disk growth, large class | Split client/feed/broker/session/reporting without changing assumptions |
| Research archive | `research/archive.py`, `verify.py`, `evidence.py`, `bundle.py` | Experiment directories, provenance, status and failure manifests | Manifest is integrity-only, not authenticity; hard kills still need preservation | Explicit interruption classification added; retain bundle/authenticity limits |
| Matched protocols | `matched.py`, `matched_v2.py`, `matched_v3.py`, `matched_v4.py`, `matched_v4_24h.py` and audits | Version-specific schedules, capture loops, audits | Remaining capture duplication; interruption and timeout handling differ | Shared status/specification plumbing is extracted; keep historical adapters frozen and keep V4-24h isolated |
| Data collection | `fetch_public_data.py`, `observe.py`, `boundaries.py`, settlements | Staged snapshots and public responses | Public data are observations, not venue/account truth; network and clock dependence | Retain read-only scope; strengthen provenance and failure manifests |
| Strategy research | `strategy_research.py`, walk-forward and synthetic modules | Replays, folds, accounting and summaries | Large multi-purpose module; hidden coupling between path and accounting models | Separate orchestration from accounting; preserve archived readers |
| Solidity blueprint | `contracts/src/ExAnteRiskGuard.sol` | Conceptual contract and Foundry tests | Operator/oracle supplied truth; no custody or exchange integration | Isolate as non-production blueprint; do not expand it |
| Tests and CI | `tests/`, `run_all.py`, `.github/workflows/ci.yml` | Eleven Python suites plus Foundry | Monolithic tests and narrow Mypy scope | Split ownership and broaden type checks deliberately |
| Documentation | `README.md`, `docs/`, `research/README.md`, `reports/` | Operational and historical claims | Drift between live commands, readiness language and evidence | Update this register and linked runbooks at every checkpoint |

## Confirmed Findings

### F-001 — Reduce-only approval has a ghost-position gap

Status: **resolved on 2026-12-24**. The original implementation returned
`ALLOW` for any positive `reduce_only` intent before checking sleeve identity,
asset, venue, collateral, side, or a recorded position. `RiskCore.evaluate()`
now requires a matching recorded exposure while preserving the emergency
bypass for ordinary telemetry and fault gates. It does not compare requested
dollar notional with entry notional because market-price movement can make a
valid close larger or smaller; the adapter and fill reconciliation remain
responsible for actual quantity and residual exposure.

### F-002 — Sidecar persistence is fail-closed but not atomic

Status: **mitigated on 2026-12-24**. The limitation remains; the recovery
decision is now explicit and covered by failure-injection tests.

The sidecar appends an audit event and then replaces the checkpoint. If the
checkpoint write fails, the audit can durably describe a mutation that the
checkpoint does not contain. The sidecar now writes a durable sibling `.commit`
intent marker before either write and refuses to restart while that marker
remains. This makes the ambiguity explicit and fail-closed; it does not claim
that two files form a distributed transaction or authenticate a writer. If the
filesystem cannot create the marker itself, no local protocol can guarantee a
durable restart signal; the runtime still fails closed for the current process.

### F-003 — Hard interruption has no explicit archive state

Status: **mitigated on 2026-12-24**. Interrupted directories are now classified
as incomplete and rejected by verification.

`research.archive.experiment()` records `failed.json` for caught exceptions,
but SIGKILL, power loss, host suspend, or filesystem failure can leave neither
`status.json` nor `failed.json`. The interrupted V4 archive demonstrated this
state. Verification must classify such directories as `incomplete / halted`,
never as absent or complete, and the operator runbook must preserve them.

### F-004 — Audit integrity is not writer authenticity

Status: **open security limitation**; local hashing cannot solve this without
an independent trust anchor.

The JSONL audit chain detects ordinary edits and truncation relative to the
local head, but it is unkeyed and has no external anchor. A coordinated writer
can rewrite the chain and checkpoint together. This is a documented security
limitation, not a defect that can be solved by more local hashing.

### F-005 — The research protocol family duplicates infrastructure

Status: **partially mitigated on 2026-12-24**. Shared specification validation
and incomplete-status reporting are extracted; capture and slot semantics
remain version-adapted and require a later compatibility review.

Matched V1–V4 each carry schedule, capture and audit logic. Historical protocol
semantics must remain frozen, but shared target generation, slot validation,
manifest handling and interruption reporting can be consolidated without
changing any study definition.

### F-006 — The freeze manifest cannot self-authenticate

Status: **open evidence-handling limitation**. The retained freeze manifest
includes its own earlier digest, so a literal `sha256sum -c` reports one failure
even though every archived artifact entry passes. The separately recorded
manifest digest is the trusted checkpoint; the self-entry must be excluded from
verification rather than “fixed” in place.

### F-007 — Archive verification could follow external filesystem entries

Status: **resolved on 2026-12-24**. A crafted experiment directory containing a
symlinked artifact could make verification hash bytes outside the evidence
root, while special entries could be silently omitted from the manifest walk.
Archive classification now rejects a symlinked root, any symlink below it, and
any non-regular entry before completion verification. This keeps the manifest
bound to ordinary directory contents without adding a general sandbox or
archive format.

### F-008 — Ownership lock paths could follow symlinks

Status: **resolved on 2026-12-24**. `acquire_file_ownership()` previously used
text-mode `Path.open()` for sibling lock files, so a pre-existing symlink at a
lock path could redirect the open and advisory lock to an unrelated file. Lock
creation now uses `O_NOFOLLOW`; a symlinked lock is rejected before opening its
target, while documented state and audit symlink aliases continue to resolve to
their canonical targets. This is local filesystem-boundary hardening, not a
replacement for authenticated writers or protection from uncooperative users.

## Maintainability and Scope Debt

- `RiskCore` combines validation, risk math, sleeve accounting, sequencing and
  persistence in one roughly 1,700-line class.
- `SidecarEngine` combines route parsing, authentication, serialization,
  persistence and HTTP lifecycle in one module.
- `PaperSession` and `HyperliquidPublicClient` combine transport, feed health,
  simulated execution, settlement, reporting and lifecycle behavior.
- `strategy_research.py` mixes orchestration, replay and accounting models.
- `tests/test_hardening.py` is a 5,000-line cross-subsystem suite; failures do
  not identify a clear ownership boundary.
- CI action references and Ruff/Mypy versions are pinned; Mypy now covers the
  original eight files plus the matched-protocol, audit and verification
  modules (16 files total) and is provisioned by CI rather than the base
  environment. Broader package coverage remains intentionally deferred.
- The conceptual Solidity blueprint, paper runner and research collectors share
  a package but have different trust and readiness models; this creates false
  production-readiness signals unless the boundaries stay explicit.

## Simplification Architecture

The next implementation tranches are deliberately bounded:

1. Add a pure reduction-matching helper and regression tests; keep the public
   `RiskCore` facade and all non-reduction formulas unchanged.
2. Add a sidecar durable commit/recovery record with one recovery decision:
   either the checkpoint and audit agree, or startup enters an explicit
   ambiguous-commit halt. Do not introduce a distributed transaction layer.
3. Add explicit incomplete-run classification and recovery-bundle verification
   to the archive layer.
4. Extract shared research primitives for schedules, slot capture, manifests
   and status reporting; status/specification plumbing is complete, while
   capture and slot semantics remain version-adapted. Retain version adapters
   for existing archives.
5. Split modules behind compatibility facades only after the above invariants
   have regression coverage.
6. Split tests by subsystem and broaden the pinned CI type-check scope after
   behavior stabilizes.

## Checkpoints

| Checkpoint | Required evidence | Commit |
| --- | --- | --- |
| C1 freeze | live state, halt verification, bundle digest, status classification | unsigned |
| C2 inventory | this matrix, interfaces, trust boundaries and debt register | unsigned |
| C3 correctness | reproductions and regression tests for F-001–F-003 | unsigned |
| C4 durability/research | commit recovery and incomplete archive behavior | unsigned |
| C5 simplification | compatibility boundaries and focused suite results | unsigned |
| C6 acceptance | full suite, optimized suite, Ruff, Mypy scope, Foundry and go/no-go | unsigned |

No live collection is authorized. The previous 72-hour authorization was
premature and is superseded by the pending 24-hour protocol review. A new
source, host, destination or run requires all review gates to pass and explicit
user authorization.

## Implementation Progress

- **C1/C2 complete (2026-12-24):** V4-R1 halted and preserved; inventory,
  trust boundaries and debt register committed.
- **C3 complete:** `RiskCore` now requires a matching recorded position for
  `reduce_only` approval and rejects ghost or incompatible reductions while
  preserving the emergency bypass for ordinary clock, telemetry and fault
  gates. `research.archive.classify()` now identifies missing or malformed
  completion manifests as `incomplete` rather than leaking filesystem or
  manifest-shape exceptions.
- **C4 complete (2026-12-24):** Sidecar commits now leave a durable `.commit` intent
  marker and enter `AUDIT_STATE_COMMIT_INCOMPLETE` on restart if it remains.
  Shared matched-protocol specification validation and incomplete-status
  reporting now live in `research/matched_common.py` across V1–V4, while the
  archive failure parser is shared by matched, clock and boundary readers;
  malformed JSON and invalid-encoding failure manifests are explicit failures.
  Archive verification also classifies non-directory paths and malformed status
  encodings instead of leaking filesystem or decoder exceptions; symlinked
  archive roots, artifacts and non-regular entries are rejected before hashing.
  Incomplete matched progress also ignores symlinked slot paths instead of
  following them as recorded evidence. All matched, boundary and clock
  progress readers now apply the shared archive filesystem boundary before
  reading manifests or slot data.
  Capture semantics remain version-adapted. Boundary progress intentionally retains its
  legacy nested `failure` field, unlike the top-level matched and clock error;
  normalizing that public shape requires a compatibility review. Failure
  injection now covers state-file replacement failure after audit publication.
  Ownership lock creation now rejects pre-existing symlinked lock paths without
  changing supported canonical state/audit symlink aliases. Hard-link aliases
  remain explicitly unsupported and documented rather than silently treated as
  equivalent ownership identities.
- **C5 complete (bounded, 2026-12-24):** The compatibility review keeps the
  public `RiskCore`, `SidecarEngine` and versioned matched adapters intact.
  Shared specification/status, failure-manifest and filesystem-boundary
  plumbing now has focused regression coverage, but a broad module split is
  not justified: V1–V4 capture and audit semantics differ, and a facade-only
  split would add import and drift risk without a new invariant. No expansion
  or generic capture engine is approved.
- **C6 authorized for one bounded run (2026-12-24):** The prior 72-hour
  authorization was withdrawn before launch. The fixed 24-hour protocol,
  verifier, documentation reconciliation and validation evidence are complete;
  this authorization permits exactly one fresh read-only collection and does
  not make the system production-ready or authorize a second run.
- **24-hour protocol complete:** `matched_timing_v4_24h` is a separate
  four-block adapter with 241 targets and independent verification; historical
  V4 remains frozen and no live authorization exists.
- **Validation checkpoint:** `python3 run_all.py` and `python3 -O run_all.py`
  both pass all 11 suites, including 463 adapter/accounting tests, the
  6,000-step adversarial fuzzer, fault injection, research checks, hygiene and
  Foundry. `ruff check .` passes. Mypy 2.5.0 passes the 18 files configured in
  `pyproject.toml` from an isolated temporary target; it is not installed in
  the base environment, so CI still owns dependency provisioning.

## Acceptance State

The operational freeze, bounded correctness/durability review, corrected
24-hour protocol validation and explicit bounded authorization are complete for
one read-only collection. The research infrastructure is **not production-ready**: capture
semantics remain version-adapted, public data do not prove venue truth, local
hashes do not authenticate writers, and paper execution does not establish
live-money safety. Passing tests establish regression coverage, not venue truth
or host/network continuity.

Validation recorded on 2026-12-24:

- `python3 run_all.py`: all 11 suites passed (463 adapter/accounting tests).
- `python3 -O run_all.py`: all 11 suites passed (463 adapter/accounting tests).
- Focused matched V4/V4-24h tests: 7 passed, including 241-target schedule,
  four-block threshold, interruption and two-loss failure cases.
- `ruff check .`: passed.
- Mypy 2.5.0, configured 18-file scope: passed.
- Foundry: 61 Solidity tests passed through the runner.
- `systemctl --user list-units --type=service 'research-*'`: no active project unit.

Open before any future run: obtain a new review and explicit authorization for
any second collection. The remaining paper, provenance and security limitations are
documented rather than hidden; compatibility-facade splits and generic capture
refactoring remain explicitly deferred to avoid over-engineering. CI action
references and developer tool versions are immutable in the workflow and
project metadata.
