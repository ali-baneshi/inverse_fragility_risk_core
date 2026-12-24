# 05 — API, CLI, Sidecar & Operations Reference

The Python modules use the Python 3.10+ standard library. State-file ownership uses POSIX `fcntl`; public HTTPS also requires working system CA trust and network access. Solidity tests require Foundry separately.

---

## 1. Repository Map

See the architecture overview and verification commands in `README.md`. `contracts/test/ExAnteRiskGuard.t.sol` tests the Solidity blueprint; `examples/`, `tests/`, and `run_all.py` provide offline checks, with 11 verification suites in the runner.

---

## Current financial boundary changes

**Verified in code:** Position notional must be positive and finite; a flat sleeve cannot have an unrealized mark. Closing needs a position and post-startup snapshot and cannot consume an opening reservation. For one position, supplied asset and side must match and oppose it. Multiple unidentified positions require a corrected snapshot with unique IDs and marks summing to the sleeve mark within `1e-8`; synthetic unidentified entries coexist with independently identified snapshot legs. Partial releases cannot cross zero; completed releases reconcile within the snapshot tolerance. Partial closes retain notional until a later snapshot. Invalid fills and snapshots fault-halt.

Canary entries respect price capacity; completed returns at or below −100% are accepted and positive cumulative returns saturate at the largest finite float. Negative marked sleeve equity persistently halts. A `reduce_only` intent must match a recorded position by sleeve, asset, venue, collateral and opposing side, then bypasses ordinary core gates; its accounting fill can still fail. An integrity halt blocks evaluation of unmatched reductions.

`RiskCore.evaluate` relies on the caller's `reduce_only` flag: after syntactic
validation it checks for a recorded position with matching sleeve, asset, venue,
collateral and opposing side, then bypasses the clock and ordinary risk gates.
It rejects a ghost or incompatible reduction, but does not compare dollar
notional with entry notional because market movement can change close value. The venue adapter must still verify
actual execution and residual exposure; a sidecar
integrity halt can block evaluation before the core is called.

Schema 10 saves positions, marks, reservation cap, recovery-flow accounting and latest sequenced cashflows, closes and capital flows. Version 5 saves positions without cashflow identity history; version 4 omits positions. Versions 1–6 with sleeves require independently reconciled close history, versions 1–7 capital history: each confirmation needs a fresh non-mismatched snapshot, no in-flight orders and separate fault acknowledgement. Positive v1–3 sleeves remain permanently fault-halted because clipped losses cannot be ruled out; zero-equity or insolvent legacy sleeves are rejected. Preserve state and reconcile externally.

**Verified in code:** Aggregated equity, capital-flow scaling and cash/mark values must remain finite; `cumulative_realized_pnl` starts at zero when older state omits it.

**Modeling assumption:** Adapters supply truthful IDs, marks, cashflows and sequences.

**Out of scope / not guaranteed:** Checks do not prove venue truth, execution quantity, historical identity or adapter attestation. Pre-v6 cashflows and pre-v8 capital flows lack identities; new producers or reassigned sequences evade bounded deduplication. Opening fills and sequenced cashflows can precede a post-restart snapshot; new risk cannot. The paper broker is not atomically persisted with the core.

## 2. `RiskConfig` Parameter Reference (`risk_core.py`)

All numeric values must be finite numbers, not booleans; `canary_unlock_trades` must be an integer.

| Parameter | Default | Valid range | Meaning |
| :--- | :---: | :--- | :--- |
| `min_s_price` | `10.0` | `> 0` | Minimum modeled adverse-move sigmas to the sleeve floor. |
| `max_s_struct` | `0.30` | `(0, 1]` | Maximum modeled fault-domain notional divided by total equity. |
| `initial_floor_ratio` | `0.80` | `(0, 1)` | Initial sleeve floor as a fraction of allocated equity. |
| `canary_floor_ratio` | `0.85` | `(0, 1)` | Candidate floor ratio when exiting Canary. |
| `vol_floor` | `0.03` | `> 0` | Minimum daily volatility input to the sizing model. |
| `hedge_alpha` | `0.25` | `[0, 1]` | Residual risk weight applied to the smaller opposite-side dollar-vol bucket. |
| `lease_ttl_sec` | `30.0` | `> 0` | Local snapshot lease; age equal to the limit remains valid. |
| `max_recon_drift` | `0.02` | `[0, 1]` | Maximum relative mismatch for a positive marked ledger. |
| `canary_ratio` | `0.05` | `(0, 1]` | Canary sleeve exposure cap before stress scaling. |
| `canary_unlock_ret` | `0.12` | `>= 0` | Required compounded adapter-supplied completed-trade return. |
| `canary_unlock_trades` | `15` | integer `>= 0` | Required completed trades in Canary. |
| `canary_unlock_sec` | `86400.0` | `>= 0` | Required elapsed time measured by the latest accepted snapshot timestamp. |
| `max_slippage_vol_mult` | `0.5` | `>= 0` | Adverse slippage threshold relative to the un-stressed daily volatility reference. |
| `config_timelock_sec` | `86400.0` | `> 0` | Delay applied to configuration changes classified as loosening. |
| `max_in_flight_reservations` | `1024` | integer `[1, 1000000]` | Maximum outstanding entry reservations. |

---

## 3. Python Core API (`risk_core.py`)

```python
from inverse_fragility.risk_core import Position, RiskConfig, RiskCore, TradeIntent

core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.04))
core.register_sleeve("trend_A", allocated_equity=10000.0)
core.on_snapshot(timestamp=1700000000.0, confirmed_total_equity=10000.0,
                 positions=[], asset_daily_returns={"BTC": 0.04},
                 sleeve_unrealized_pnl={"trend_A": 0.0}, market_stress_mult=1.0)
intent = TradeIntent("trend_A", "BTC", "binance", "USDC", "long", 8000.0,
                     horizon_days=3.0, reduce_only=False, risk_roots=("BTC",))
core.validate_intent(intent)
decision = core.evaluate(intent, now=1700000001.0)
if decision.order_id is None:
    raise RuntimeError(f"entry rejected: {decision.reason}")
filled_qty = decision.approved_notional / 95000.0
entry_price = 95050.0
core.on_fill(order_id=decision.order_id, strategy_id="trend_A", realized_pnl=0.0,
             raw_return=0.0, timestamp=1700000002.0, expected_price=95000.0,
             actual_price=entry_price, asset="BTC", side="long", is_close=False,
             counts_for_canary=False, filled_notional=filled_qty * entry_price)
core.register_close_producer("example", "example close stream")
exit_price = 100000.0
pnl = filled_qty * (exit_price - entry_price)
core.on_fill(order_id=None, strategy_id="trend_A", realized_pnl=pnl,
             raw_return=pnl / (filled_qty * entry_price), timestamp=1700086400.0,
             expected_price=exit_price, actual_price=exit_price, asset="BTC", side="short",
             is_close=True, counts_for_canary=True, released_unrealized_pnl=None,
             close_producer="example", close_sequence=1, execution_id="example-fill-1")
sweep = core.suggest_vault_sweep("trend_A", sweep_ratio=0.40, trigger_pct=0.10)
if sweep > 0:
    core.record_capital_flow("trend_A", -sweep, True, "example-capital", 1, 1700086401.0)
```

This example models confirmed complete fills without fees. The external withdrawal must occur before recording a capital flow; cancel an entry only when no order remains live. `market_stress_mult` is optional and can come from `market_stress.compute_crypto_stress_mult`.

Contract notes for the current core, including post-`v0.2.4` fixes:

- Volatility observations, intents, positions and slippage use stripped uppercase asset identities. `get_vol_state(asset)` returns `VolState` or `None`; `vols` uses canonical keys. Duplicate snapshot return aliases fault; legacy aliases merge by component-wise maximum and persist canonically.
- Reservation-backed entries require positive finite `filled_notional` (executed quantity times price) in `RiskCore.on_fill` or `/fill`; invalid or missing values halt without settling. Do not supply it for closes or reservation-free cashflows. Settle only after the remainder is no longer live. Until the next snapshot, position notional is the greater of reservation and execution.
- Reservation-free non-close cashflows require `cashflow_producer`, `cashflow_sequence`, zero `raw_return` and `counts_for_canary=False`; order, price, side, asset and position fields are invalid. Producers use 1–128 ASCII letters, digits, `_`, `.`, `:`, or `-`; at most 128 are retained. Sequences increment contiguously from 1 through `2^63-1`. An identical latest `(strategy_id, realized_pnl, sequence)` retry leaves equity unchanged and audits `fill_duplicate`. Conflicts, gaps, old sequences, invalid identities and exhausted limits fault; fresh identities and pre-v6 events cannot be deduplicated against earlier activity.
- Closes require registered `close_producer`, contiguous `close_sequence` from 1 and immutable `execution_id`. Capital flows use cashflow producer syntax and limits, with contiguous sequences from 1. Each stream's identical latest retry returns `False` from core or `duplicate: true` via `/fill` or `/capital_flow`; conflicts, gaps and older sequences fault. Newly recorded close digests canonicalize the asset, so case and surrounding whitespace may differ on a retry. Older checkpoints contain a digest of the original spelling; exact legacy retries remain valid, but a differently spelled retry can fault because that spelling cannot be recovered from the digest. Adapters must durably coordinate identities and sequences, retain venue-event mappings and reconcile independently; new producers or reassigned sequences evade bounded deduplication.
- Applied capital flows, including zero, gate new risk until an accepted reconciled snapshot within tolerance, not necessarily at a later timestamp; identical retries leave `recon_mismatch` unchanged. The gate cannot revoke orders: cancel/reconcile them and record fills. Identical latest close, cashflow and capital-flow retries precede the high-water timestamp check.
- Direct `record_capital_flow` validation/accounting `ValueError`s, including omitted declared arguments, set sticky `INVALID_CAPITAL_FLOW` without changing financial state or sequence; callers must persist the fault. Extra positional or unknown keyword arguments fail binding before the method runs and cannot set it. A nonzero flow entirely absorbed by sleeve or confirmed-equity float arithmetic is rejected, not arbitrary float rounding.
- Execution notional records the opening fill, not later price changes. Supply timely authoritative position snapshots. Slippage can breach a limit on an executed fill; the gate accounts for it on later orders but cannot reverse it.
- Let `ledger = max(0, sum(equity + min(0, unrealized_pnl)))`. `total_equity` is `ledger` without confirmed equity, otherwise `max(0, min(confirmed_total_equity, ledger))`. For reconciliation, `on_snapshot` compares confirmed equity with the signed marked ledger `sum(equity + unrealized_pnl)`: if positive, mismatch means `abs(confirmed - marked) / marked > max_recon_drift`; otherwise it means `abs(confirmed - marked) > 1e-6`.
- Entering or restarting Canary uses `max(last_snapshot_ts, fill_timestamp)`, preventing an old heartbeat from backdating `canary_entered_at`.
- Entry approvals round down to cents within capacity; sub-cent capacity is rejected. Overflowing cent scaling or an unrepresentable downward value returns `NOTIONAL_ROUNDING_OVERFLOW`. `reduce_only` exits preserve sub-cent dust and never exceed requested notional.
- New risk returns `NON_FINITE_PRICE_RISK` if effective volatility, dollar-volatility contributions or buckets, price capacity or survival distance overflow or underflow outside positive finite domains. This does not verify inputs.
- Before reserving, the core recomputes post-rounding survival distance; below `min_s_price` returns `PRICE_SURVIVAL_ROUNDING`. An unrounded post-decision structural ratio above `max_s_struct` returns `STRUCTURAL_LIMIT_EXCEEDED`, including unrelated existing or float-boundary breaches. These comparisons neither close positions nor maintain continuous invariants.
- Loosenings reject an unrepresentable deadline. Representable deadlines round upward when needed to preserve the delay; `TIMELOCKED_UNTIL_<ts>` displays a timestamp rounded up to a whole second. Activation requires a qualifying snapshot.
- `suggest_vault_sweep` rejects non-finite values, `sweep_ratio` outside `(0, 1]`, and negative `trigger_pct`.
- `RiskCore.load_state` rejects non-object root, `cfg`/`sleeves`/`vols`, sleeve or volatility entries, and pending configs without finite activation times. Unknown root keys are ignored.
- Canary unlock sets the survival floor to `max(canary_floor_ratio, initial_floor_ratio) * equity` and resets the EMA to current positive realized equity.

---

## 4. HTTP Sidecar Reference (`sidecar.py`)

Start the isolated process in the background, retaining its PID in the same shell:
```bash
export RISK_OPERATOR_TOKEN="$(openssl rand -hex 32)"
export RISK_TRADER_TOKEN="$(openssl rand -hex 32)"
python3 -m inverse_fragility.sidecar --host 127.0.0.1 --port 8765 --state state.json --audit audit.jsonl &
sidecar_pid=$!
```

Once it is listening, check health from that shell:

```bash
curl -H "Authorization: Bearer $RISK_TRADER_TOKEN" http://127.0.0.1:8765/health
```

Both tokens are required and must differ unless `--allow-insecure-local-dev` is explicitly used on loopback. Configured tokens must be nonempty ASCII without surrounding whitespace; a non-ASCII bearer is rejected. Both operator and trader tokens can read health; only the operator token can access control-plane routes and only the trader token can access trading routes. HTTP is unencrypted; do not expose it outside a protected local environment without an authenticated TLS proxy.

### Sidecar options

| Option | Default | Boundary |
| --- | --- | --- |
| `--host` | `'127.0.0.1'` | `localhost` binds explicitly to IPv4 `127.0.0.1`; numeric IPv6 literals use an IPv6 socket. |
| `--port` | `8765` | Integer passed to the socket server. |
| `--state` | `'state.json'` | Persistent core checkpoint. |
| `--audit` | `'audit.jsonl'` | An empty value disables auditing and audit-to-state binding. |
| `--operator-token` | `os.environ.get('RISK_OPERATOR_TOKEN')` | Required when authentication is enabled. |
| `--trader-token` | `os.environ.get('RISK_TRADER_TOKEN')` | Required and distinct from the operator token when authentication is enabled. |
| `--allow-insecure-local-dev` | `False` | Disables authentication only for `127.0.0.1`, `::1`, or `localhost`; the last is bound as numeric `127.0.0.1`. |
| `--max-workers` | `8` | Positive integer; excess concurrent requests receive `503`. |

### HTTP routes

| Method & Route | Request Body (JSON) | Response |
| :--- | :--- | :--- |
| `GET /health` | — | Process liveness and global gate state: `status`, `risk_gate_ready`, `readiness_reasons`, `audit_enabled`, `snapshot_age_sec`, equity, sleeves, reservations, reconciliation, faults, and active `cfg`. |
| `POST /acknowledge_fault` | `{"reason": "operator reconciled order X"}` | Clears an ordinary sticky fault after an audited acknowledgement; unresolved insolvency, unverified legacy equity, and unconfirmed legacy close or capital history cannot be cleared. |
| `POST /register_sleeve` | `{"strategy_id": "A", "equity": 5000}` | Registered `SleeveState`. |
| `POST /register_close_producer` | `{"producer": "venue-feed", "reason": "operator established identity"}` | Registers a close stream at sequence zero; at most 128 producers. |
| `POST /confirm_close_history` | `{"reason": "independently reconciled legacy close history"}` | Confirms pre-v7 close history only with a fresh non-mismatched snapshot and no in-flight orders; fault acknowledgement is separate. |
| `POST /confirm_capital_history` | `{"reason": "independently reconciled legacy capital history"}` | Confirms pre-v8 capital history only with a fresh non-mismatched snapshot and no in-flight orders; fault acknowledgement is separate. |
| `POST /start_canary` | `{"strategy_id": "A"}` | `{"ok": true, "sleeve": ...}`; restarts that sleeve's Canary probation using the server clock without renewing the snapshot lease. |
| `POST /snapshot` | `{"total_equity": 10000, "positions": [...], "asset_daily_returns": {...}, "sleeve_unrealized_pnl": {...}, "market_stress_mult": 1.0}` | `{"ok": true, "recon_mismatch": false}`. `positions` is required; `[]` explicitly asserts flat and omission faults. The server clock is the lease timestamp. |
| `POST /evaluate` | `{"intent": {"strategy_id": ..., "asset": ..., "venue": ..., "collateral": ..., "side": ..., "desired_notional": ...}}` | `Decision` JSON (`action`, `approved_notional`, `s_price`, `s_struct`, `reason`, `order_id`). |
| `POST /fill` | `{"order_id": null, "strategy_id": "A", "position_id": "...", "realized_pnl": 120.0, "raw_return": 0.04, "trade_realized_pnl": 120.0, "expected_price": ..., "actual_price": ..., "asset": ..., "side": "short", "is_close": true, "counts_for_canary": true, "released_unrealized_pnl": null, "close_producer": "venue-feed", "close_sequence": 1, "execution_id": "venue-fill-1"}` | `{"ok": true}` for a valid close; `position_id` and mark release are required where applicable. |
| `POST /fill` cashflow | `{"strategy_id": "A", "realized_pnl": -1.0, "raw_return": 0.0, "is_close": false, "counts_for_canary": false, "cashflow_producer": "funding-A", "cashflow_sequence": 1}` | `{"ok": true}` when applied; `{"ok": true, "duplicate": true}` for an identical retry of the latest event. |
| `POST /cancel` | `{"order_id": "..."}` | Releases the matching `In-Flight` reservation, if present. An unknown ID also returns success; this is not confirmation of venue cancellation. |
| `POST /capital_flow` | `{"strategy_id": "A", "delta_amount": -600.0, "is_vault_sweep": true, "capital_flow_producer": "custody-feed", "capital_flow_sequence": 1}` | Updates sleeve equity/floor/vault HWM and gates new risk pending reconciliation; existing orders remain live. Returns `duplicate: true` for an identical latest retry. Invalid inputs attempt a sticky fault and `capital_flow_rejected` audit. |
| `POST /config` | `{"updates": {"min_s_price": 12.0}}` | `APPLIED_IMMEDIATELY` (tighten) or `TIMELOCKED_UNTIL_<ts>` (loosen). |
| `POST /seed_returns` | `{"asset": "BTC", "returns": [0.01, -0.02, ...]}` | Seeds volatility without renewing the Dead-Man's Lease. |

Allowed top-level keys are listed below. Required combinations depend on the route and fill kind; nested intent and position objects follow their core schemas. Neither `now` nor `timestamp` is an accepted top-level POST field.

| Route | Allowed top-level keys |
| --- | --- |
| `/snapshot` | `total_equity`, `positions`, `asset_daily_returns`, `sleeve_unrealized_pnl`, `market_stress_mult` |
| `/fill` | `order_id`, `strategy_id`, `realized_pnl`, `raw_return`, `expected_price`, `actual_price`, `asset`, `side`, `is_close`, `counts_for_canary`, `released_unrealized_pnl`, `trade_realized_pnl`, `filled_notional`, `position_id`, `cashflow_producer`, `cashflow_sequence`, `close_producer`, `close_sequence`, `execution_id` |
| `/evaluate` | `intent` |
| `/cancel` | `order_id` |
| `/register_sleeve` | `strategy_id`, `equity` |
| `/register_close_producer` | `producer`, `reason` |
| `/confirm_close_history` | `reason` |
| `/confirm_capital_history` | `reason` |
| `/capital_flow` | `strategy_id`, `delta_amount`, `is_vault_sweep`, `capital_flow_producer`, `capital_flow_sequence` |
| `/config` | `updates` |
| `/seed_returns` | `asset`, `returns` |
| `/acknowledge_fault` | `reason` |
| `/start_canary` | `strategy_id` |

Sidecar `/snapshot` and CLI snapshots require `positions`: `[]` asserts flat. Omission faults the sidecar; CLI `eval` loads state, rejects the snapshot and persists a sticky `CLI_SNAPSHOT_REJECTED` fault when no earlier core fault exists. CLI snapshot persistence errors can still prevent a durable fault. Omitted `market_stress_mult` retains the previous value (initially `1.0`); explicit `1.0` resets it. Retained stress can be stale. Current state requires emitted root and `RiskConfig`, `SleeveState`, `VolState` and `Position` fields, including pending config and in-flight positions; missing schema with v8 capital markers is rejected. Valid nullables remain legal. Field checks do not authenticate state. Older schemas retain defaults and history fences; absent legacy stress defaults to `1.0`, while null, boolean and nonfinite stress are invalid.

HTTP reads `LocalMonotonicClock` under lock (startup wall anchor plus `time.monotonic()`), preventing later in-process wall step-backs, not bad anchors or restart step-backs. Offline engine callers can pass the separate `now=` argument; HTTP POST bodies containing `now` or `timestamp` are rejected as unknown fields. Routes restore captured pre-state on rejection when available. Malformed `/snapshot`, `/fill` or `/capital_flow`, invalid clocks and ordinary clock-read exceptions attempt a sticky fault and `*_rejected` audit: successful writes return `400` (oversized bodies `413`), audit/checkpoint failures `500` and an integrity latch. Audit-clock latches may not be durable. Authentication, scope and oversized-header failures precede accounting faults. Other POST rejections are audited when possible; forensics counts `rejected_events`. GET only accepts `/health`; wrong methods return `405`, unknown paths `404`. Missing, negative or non-integer `Content-Length` returns `400`; bodies over 1 MiB return `413`. A zero-length body is an empty object: `/config` can accept it, while missing mandatory state-route fields are rejected with fail-closed semantics.

**Verified in code:** `/health` returns HTTP `200` even if halted. `status` is `halted` for sticky or integrity faults, `degraded` for other readiness failures, `ok` otherwise. `risk_gate_ready` is false when auditing is disabled (`AUDIT_DISABLED`), on integrity/core fault, reconciliation mismatch, missing or expired local snapshot, unrepresentable snapshot age, clock stepback, no sleeve or nonpositive risk capital. `snapshot_age_sec` uses the local snapshot timestamp. New faults from committed mutations or rejected requests appear on the same event as `fault_entered` and `fault_reason`; forensics counts these and explicit `fault_marked` events without double-counting one record.

**Modeling assumption:** A fresh local snapshot is treated as evidence of a fresh adapter submission, not proof of a fresh exchange book.

**Out of scope / not guaranteed:** `risk_gate_ready` does not promise that any particular intent will pass its sleeve or exposure constraints. Existing audit records cannot retroactively establish unrecorded fault transitions; an audit or persistence failure can prevent an event from being durably recorded. Health does not verify the public feed, paper-broker state, or live order status.

For a completed Canary-counting close, optional `trade_realized_pnl` is adapter-supplied full net PnL corresponding to `raw_return`, including earlier fills, fees and funding. The core checks their signs but does not independently reconstruct PnL; only current-fill `realized_pnl` changes equity. If omitted, it compares `raw_return` to current-fill PnL. The field is invalid on opening or non-Canary fills.

Audit append creates the parent if needed, then flushes and `fsync`s the file and directory. Checkpoint replacement syncs its temporary file and directory; neither establishes full-filesystem or newly created ancestor-directory durability on every storage system.

**Verified in code:** Each new audit event includes `state_hash`, the SHA-256 of the sorted, strict JSON core checkpoint excluding `_sidecar`; the event hash commits to it. Startup with a nonempty audit compares its final event digest and audit head against the checkpoint. A missing digest causes `AUDIT_STATE_CONTENT_UNBOUND`; a differing digest causes `AUDIT_STATE_CONTENT_MISMATCH`. Both halt mutations, including acknowledgement. `forensics.py` exposes the final event's digest as `head_state_hash` but does not by itself compare it to a checkpoint. Duplicate object keys in HTTP requests, CLI JSON, loaded core state, public market responses, and audit records are rejected.

Config and snapshot events include `config_activation` with full old/new configurations when active configuration changes. Forensics counts these, including timelocked snapshot activations, not no-ops or older events lacking evidence. New config events carry `config_changed`; `config_tighten_count` excludes no-op updates when this evidence is present. Historical records without that field retain status-based counting, so a nonempty historical no-op can be counted. Each mutation first writes a durable sibling `.commit` intent marker and removes it only after audit and checkpoint publication; any remaining marker forces `AUDIT_STATE_COMMIT_INCOMPLETE` on restart.

**Out of scope / not guaranteed:** The unkeyed state and audit hashes detect an independently changed checkpoint but do not authenticate it, prevent a coordinated rewrite, or detect rollback to an earlier matching audit/state pair. An engine without an audit file has no audit-to-state binding. Paper-broker state remains outside this checkpoint.

**Upgrade boundary:** Older nonempty audits lack `state_hash` and halt as unbound even when their chain verifies. Preserve both files, independently reconcile orders and balances, and establish a new audited state; no automatic migration or acknowledgement establishes missing history.

Audit append or checkpoint publication errors latch `startup_integrity_halt: "RUNTIME_IO_FAILURE"` and `RUNTIME_INTEGRITY_HALT` in `/health`; only health remains available, and mutations including acknowledgement return `503`. The field's name is historical. Preserve audit, checkpoint, caller records and the `.commit` marker; reconcile before action. A remaining marker on restart produces `AUDIT_STATE_COMMIT_INCOMPLETE` even when the checkpoint happens to contain the mutation, so an ambiguous outcome cannot silently resume. Failure to create the marker is itself an I/O failure and cannot leave a durable restart signal on a filesystem that rejects the marker write. Latest identical sequenced close, cashflow and capital events have bounded deduplication; reconcile ambiguous outcomes, including close ID and timestamp, before retrying.

Each `SidecarEngine` owns canonical state and audit paths until `close()`; use a context manager or close before restarting. Competing sidecars, CLI state operations and cooperating paper/research cleanup fail while either is owned. Persistent sibling `.lock` files use advisory `flock`; do not delete or replace them while processes may run. Lock paths must be regular files, not symbolic links; a pre-existing symlinked lock is rejected without opening its target. Paths must be distinct and cannot end in `.lock`. Symbolic state and audit aliases resolve to targets; do not use hard-link aliases. Protection requires reliable shared `flock` and cooperating processes, not independent copies or uncooperative writers.

---

## 5. CLI Reference (`cli.py`)

For executable examples, see the independent, fresh-path quickstart in `README.md`. `xray` requires a CSV path; `--column` defaults to `return`, `--ruin-dd` to `0.25` (finite and in `(0, 1)`), `--trials` to `1` (positive integer; the README explicitly uses `5`), `--holding-period-days` defaults to `None` and is required for deployment, and `--out` is optional. `init` requires `--state` and repeatable `--sleeve id:equity`, with optional `--plan` and `--now`. `eval` requires `--state` and JSON `--intent`, with optional JSON `--snapshot` and `--now`. The `--now` override is finite Unix seconds and defaults to the local clock; a supplied snapshot timestamp cannot exceed it. `forensics` requires an existing audit-log path.

`cli.py init` refuses existing paths and shares the sidecar's state lock. It needs same-directory hard links. A persistence error after publication can leave the file present; inspect it before retrying.

`cli.py eval` atomically writes state without audit. Approved reservations persist and reduce capacity; this diagnostic CLI cannot fill or cancel them. Use disposable state and never reset a reservation while its order might execute. `forensics` analyzes sidecar or compatible hash-chain logs.

**Verified in code:** Both forensic CLIs return `1` for a broken chain or incomplete numeric metrics and `2` for an empty audit. Hash validity and numeric completeness are separate: `numeric_errors` counts invalid entry amounts or entry action/amount pairs, fill PnL and arithmetic overflows; partial numeric totals are not printed when nonzero. Sidecar startup permits an empty genesis and checks the chain, not historical numeric completeness. Verification runs under both ordinary and optimized Python.

**Out of scope / not guaranteed:** `numeric_errors == 0` does not validate other fields, execution truth, history completeness or authenticity. A hash-valid chain can contain false or malformed records.

**Verified in code:** For a deployable X-Ray report, the exploratory bridge requires `--holding-period-days` and sets `vol_floor = max(report.std_ret / sqrt(holding_period_days), 0.03)`, `min_s_price = max(6.0, ruin_dd / (report.safe_left_f * vol_floor))`, and `initial_floor_ratio = 1 - ruin_dd`. Overfit risk, outlier dependence and extreme bootstrap ruin block deployment. Other caps and Canary can reduce sizing.

**Modeling assumption:** This illustrative calibration converts trade-return volatility to a daily proxy by square-root-of-time scaling and maps `safe_left_f` to a neutral-stress, one-day, single-position starting notional fraction. Independence and the proxy's equivalence to asset volatility are not established by the data.

**Out of scope / not guaranteed:** `safe_left_f` is not an independent position cap. Non-finite moments or bootstrap equity reject the X-Ray; other arithmetic may still overflow. Horizons, hedge credit, equity, prices, fees and rounding change sizing; bootstrap outcomes do not establish future risk, liquidity or profitability.

The registered offline synthetic comparison and its reproduction instructions
are in `research/PREREGISTRATION.md` and `reports/FINDINGS.md`; paired outcomes
are in `reports/synthetic_closure.json`. All three plans blocked deployment, so
the gated outcomes were cash rather than managed positions. The CPython 3.12.8
study uses a fresh `--output` path and no downloaded market data.

---

## 6. Live Public-Data Paper Runner (`hyperliquid_paper.py`)

```bash
python3 -m inverse_fragility.hyperliquid_paper --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/paper_001
```

The runner uses only `POST https://api.hyperliquid.xyz/info` with public payloads: `exchangeStatus`, `l2Book`, `metaAndAssetCtxs`, and `candleSnapshot`. It never signs a request, never reads an API key, and never calls an order endpoint.

### Runner options

These are CLI defaults; seconds are real-valued and fees are separate from funding treatment.

| Option | Default |
| --- | --- |
| `--coin` | `'BTC'` |
| `--strategy-id` | `'paper_btc_momentum'` |
| `--equity` | `10000.0` |
| `--duration` | `900.0` |
| `--poll-sec` | `2.0` |
| `--context-sec` | `10.0` |
| `--lookback-sec` | `300.0` |
| `--max-hold-sec` | `120.0` |
| `--fee-bps` | `5.0` |
| `--horizon-days` | `1.0` |
| `--seed-days` | `130` |
| `--timeout-sec` | `10.0` |
| `--stale-action-sec` | `10.0` |
| `--book-freshness-sec` | `5.0` |
| `--context-stale-sec` | `60.0` |
| `--max-feed-gap-sec` | `60.0` |
| `--max-retries` | `3` |
| `--backoff-base-sec` | `0.5` |
| `--backoff-max-sec` | `8.0` |
| `--out-dir` | `'artifacts/live_latest'` |
| `--clean` | `False` |

`--seed-days` and `--max-retries` parse as integers; other numeric options as floats. Coin and strategy ID must be nonblank, seed days >= 30, retries >= 0, fees finite and nonnegative, other numeric values positive and finite. `--duration` starts after initialization; blocking calls, closing and reporting may extend wall time. Hold limit schedules an exit, not a deadline. `--timeout-sec` is not a total retry deadline; `--clean` is not resume. Broker holds at most one position; output and temporary summary storage grow with the run.

Programmatic `PaperSession` requires a dedicated fresh-looking core: integrity halt, fault, mismatch, position, reservation, existing cashflow/close/capital-flow stream, pending config, unequal confirmed equity, or sleeve/equity state unlike a newly registered matching sleeve are rejected. An existing ticks path fails before producer registration; `run()` exclusively creates it, so a race or second run cannot truncate it. A race after construction can leave the producer registered. Constructors are serialized; other concurrent shared-engine mutations are unsupported. Call `session.close()` after consuming its disk-backed histories, including when an error occurs; the CLI does this on every exit after construction. These checks neither prove history nor recover the broker.

### Session model

| Stage | Behavior |
| :--- | :--- |
| Startup status | `specialStatuses` must be present and `null` or an empty list; missing, other types or nonempty lists stop startup. Local live captures observed `null`; an offline fixture accepts `[]`. This conservative shape check may reject legitimate schema changes; status is not repolled. |
| Volatility seed | Requests 130 days by default and requires the configured number of consecutive closed UTC daily candles. A five-second closure watermark conservatively excludes a just-ended candle, and the previous completed day is accepted during that midnight window. Coin, interval, timestamps and positive finite closes are validated. Close-to-close returns use audited `/seed_returns` without renewing the lease. This assumes the venue's timestamp convention and clock skew within five seconds; it cannot establish price truth. |
| Feed structure | Duplicate JSON keys are rejected. Each book side must be strictly price-ordered with positive finite prices, sizes and representable positive level notionals; prices and sizes cannot be booleans. The selected context requires a unique instrument name and non-boolean market values. Rejected books cannot fill or refresh the lease. |
| Live snapshot | Accepted books mark the broker at mid, renew the lease at local receipt and confirm `broker_cash + unrealized` equity; fills refresh the snapshot before tick recording. At UTC rollover, `new_mid / observed_day_open_mid - 1` is sent only if at least 18 hours elapsed since that open. The greater absolute peak/trough-to-current return is sent at most hourly when at least the unstressed daily volatility; extremes then reset. |
| Funding | At a UTC-hour crossing by exchange book timestamp, exposure triggers `FUNDING_SETTLEMENT_UNRESOLVED` without booking or advancing the cursor; flat advances it. While exposed, a receipt hour later than the book's exchange hour faults; future-dated books fail the feed checks. The runner does not fetch historical funding or settlement oracle prices; this does not assert venue data are unavailable. CLI estimates are disabled. Programmatic `PaperConfig.allow_estimated_funding=True` opts into a non-strict one-hour `-signed_notional * funding_hourly` model using a context mark when available and a polled rate that may predate the boundary. Missing, stale, invalid or future context, multi-hour exposure gaps and unexpected duplicate cashflows halt unbooked. Ambiguous estimated-funding responses or broker updates attempt sticky `PAPER_FUNDING_FILL_AMBIGUOUS`; the write can fail. |
| Stress multiplier | `compute_crypto_stress_mult` with `oi_to_spot_ratio = openInterest * markPx / dayNtlVlm`, `abs_funding_annual = abs(funding_hourly * 24 * 365)`, and `liq_wall_dist_pct = 0.15`. For `spread_vs_normal`, use `max(1e-9, latest / median)` over up to 60 session-accepted spreads when the median is positive, otherwise `1.0`. Context is fetched before the current book, so it uses prior accepted spreads. |
| Decision | The default 5-minute momentum probe schedules an entry when the absolute move reaches round-trip friction (`2 * fee_bps + spread_bps`); opposite-sign momentum may schedule an exit below that threshold. Evaluation and attempted fill use a later accepted book, subject to depth and size precision. Stale or stopped entries can be discarded; exits can remain partial. This is a plumbing probe, not a strategy claim. The `--horizon-days` default `1.0` is a modeling choice, not a minimum; it is passed to core and telemetry. |
| Paper fill | Walk L2 VWAP by approved entry notional or exit quantity. A filled side cannot be consumed twice at one exchange timestamp; later actions defer and shutdown needs new depth or fails exposed. A new timestamp does not prove replenishment. Decimal math from parsed-float strings preserves lot flooring, not parsing precision. Entry `partial` describes the initial walk: flooring can leave unused notional when false. Exit `partial` means exposure remains. Floor to polled `szDecimals` (0–8), re-walk and reject quantities that cannot round-trip through finite float. An unrepresentable exact partial-exit remainder faults `PAPER_EXIT_REMAINDER_UNREPRESENTABLE` before accounting. Unfilled sub-lot entries cancel; partial exits stay pending. Precision changes while exposed fault. Long entries/short exits pay asks; short entries/long exits receive bids. Fee = `fill_notional * fee_bps / 10_000` (default 5 bps/side). Before an eligible attempt, `execution.jsonl` records decision, target, precision, levels and book timing; file and directory are synced. Over 100 relevant levels or write failure fails closed, attempting entry cancellation. Tick actions record quantity and levels; earlier failures may leave no record. |
| Clock handling | `LocalMonotonicClock` supplies receive time (wall anchor + `time.monotonic`). Backward exchange timestamps, timestamps frozen longer than `--book-freshness-sec`, timestamps older than that limit or in the future are rejected. Age equal to the limit is accepted. Rejected books cannot renew the lease or fill. Immediately before a fill the runner rechecks book age and funding crossing; normal fills also check feed gap, entries also context and signal age. A rejected entry attempts reservation cancellation. Context or signal expiry and a flat-book hour crossing discard the attempt without a sticky fault; other non-shutdown failures attempt a fault. Shutdown closes may retry on a fresh book. Cancellation or fault persistence can fail. Stale exits retain their original decision-mid reference. |
| Feed health | Failed/rejected books degrade the session until a valid book arrives. Context failures retain prior context and record errors; stale context blocks entries, not exits. Context age is since local receipt, not an exchange timestamp. Rejection ticks retain concurrent context errors and available latencies. Forensics `stale_rejects` counts expired-lease evaluations, not rejected books. At `--max-feed-gap-sec` without an accepted book, the runner attempts `PAPER_FEED_GAP_EXCEEDED` and fails even if flat. If degraded at deadline it first tries a fresh-book reduce-only close if exposed, then attempts `PAPER_FEED_DEGRADED_AT_SHUTDOWN` unless a fault is already latched; it fails even if closed. Checks occur between/after blocking calls, not via an independent watchdog. Exceptions escaping a tick skip shutdown closing and can leave exposure open. |
| HTTP | `http.client` reuses TLS connections and closes on success or failure. HTTP 429 and 5xx use exponential backoff and honor numeric or HTTP-date `Retry-After` across polls. Delays over `--backoff-max-sec` cause local failures until the deadline, not blocking; an invalid `Retry-After` fails the request without imposing a permanent cooldown. Malformed JSON and transient transport failures retry up to `--max-retries`. `requests` counts attempts, `successful_responses` valid JSON HTTP 200 responses, and `retries` retries scheduled within a call. Cooldowns are in memory, not coordinated across processes. |
| Exit | Momentum flip, `--max-hold-sec` or end of run schedules `reduce_only` exits. Shutdown retries eligible pre-fill failures up to three attempts, checks funding before a closing snapshot, and preserves the original exit decision reference across partial fills; ambiguous state-changing failures are not retried. Exposure after three partial attempts marks `PAPER_SHUTDOWN_OPEN_EXPOSURE`; an exhausted close error with exposure marks `PAPER_SHUTDOWN_CLOSE_FAILED` unless already halted. Both fail the session; fault persistence can fail. |

The runner reserves the following names in `--out-dir`. The default
`artifacts/live_latest` is ignored. Use a new directory for each session.

| File | What it records | When it may be missing |
| --- | --- | --- |
| `state.json`, `audit.jsonl` | Core state, audit head and serialized event chain | Startup or storage failure |
| `broker.json` | Simulated ledger, pending action, close producer and sequence, tick and funding cursor, audit head and checkpoint phase | Before initialization or in older runs |
| `ticks.jsonl` | Per-tick observations and decisions | Early startup failure |
| `execution.jsonl` | Attempted simulated fills and displayed levels, not exchange receipts | No attempt was recorded |
| `trades.jsonl` | Exported trade records at reporting time | Interrupted session or reporting failure |
| `live_run_summary.json` | Final metrics, errors and run information | Crash or startup/reporting failure |
| `run.log` | Reserved name, not automatic console capture | Redirect console output separately, e.g. to `console.log` |

`--clean` deletes reserved evidence rather than resuming a session.
It is not a directory backup or a secure erase. Preserve console output,
ownership files and recorded evidence before any investigation.

Summary statistics cover finite `S_price` (not reduce-only `Infinity`), `S_struct`, `sigma_eff`, spread, latency, context age/errors, broker/core gap, HTTP request/retry/reconnect counts, trades, depth, drawdown, forensics and a tamper-copy check. HTTP `failure_counts` classify status, invalid JSON, transport and oversized responses; `last_failure` records request type, attempt, start clock, status and exception type, not body/text. Ticks retain only the latest failure between ticks; successful latency includes prior failures and backoff. Crashes/startup failures can prevent summaries; network history is incomplete. Trades retain each exit's `decision_mid`, `fill_price`, `filled_qty`, `levels_consumed`; `exit_slippage_bps` is quantity-weighted, `exit_fill_count` counts all exits and `partial_exit_fill_count` nonfinal fills. Historical `partial_exit_fills` counted all fills.

Fill slippage in basis points is `10_000 * (fill_price / decision_mid - 1)` for a buy, negated for a sell; positive is adverse. Completed-trade exit slippage is quantity-weighted with denominator `max(total_exit_qty, 1e-12)`. A stale exit's `outage_gap_bps = 10_000 * (current_mid / original_decision_mid - 1)` is a signed price change, not side-adjusted slippage. Exit gross PnL is `qty * (exit_price - entry_price)` for a long, negated for a short; net subtracts entry/exit fees and adds funding. Completed return divides net by positive initial notional; price, notional and PnL retain computed floats. A nonzero cash change absorbed by broker or sleeve cash, an underflowed fee or exit PnL, or underflowed/nonfinite estimated funding faults before booking as `PAPER_CASHFLOW_UNREPRESENTABLE`. This does not eliminate ordinary float rounding or prove venue accounting.

Shutdown close and error ticks omit normal-book latency, skew, spread and context fields; related summary distributions exclude them. Funding at shutdown may lack enough tick data for independent reconstruction.

Funding context is an input to the stress estimate, not evidence of a
settled account payment. The paper checkpoint records the last funding
hour. It does not authorize a restart or resolve missing settlements.
An exposed hour crossing can halt the run; do not assume a zero payment.

Timestamp checks rely on an accurate local anchor and honest venue times, cannot detect stale prices with new timestamps and can reject a fast venue clock. Approval and execution share a book without added post-approval latency. Minimum-order and price rules are absent; size metadata can change between polls. Momentum retains its active window and preceding observation; ticks, trades and equity history use disk-backed storage, and exact summary quantiles use temporary disk-backed storage. Queue position, hidden liquidity, maker rebates, cross-margin, liquidation and real order management are unmodeled. Depth need not be executable; short sessions cannot validate edge. After accounting and shutdown, broker cash is compared to sleeve equity; after snapshots, unrealized and marked equity are also compared. Finite pairs may differ by at most `max(1e-8, 16 * ulp(max(1, abs(broker), abs(core))))`; larger gaps fail and attempt a sticky fault. Agreement proves neither venue truth nor crash-safe recovery.

### Operator stop

**Verified in code:** The CLI records the first SIGINT/SIGTERM before session end, stops between ticks, discards an unsubmitted entry and attempts a fresh-book close. If stopped after approval but before simulated entry fill, it cancels the reservation; cancellation failure fails the session. A current tick or started fill may finish. A summary records `run.stop_signal` (or `null`). A signal during initial status or candle requests aborts after return without a summary. Programmatic callers must pass and trigger a `StopRequest`.

To start a background session and retain its process ID in the same shell:

```bash
mkdir -p artifacts
run_dir=$(mktemp -d artifacts/paper_XXXXXXXX)
python3 -m inverse_fragility.hyperliquid_paper --coin BTC --duration 1800 --poll-sec 2 --out-dir "$run_dir" > "$run_dir/console.log" 2>&1 &
pid=$!
```

The CLI reserves `broker.json` and atomically checkpoints its simulated ledger
at initialization, each recorded tick and summary completion. After exit, run
`python3 -m inverse_fragility.recovery <out-dir>` for read-only reconciliation.
Missing or unfinished checkpoints, inconsistent state, pending actions, open
exposure or changed evidence require manual investigation. Preserve all files;
never use `--clean` for recovery. A flat result only describes this local
simulation. The hashes are not authenticated, there is no independent venue
query, and no outcome authorizes resuming the session.

After it has initialized, request stop and wait for its actual exit status; inspect the resulting artifacts without using `--clean`:

```bash
kill -TERM "$pid"
paper_status=0
wait "$pid" || paper_status=$?
printf 'Paper process exit: %s\n' "$paper_status"
python3 -m inverse_fragility.forensics "$run_dir/audit.jsonl"
python3 -m inverse_fragility.recovery "$run_dir"
```

**Modeling assumption:** The closing action is still a simulated displayed-book fill, not an exchange order.

**Out of scope / not guaranteed:** The handler cannot interrupt a blocked request, cannot protect against SIGKILL, crashes, storage failure or power loss, and does not guarantee a close or a summary. An earlier error can leave exposure open; a fault write can fail. The paper broker cannot be resumed after a crash. Preserve state, ticks, audit, console, and any summary for independent inspection.

---

## 7. Operational Runbook & Known Boundaries

### After a stop, crash or uncertain write

1. Stop submitting new risk. Confirm that the writer has exited before
   investigating its files. Do not remove lock files to force ownership.
2. Preserve the directory and command line, exit status, interpreter and
   source revision. Keep credentials out of reports. Diagnose a copy; do
   not overwrite or truncate an audit chain to make a check pass.
3. Run forensics and recovery separately. If your shell stops on nonzero
   exit, record the first failure before running the second command.
   A valid audit does not establish a flat broker, and a summary can exist
   even when the process failed.
4. Reconcile discrepancies before any independent new session. A paper run
   is never resumed. For an external adapter, obtain authoritative orders,
   fills, balances, open positions and funding history from its own system.
   Reject duplicate or ambiguous actions rather than submitting replacements.

| Observation | Interpretation and next action |
| --- | --- |
| Recovery reports `flat` and `resume_allowed: false` | Local finished checkpoint, evidence, audit/state binding, balances and close sequence passed checks. Archive the run. This is not an exchange acknowledgement. |
| Missing file, `running` checkpoint after exit, or a recorded error | Incomplete or failed session. Preserve it as such; do not construct a synthetic final checkpoint. |
| Pending action, position, reservation, halt or mismatch | Exposure is unresolved. Inspect the last consistent state and attempted fills. Never reset the core to clear a discrepancy. |
| Changed evidence, invalid audit, state mismatch or producer sequence mismatch | Quarantine the run. Compare independently retained copies or anchors and investigate before accepting any results. |

The final paper checkpoint hashes ticks, summary and any execution and
trade exports. It does not hash the console log. The audit separately binds
the core state. No single transaction covers those files, and their hashes
cannot establish the integrity of a compromised host.

### Choosing a research check

Use `python3 -m research.verify DIRECTORY` for a completed research
experiment, not paper recovery. For a running capture use the appropriate
`--status` command in the [research guide](../research/README.md).
Stop and preserve the original folder on verification failure. A dataset
verification, experiment integrity check and broker reconciliation answer
different questions.

### Integration constraints

- **Crash and reconciliation:** Reconcile balances, fills, funding and orders; never invent a capital flow to force a match. See the core and HTTP references for restart, fault, audit, lock and clock boundaries; the paper broker cannot resume.
- **Risk scope:** Linear exposures are modeled; non-linear options or LPs need external worst-case stress notional. Monitor exchange liquidation distance separately for cross-margin accounts.
- **Adapter:** `examples/adapter_example.py` is illustrative, not a drop-in CCXT integration. Position unrealized PnL must be finite. A complete response must match asset and side, have `status="filled"`, the submitted `filled_qty`, and finite `fill_price`, `realized_pnl`, and `raw_return`; integrators include fees in PnL. Invalid snapshots halt; transient fetch errors set reconciliation mismatch and propagate without marking corrupt state. Ambiguous, partial, or invalid order responses retain the reservation and halt. Raise `ExchangeOrderRejectedError` only for definitively unexecuted orders. Reduce-only execution requires a registered close producer and venue-execution-ID-to-sequence callback. The demo mapping is in-memory; production integrations must persist and reconcile it and implement venue-specific status/cancellation.
- **Paper and transport:** See the runner limitations above. Bind `sidecar.py` to `127.0.0.1` unless protected by authenticated TLS/mTLS.
