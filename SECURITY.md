# Security policy

This is research software, not a trading, custody, or order-management system.
The conceptual Solidity contract is unaudited and cannot verify off-chain venue
state or execute trades. Do not rely on it to protect live funds.

## Reporting vulnerabilities

Please report suspected vulnerabilities privately through the repository's
GitHub security advisory mechanism. Do not publish working exploits or secrets
in a public issue. Include affected revision, a minimal reproduction, impact,
and any proposed mitigation. Maintainers will acknowledge reports on a
best-effort basis, normally within seven days, and coordinate disclosure and
remediation as resources permit. Only the current default branch is supported;
there are no supported released versions yet.

## Trust boundaries

The sidecar trusts its callers to supply correct snapshots and execution data.
Bearer credentials do not encrypt HTTP: bind only to loopback or use a trusted
reverse proxy with authenticated TLS/mTLS and appropriate network controls.
Prefer environment-provided tokens to command-line arguments, which may be
visible in process listings and shell history. Protect state, audit files, and
the host from unauthorized modification.

The audit chain uses unkeyed SHA-256 and is not externally anchored. It can
detect many accidental or partial changes but cannot authenticate a writer or
detect coordinated replacement or matching rollback of audit and state. Keep
independent, protected checkpoints if stronger evidence is required. Disabling
auditing disables this evidence; `/health` reports that condition.

`/health` sets `audit_enabled` to false and includes `AUDIT_DISABLED` among
readiness reasons when `--audit ""` is used. Health is not proof of venue or
feed integrity. Protect tokens from command-line and process-list disclosure.

The paper runner uses public data and simulated fills. Neither paper results nor
offline research validate execution, liquidity, liquidation behavior, venue
truth, security, or future performance.

## Evidence handling

Treat run directories as sensitive operational records even when their
market inputs are public. Strategy IDs, positions, file paths and console
output can disclose local information. Keep private credentials out of
logs and archives. Preserve an access-controlled original and review a
copy before sharing. A matching local digest cannot authenticate its own
manifest. Compare transferred evidence against a separately trusted digest
before extraction. See the [operator runbook](docs/05_API_CLI_AND_OPERATIONS_GUIDE.md)
and [evidence inventory](reports/README.md).
