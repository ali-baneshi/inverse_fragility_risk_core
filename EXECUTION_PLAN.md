# Historical pre-release execution record

This preserves the checklist and observations from the earlier pre-release
engineering audit. It is a historical record, not an active release plan; its
verification statements refer to that earlier work. The separate synthetic
research closure is documented in `research/PREREGISTRATION.md` and
`reports/FINDINGS.md` and does not establish production readiness.

- [x] Phase 0: inspect the repository and record the baseline.
- [x] Phase 1A: verify leg accounting, asset identity, capital-flow recovery
  and replay, timelock activation, floor buffering, and bounded stress math.
- [x] Phase 1B: verify HTTP framing, schemas, readiness, reservation bounds,
  fault timing, audit validation, CLI failure handling, and adapter fills.
- [x] Phase 1C: verify shutdown retries, exchange-time funding boundaries,
  candle windows, reservation cleanup, bounded statistics, and feed errors.
- [x] Phase 1D: verify X-Ray moments and deployment gates, daily volatility,
  carry and vault accounting, research replay, and snapshot integrity.
- [x] Phase 1E: verify Solidity portfolio repricing, oracle age, asset and
  floor validation, sweep rounding, structural limits, and reduce-only paths.
- [x] Phase 2: verify optimized Python checks, runner paths, package install,
  license, security policy, CI, and read-only Git privacy and artifact audit.
- [x] Phase 3: move runtime modules, tests, examples, and contracts; verify
  imports, entry points, Foundry source boundaries, and repository hygiene.
- [x] Phase 4: run both full suites, multi-seed fuzzing, CLI and HTTP lifecycle
  drills, continuous 30-minute operational soak, metrics, and forensics.
- [x] Phase 5: reconcile every requested document with verified behavior and
  provenance; repeat the final release gates and inspect working-tree hygiene.

Baseline: `python3 run_all.py` passed all 11 suites. `python3 -O run_all.py`
refused to run because assertions are currently required. Foundry at
`~/.foundry/bin/forge` passed 47 tests; the first `forge` on `PATH` is a
different program. A public-data connectivity probe timed out.

After reorganization and cleanup, both full runner modes pass all 11 suites;
Foundry passes 61 tests. Ruff, scoped mypy, isolated editable installation,
foreign-working-directory execution, and hygiene pass. The public feed later
responded, and the final-code public-data soak completed 1,860.181 paper seconds
with verified audit/checkpoint binding and clean shutdown. `RELEASE_AUDIT.md`
maps findings to regression tests and records limitations and run evidence.
After recording the completed soak, both full runner modes passed all 11 Python
verification suites and the available Foundry suite; Ruff and scoped mypy also
passed. Local verification used Python 3.14.7; the configured Python 3.10–3.13
CI matrix remains to be exercised by the hosting service.
