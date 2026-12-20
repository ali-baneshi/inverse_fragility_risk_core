# 06 — Historical implementation record

This index is not a current specification or readiness certificate. The 43-section chronology:

```bash
git show d6d2cfa3714281dbf60de9c5f917a6a306436d9a:docs/06_IMPLEMENTATION_LOG.md
```

Git blob: `06c1d0d95722d14479a4de8b36c7fa46eaf0cb27`; SHA-256: `df1b2760080511b44696003134ff250362f075222de3f0b75be176dc7292f80d`. It covers initial architecture, sidecar, execution, risk, research and `v0.2.2`–`v0.2.4` work. Claims were not reverified; several original feeds were not retained.

The [readiness assessment](PRODUCTION_READINESS_PLAN.md) records earlier
limitations. For current behavior consult the [operator guide](05_API_CLI_AND_OPERATIONS_GUIDE.md).
See the [audit index](audit_runs/INDEX.md) for later runs and the
[evidence guide](03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md) for research.

The pre-release working tree reorganizes the Python package under `inverse_fragility/`, examples under `examples/`, tests under `tests/` and Solidity under `contracts/`. It adds schema-10 recovery-flow accounting, bounded reservations, disk-backed paper history, research integrity checks and security/packaging governance. These changes are a new implementation state; the archived chronology above is not evidence that this state was tested.
