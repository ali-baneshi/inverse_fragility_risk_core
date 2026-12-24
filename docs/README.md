# Documentation map

Choose a path by the question you need to answer. Commands assume a checkout
of the repository and a shell at its root. A protocol describes what was
specified; a report describes what was observed. Neither replaces the
current interface contract.

| Question | Start here | Check against |
| --- | --- | --- |
| What is the project for? | [Quickstart and scope](../README.md) | [First principles](01_FIRST_PRINCIPLES_AND_PHILOSOPHY.md) |
| What does an approval mean? | [Architecture and equations](02_ARCHITECTURE_AND_DESIGN_TRADEOFFS.md) | [Core implementation](../inverse_fragility/risk_core.py) |
| How do I operate the CLI, sidecar or paper runner? | [Interface and operations guide](05_API_CLI_AND_OPERATIONS_GUIDE.md) | [Security and trust boundaries](../SECURITY.md) |
| How do I design or review a study? | [Research and execution playbook](04_RESEARCH_EXECUTION_AND_DEFI_PLAYBOOK.md) | [Runnable workflows](../research/README.md) |
| What was observed? | [Evidence guide](03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md) | [Findings and limitations](../reports/RESEARCH_UPDATE.md) |
| What can I reproduce? | [Report inventory and retention](../reports/README.md) | [Registered evidence](../reports/registry.json) |
| What is being reviewed now? | [System review and simplification register](SYSTEM_REVIEW.md) | [Operational freeze and findings](../reports/RESEARCH_UPDATE.md#system-review-freeze) |

## Study map

| Question | Design or method | Evidence |
| --- | --- | --- |
| Does the original screen permit participation? | [Frozen synthetic protocol](../research/PREREGISTRATION.md) | [Original findings and comparison commands](../reports/FINDINGS.md) |
| What changes when risk control participates? | [Active-risk protocol](../research/ACTIVE_PROTOCOL.md) | [Pilot](../reports/pilot-v1.json) and [confirmation](../reports/confirmation-v1.json) |
| Did historical strategies qualify? | [Expanding study](../research/walk_forward.py) | [Failed attempt](../reports/history-v1.json) and [development folds](../reports/history-v2.json) |
| What did the recorded books display? | [Boundary diagnostics](../research/boundary_depth.py) | [Two hourly pairs](../reports/boundaries-v1.json) |
| Does timing differ from a later control? | [Matched pilot protocol](../research/MATCHED_PROTOCOL.md) | [V1 results and exclusions](../reports/RESEARCH_UPDATE.md#matched-timing-pilot-v1): only four of six primary pairs were usable. |
| Where did requests fail? | [V2 protocol](../research/MATCHED_PROTOCOL_V2.md) | [V2 results and timings](../reports/RESEARCH_UPDATE.md#matched-timing-v2): four context timeouts and one spot timeout. |
| Can three requests meet the same limits? | [V3 protocol](../research/MATCHED_PROTOCOL_V3.md) | [V3 results](../reports/RESEARCH_UPDATE.md#matched-timing-v3): six of six primary pairs qualified in one run. |
| Does coverage persist across days? | [V4 protocol](../research/MATCHED_PROTOCOL_V4.md) | [V4 interruption and recovery](../reports/RESEARCH_UPDATE.md#matched-timing-v4-interruption): 151 of 721 targets recorded; no coverage decision. |
| Can the host stay on schedule overnight? | [Clock rehearsal](../research/README.md#clock-rehearsal) | [Clock V1 results and recovery](../reports/RESEARCH_UPDATE.md#clock-rehearsal-v1): all 1,440 ticks passed in one offline day. |
| How do I check the separate 24-hour replication? | [V4-24h operations](../research/README.md#matched-v4-24h-operations) | No new live run is authorized; [V4-R1 historical launch and halt](../reports/RESEARCH_UPDATE.md#matched-timing-v4-r1-launch) remains incomplete. |

## Reading historical records

The [implementation chronology](06_IMPLEMENTATION_LOG.md), [entry-fill case
study](07_FIX_ENTRY_FILL_POSITION_TRACKING.md), [audit index](audit_runs/INDEX.md),
[release audit](../RELEASE_AUDIT.md), [pre-release checklist](../EXECUTION_PLAN.md)
and [readiness assessment](PRODUCTION_READINESS_PLAN.md) retain their original
scope. Use them to understand earlier defects, not to choose current commands
or infer that a later system passed the same tests. The [change log](../CHANGELOG.md)
records changes rather than certifying a release.

Current hard limits: no authenticated independent venue ledger, no automatic
recovery of outstanding orders, no guarantee of fill or solvency, and no
production authorization. A successful test run establishes only what its
fixtures and assertions cover.
