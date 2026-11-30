# 05 — API, CLI, Sidecar & Operations Reference

The Python modules use the Python 3.10+ standard library. State-file ownership uses POSIX `fcntl`; public HTTPS also requires working system CA trust and network access. Solidity tests require Foundry separately.

---

## 1. Repository Map

| File | Role | Layer |
| :--- | :--- | :--- |
| `xray.py` | Pre-Flight X-Ray analyzer (`run_xray`) | Pre-Flight |
| `risk_core.py` | Core Ex-Ante survival engine (`RiskCore`, `RiskConfig`, `TradeIntent`, `Position`, `Decision`) | In-Flight Core |
| `market_stress.py` | Optional Crypto Powder-Keg adapter (`CryptoMarketTelemetry` -> `market_stress_mult`) | In-Flight Optional |
| `sidecar.py` | Thread-safe HTTP Sidecar with atomic state persistence & SHA-256 hash-chained `audit.jsonl` | In-Flight Process Isolation |
| `adapter_example.py` | Example `GuardedExchange` wrapper for a CCXT-style adapter; it is not a production integration guarantee | Integration |
| `cli.py` | Language-agnostic CLI (`xray`, `init`, `eval`, `forensics`) | CLI |
| `forensics.py` | Post-Flight audit analyzer & SHA-256 tamper detector (`analyze_audit_log`) | Post-Flight |
| `ExAnteRiskGuard.sol` | Minimal Solidity reference blueprint for Off-Chain Alpha + On-Chain Survival Guard | On-Chain Blueprint |
| `foundry.toml`, `test/ExAnteRiskGuard.t.sol` | Foundry unit tests for the Solidity blueprint (`~/.foundry/bin/forge test`); build output is git-ignored | On-Chain Blueprint |
| `reference_bot.py` | Full 1-year Dual-Sleeve blueprint (Convex Trend + Concave Carry + Sidecar + Vault Sweep + Forensics) | End-to-End Example |
| `pipeline_demo.py` | Automated bridge (`derive_deployment_plan`: `X-Ray -> RiskConfig`) + OOS Monte Carlo replay | End-to-End Demo |
| `hyperliquid_paper.py` | Public-data paper runner: live Hyperliquid L2 book, candles, funding/OI stress, and paper fills through the real Sidecar loop | Integration Edge |
| `demo_scenarios.py` | 12 hardened production edge-case tests | Verification |
| `test_invariants.py` | 6,000-step adversarial property-based invariant fuzzer with populated long/short books, look-through roots, stress multipliers, capital flows, every timelock field, and clock attacks | Verification |
| `test_hardening.py` | Focused fail-closed, audit-chain, slippage, and paper-fill regressions | Verification |
| `test_fault_injection.py` | Deterministic offline drills for cap binding, reconciliation drift, Canary probation, stale actions, frozen books, and tamper detection | Verification |
| `test_hygiene.py` | Repo-bloat & partial doc-drift gate: no tracked file > 250 KiB, no raw logs, no absolute paths, tracked tree < 1,200,000 bytes, suite count matches docs | Verification |
| `research/` | Path A real-data research harness (`fetch_public_data.py`, `strategy_research.py`, `test_research.py`); raw data git-ignored | Research |
| `reports/` | Compact historical summaries, not automatically updated by new runs | Evidence |
| `run_all.py` | Single-command CI runner executing all 11 verification suites | Verification |
| `sample_trades.csv` | Sample 250-trade return dataset for instant CLI testing | Data |
| `MANIFESTO.md` | First-principles manifesto (Persian summary) | Documentation |
| `docs/01..06_*.md` | Full English documentation suite | Documentation |
| `docs/06_IMPLEMENTATION_LOG.md` | Index to archived historical implementation and audit chronology | Documentation |
| `LIVE_AUDIT_REPORT.md` | Dated audit, freeze, Path A, and live paper evidence report | Evidence |

---

## Current financial boundary changes

**Verified in code**

- When a sleeve holds multiple positions, closing fills require a `position_id` and a snapshot with IDs unique within that sleeve and finite per-position `unrealized_pnl` marks whose sum matches the sleeve mark within an absolute tolerance of `1e-8`. A partial close cannot release more than that leg's remaining mark; a completed close must release its full mark. A completed unidentified single-position close must also release the full sleeve mark. A partial close retains the recorded notional until a later snapshot replaces positions, conservatively retaining capacity usage. Invalid fills and snapshots fault-halt the core.
- Each recorded position must have finite, strictly positive notional; omit flat positions from snapshots. A sleeve with no recorded position cannot carry a nonzero unrealized mark. Version 5 and later checkpoints also reject these inconsistent states. A closing fill requires a recorded position, a snapshot accepted since startup, and no opening `order_id`. For a single recorded position, any supplied asset must match and any supplied execution side must oppose the position. A valid `reduce_only` intent bypasses ordinary core risk gates; the subsequent accounting fill can be rejected until reconciliation. A sidecar integrity halt blocks the evaluation route as well.
- Canary entries respect the price-survival capacity as well as the Canary exposure cap. Completed-trade returns at or below -100% are accepted; positive cumulative returns saturate at the largest finite float. Sleeve realized equity is signed, and negative marked sleeve equity causes a persistent halt. A normal acknowledgement cannot clear unresolved insolvency.
- Checkpoints use schema version 7 and include the last known positions, supplied IDs and marks, and latest sequenced cashflow and close per producer. Version 5 has positions but no cashflow identity history; version 4 has no saved position list. Versions 4–5 start with empty cashflow streams. Versions 1–6 with sleeves also require independently reconciled close history, a fresh non-mismatched snapshot and no in-flight orders before an operator confirms that history; fault acknowledgement remains separate. Loading always requires a fresh snapshot before new risk. A version 1–3 checkpoint with a positive sleeve may be read for inspection but is fault-halted as unverified because past clipped losses cannot be ruled out; the flag survives restart and cannot be acknowledged away. Legacy sleeves with zero equity or unresolved insolvency are rejected. Preserve such state and establish a new session from independently reconciled balances rather than treating it as verified continuity.
- Aggregated marked and capacity equity, capital-flow scaling, and subsequent cash/mark values must remain finite. `cumulative_realized_pnl` is a running sum of supplied cashflows and starts at zero where older state omitted it.

**Modeling assumption:** The adapter supplies truthful position identities, marks, completed-close status, cashflows, and stable producer sequences. The core checks internal consistency, not venue truth.

**Out of scope / not guaranteed:** A mark is not independently verified against an exchange; an identified close does not independently prove executed quantity. Checkpointed positions are the last supplied view, not proof of current venue positions. Opening fills and sequenced cashflows can still be recorded before a post-restart snapshot. Sequence reuse with a different producer identity can bypass deduplication, and pre-version-6 cashflows have no recorded identities. The current paper runner does not atomically persist its independent broker alongside the core and is not a crash-safe or realistic production simulator; see `docs/PRODUCTION_READINESS_PLAN.md`.

## 1b. Historical versions

`v0.2.4` and earlier release notes describe historical versions, not the current core. `docs/06_IMPLEMENTATION_LOG.md` points to their archived dated history; current behavior and limitations are documented here and in `docs/PRODUCTION_READINESS_PLAN.md`.

---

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

---

## 3. Python Core API (`risk_core.py`)

```python
from risk_core import Position, RiskConfig, RiskCore, TradeIntent

core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.04))
core.register_sleeve("trend_A", allocated_equity=10000.0)

# 1. Renew Dead-Man's Lease with confirmed live exchange state
core.on_snapshot(
    timestamp=1700000000.0,
    confirmed_total_equity=10000.0,
    positions=[],
    asset_daily_returns={"BTC": 0.04},
    sleeve_unrealized_pnl={"trend_A": 0.0},
    market_stress_mult=1.0,  # optional: output of market_stress.compute_crypto_stress_mult(...)
)

# 2. Gate a trade Ex-Ante (returns ALLOW | RESIZE | CANARY | REJECT)
decision = core.evaluate(
    TradeIntent(
        strategy_id="trend_A",
        asset="BTC",
        venue="binance",
        collateral="USDC",
        side="long",
        desired_notional=8000.0,
        horizon_days=3.0,
        reduce_only=False,
        risk_roots=("BTC",),
    ),
    now=1700000001.0,
)

# 3. Record a confirmed complete entry (cancel only when no order remains live).
assert decision.order_id is not None
filled_qty = decision.approved_notional / 95000.0
entry_price = 95050.0
core.on_fill(
    order_id=decision.order_id,
    strategy_id="trend_A",
    realized_pnl=0.0,
    raw_return=0.0,
    timestamp=1700000002.0,
    expected_price=95000.0,
    actual_price=entry_price,
    asset="BTC",
    side="long",
    is_close=False,
    counts_for_canary=False,
    filled_notional=filled_qty * entry_price,
)

# 4. Record the later confirmed complete close (zero fees only for this example).
core.register_close_producer("example", "example close stream")
exit_price = 100000.0
pnl = filled_qty * (exit_price - entry_price)
core.on_fill(
    order_id=None,
    strategy_id="trend_A",
    realized_pnl=pnl,
    raw_return=pnl / (filled_qty * entry_price),
    timestamp=1700086400.0,
    expected_price=exit_price,
    actual_price=exit_price,
    asset="BTC",
    side="short",
    is_close=True,
    counts_for_canary=True,
    released_unrealized_pnl=None,
    close_producer="example",
    close_sequence=1,
    execution_id="example-fill-1",
)

# 5. One-Way Cold Vault Sweep (withdraw profits without triggering false drawdown/Canary)
sweep = core.suggest_vault_sweep("trend_A", sweep_ratio=0.40, trigger_pct=0.10)
if sweep > 0:
    # Execute withdrawal externally to cold wallet, then record flow:
    core.record_capital_flow("trend_A", -sweep, is_vault_sweep=True)

# 6. Validate an intent at a boundary without evaluating it (public contract)
core.validate_intent(TradeIntent("trend_A", "BTC", "binance", "USDC", "long", 100.0))
```

Contract notes for the current core, including post-`v0.2.4` fixes:

- Volatility observations and lookups canonicalize asset names by stripping surrounding whitespace and uppercasing, including for intents, positions, and fill slippage. `get_vol_state(asset)` returns the corresponding `VolState` or `None`; `vols` uses canonical keys. A snapshot with multiple `asset_daily_returns` keys for the same canonical asset is rejected and fault-halted. When loading legacy state with duplicate aliases, each fast and slow component is merged using its maximum and saved under the canonical key on the next persistence.
- Reservation-backed opening fills require `filled_notional`, the actual executed quantity multiplied by its execution price. This is an interface change: omitted, non-finite, or non-positive values halt the core and leave the reservation unsettled. Supply it to `RiskCore.on_fill` or `/fill`; do not supply it for closes or reservation-free funding cashflows. Settle the reservation only when any unfilled remainder is no longer live. Until the next snapshot, the recorded position uses the greater of the reservation and the executed notional.
- Reservation-free non-close cashflows require `cashflow_producer` and `cashflow_sequence`, zero `raw_return`, and `counts_for_canary=False`; order, price, side, asset, and position fields are invalid. A producer is 1–128 ASCII letters, digits, `_`, `.`, `:`, or `-`; at most 128 producers are retained per core. Each producer starts at sequence 1 and increments contiguously through `2^63-1`. Retrying its latest identical `(strategy_id, realized_pnl, sequence)` returns `False` from `on_fill` or `{"ok": true, "duplicate": true}` from `/fill`, without changing equity. Conflicts, gaps, old sequences, invalid identities, or an exhausted producer limit fault-halt. A duplicate is audited as `fill_duplicate`, not counted as another realized fill. The adapter must durably coordinate its own producer identity, sequence, and external ledger; a fresh identity or a historical pre-version-6 event cannot be deduplicated against prior activity. Closing fills use the separate close-stream protocol below.
- Every close requires a registered `close_producer`, contiguous `close_sequence` starting at 1, and immutable `execution_id`. An identical latest retry returns `False` or `duplicate: true`; conflicts, gaps, and older sequences halt. The adapter must durably preserve the venue-event-to-identity mapping and independently reconcile; a new producer or reassigned sequence can evade this bounded deduplication.
- Execution notional records the opening fill, not subsequent market-price changes. Supply timely authoritative position snapshots to keep all exposure marks current. Slippage can cause an already executed fill to exceed a limit; the gate accounts for it when evaluating later orders, but cannot reverse the fill.
- Let `ledger = max(0, sum(equity + min(0, unrealized_pnl)))`. `total_equity` is `ledger` without confirmed equity, otherwise `max(0, min(confirmed_total_equity, ledger))`. Reconciliation inside `on_snapshot` compares the signed marked ledger against confirmed equity.
- Entering or restarting Canary uses `max(last_snapshot_ts, fill_timestamp)`, so an old heartbeat can never backdate `canary_entered_at` and collapse the wall-time unlock gate to seconds.
- Entry approvals round down to cents without exceeding the calculated capacity; sub-cent capacity is rejected. If cent scaling overflows or a downward value is not representable, the decision is `NOTIONAL_ROUNDING_OVERFLOW`. `reduce_only` exits preserve sub-cent dust (`0.001` stays `0.001`) and never round above the requested notional.
- New risk is rejected with `NON_FINITE_PRICE_RISK` if effective volatility, dollar-volatility contributions or buckets, price capacity, or the resulting survival distance overflow or underflow outside their valid positive finite domains. This is an arithmetic safety boundary, not proof that the supplied volatility or positions are accurate.
- After cent rounding, the core recomputes the floating-point survival distance before reserving; a value below `min_s_price` returns `PRICE_SURVIVAL_ROUNDING` rather than reporting the rounded display value as compliant. This comparison remains subject to floating-point precision.
- Before reserving, the core also checks the unrounded structural ratio over every post-decision fault domain. A ratio above `max_s_struct`, including an existing breach in an unrelated domain or a floating-point boundary breach, returns `STRUCTURAL_LIMIT_EXCEEDED`. This does not close existing positions or make the ratio a continuous invariant.
- Configuration loosenings reject an unrepresentable timelock deadline without applying the request. A representable deadline is rounded upward when needed so its floating-point interval is not shorter than the configured delay; the `TIMELOCKED_UNTIL_<ts>` status rounds the displayed timestamp up to a whole second. Activation still requires a qualifying snapshot.
- `suggest_vault_sweep` rejects non-finite values, `sweep_ratio` outside `(0, 1]`, and negative `trigger_pct`.
- `RiskCore.load_state` raises `ValueError` for any structural violation (non-object root, non-dict `cfg`/`sleeves`/`vols`, non-dict entries, malformed or unactivated `pending_cfg`).
- Canary unlock sets the survival floor to `max(canary_floor_ratio, initial_floor_ratio) * equity` and resets the EMA to current positive realized equity.

---

## 4. HTTP Sidecar Reference (`sidecar.py`)

Start the isolated process in the background, retaining its PID in the same shell:
```bash
export RISK_OPERATOR_TOKEN="$(openssl rand -hex 32)"
export RISK_TRADER_TOKEN="$(openssl rand -hex 32)"
python3 sidecar.py --host 127.0.0.1 --port 8765 --state state.json --audit audit.jsonl &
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
| `GET /health` | — | Process liveness and global gate state: `status`, `risk_gate_ready`, `readiness_reasons`, `snapshot_age_sec`, equity, sleeves, reservations, reconciliation, faults, and active `cfg`. |
| `POST /acknowledge_fault` | `{"reason": "operator reconciled order X"}` | Clears an ordinary sticky fault after an audited acknowledgement; unresolved insolvency, unverified legacy equity, and unconfirmed legacy close history cannot be cleared. |
| `POST /register_sleeve` | `{"strategy_id": "A", "equity": 5000}` | Registered `SleeveState`. |
| `POST /register_close_producer` | `{"producer": "venue-feed", "reason": "operator established identity"}` | Registers a close stream at sequence zero; at most 128 producers. |
| `POST /confirm_close_history` | `{"reason": "independently reconciled legacy close history"}` | Confirms pre-v7 close history only with a fresh non-mismatched snapshot and no in-flight orders; fault acknowledgement is separate. |
| `POST /start_canary` | `{"strategy_id": "A"}` | `{"ok": true, "sleeve": ...}`; restarts that sleeve's Canary probation using the server clock without renewing the snapshot lease. |
| `POST /snapshot` | `{"total_equity": 10000, "positions": [...], "asset_daily_returns": {...}, "sleeve_unrealized_pnl": {...}, "market_stress_mult": 1.0}` | `{"ok": true, "recon_mismatch": false}`. The server clock is the lease timestamp. |
| `POST /evaluate` | `{"intent": {"strategy_id": ..., "asset": ..., "venue": ..., "collateral": ..., "side": ..., "desired_notional": ...}}` | `Decision` JSON (`action`, `approved_notional`, `s_price`, `s_struct`, `reason`, `order_id`). |
| `POST /fill` | `{"order_id": null, "strategy_id": "A", "position_id": "...", "realized_pnl": 120.0, "raw_return": 0.04, "trade_realized_pnl": 120.0, "expected_price": ..., "actual_price": ..., "asset": ..., "side": "short", "is_close": true, "counts_for_canary": true, "released_unrealized_pnl": null, "close_producer": "venue-feed", "close_sequence": 1, "execution_id": "venue-fill-1"}` | `{"ok": true}` for a valid close; `position_id` and mark release are required where applicable. |
| `POST /fill` cashflow | `{"strategy_id": "A", "realized_pnl": -1.0, "raw_return": 0.0, "is_close": false, "counts_for_canary": false, "cashflow_producer": "funding-A", "cashflow_sequence": 1}` | `{"ok": true}` when applied; `{"ok": true, "duplicate": true}` for an identical retry of the latest event. |
| `POST /cancel` | `{"order_id": "..."}` | Releases `In-Flight` reservation. |
| `POST /capital_flow` | `{"strategy_id": "A", "delta_amount": -600.0, "is_vault_sweep": true}` | Updates sleeve equity/floor/vault HWM cleanly. Unknown sleeves, non-finite amounts, non-boolean sweep flags, and overdraft withdrawals return HTTP `400` and write `capital_flow_rejected`. |
| `POST /config` | `{"updates": {"min_s_price": 12.0}}` | `APPLIED_IMMEDIATELY` (tighten) or `TIMELOCKED_UNTIL_<ts>` (loosen). |
| `POST /seed_returns` | `{"asset": "BTC", "returns": [0.01, -0.02, ...]}` | Seeds volatility without renewing the Dead-Man's Lease. |

The HTTP handler calls `SidecarEngine.handle` without an explicit time; the engine reads a shared `LocalMonotonicClock` (wall-anchored at startup plus `time.monotonic()`) inside its lock. This avoids following subsequent wall-clock step-backs during that process, not an incorrect initial clock anchor or restart step-back. A `now` or `timestamp` field in the request body is ignored for clock purposes, so a remote caller cannot backdate the Ulysses Timelock or fast-forward the Canary time gate. Deterministic offline callers may pass an explicit `now=` argument. Sidecar routes parse and validate their supported fields and restore a captured pre-mutation state on rejected transitions where available. A malformed `/snapshot` or `/fill` attempts a fail-closed fault and `*_rejected` audit record; when those writes succeed the response is HTTP `400` or, for an oversized body, `413`; an audit or checkpoint failure returns `500`. `/register_sleeve`, `/register_close_producer`, `/confirm_close_history`, `/start_canary`, `/acknowledge_fault`, `/capital_flow`, `/config`, `/evaluate`, `/cancel`, and `/seed_returns` rejections are audited under their own `*_rejected` events when auditing succeeds. `GET` is accepted only on `/health`; POST-only routes return `405`, unknown paths return `404`, and `POST /health` returns `405`. Missing, negative, or non-integer `Content-Length` returns `400`; bodies above 1 MiB return `413`. `forensics.py` reports the count of `*_rejected` events in `rejected_events`.

**Verified in code:** `/health` returns HTTP `200` while the process can answer, even if the gate is halted. Its `status` is `halted` for a sticky or integrity halt, `degraded` for other global readiness failures, and `ok` otherwise. `risk_gate_ready` is false when there is an integrity or core fault, reconciliation mismatch, missing or expired local snapshot, unrepresentable snapshot age, clock stepback, no registered sleeve, or nonpositive risk capital. `snapshot_age_sec` is measured from the local snapshot timestamp. A newly entered fault caused by a committed mutation or rejected request is recorded on that same audit event as `fault_entered` and `fault_reason`; forensics counts those transitions and explicit `fault_marked` events without double-counting one record.

**Modeling assumption:** A fresh local snapshot is treated as evidence of a fresh adapter submission, not proof of a fresh exchange book.

**Out of scope / not guaranteed:** `risk_gate_ready` does not promise that any particular intent will pass its sleeve or exposure constraints. Existing audit records cannot retroactively establish unrecorded fault transitions; an audit or persistence failure can prevent an event from being durably recorded. Health does not verify the public feed, paper-broker state, or live order status.

For a completed Canary-counting close, an adapter may supply `trade_realized_pnl` as the full net PnL corresponding to `raw_return`, including all earlier fills, fees, and funding. The core checks their signs against each other; only the current fill's `realized_pnl` changes sleeve equity. The amount is adapter-supplied, not independently reconstructed by the core. If omitted, the existing sign check compares `raw_return` to the current fill's PnL. The optional field is invalid on opening or non-Canary fills.

An audit append creates the parent directory if needed, then flushes and `fsync`s the audit file and its containing directory. Checkpoint replacement also syncs the temporary file and containing directory; neither procedure establishes full-filesystem or newly created ancestor-directory durability on every storage system.

**Verified in code:** Each new audit event includes `state_hash`, the SHA-256 of the sorted, strict JSON core checkpoint excluding `_sidecar`; the event hash commits to it. Startup with a nonempty audit compares its final event digest and audit head against the checkpoint. A missing digest causes `AUDIT_STATE_CONTENT_UNBOUND`; a differing digest causes `AUDIT_STATE_CONTENT_MISMATCH`. Both halt mutations, including acknowledgement. `forensics.py` exposes the final event's digest as `head_state_hash` but does not by itself compare it to a checkpoint. Duplicate object keys in HTTP requests, CLI JSON, loaded core state, public market responses, and audit records are rejected.

**Out of scope / not guaranteed:** The unkeyed state and audit hashes detect an independently changed checkpoint but do not authenticate it, prevent a coordinated rewrite, or detect rollback to an earlier matching audit/state pair. An engine without an audit file has no audit-to-state binding. Paper-broker state remains outside this checkpoint.

**Upgrade boundary:** Older nonempty audit histories lack `state_hash` and now halt as unbound even when their historical chain verifies. Preserve both files, independently reconcile outstanding orders and balances, and establish a new audited state; there is no automatic migration or acknowledgement that establishes the missing history.

If audit append or checkpoint publication raises, the process latches `startup_integrity_halt: "RUNTIME_IO_FAILURE"` and `RUNTIME_INTEGRITY_HALT` in `/health`; only health remains available and further mutations, including acknowledgement, return `503`. The field retains its historical name even for this runtime condition. Preserve the audit, checkpoint, and caller-side transaction records and reconcile before taking action. Restart checks for an audit/checkpoint head mismatch, but this is **not** a durable write-ahead failure marker: if the failed write left no detectable difference, restart may appear healthy. An error after checkpoint publication is also ambiguous: the change may be on disk despite a `500` response. Only an identical latest close under the same durable producer, sequence and execution ID is deduplicated; reconcile ambiguous outcomes before retrying.

Each `SidecarEngine` exclusively owns its canonical state and audit paths until `close()`; use it as a context manager or close it explicitly before restarting another engine. Competing sidecars, CLI state operations, and cooperating paper/research cleanup fail immediately while either path is owned. The engine creates persistent sibling `.lock` files and uses advisory `flock` locks; do not delete or replace those lock files while processes may be running. State and audit paths must be distinct and must not end in `.lock`. Symbolic aliases resolve to their targets; do not use hard-link aliases. This protects cooperating processes only on filesystems that provide reliable shared `flock` semantics, not independent copies or uncooperative writers.

---

## 5. CLI Reference (`cli.py`)

```bash
# Pre-Flight X-Ray on any CSV (decimal returns column)
python3 cli.py xray sample_trades.csv --column return --ruin-dd 0.25 --trials 5 --out plan.json

# Initialize persistent RiskCore state directly from an X-Ray plan
python3 cli.py init --state state.json --plan plan.json --sleeve trend_A:10000

# Gate a trade intent from any shell/bot
python3 cli.py eval --state state.json \
  --snapshot '{"total_equity": 10000, "positions": [], "asset_daily_returns": {"BTC": 0.04}}' \
  --intent '{"strategy_id": "trend_A", "asset": "BTC", "venue": "binance", "collateral": "USDC", "side": "long", "desired_notional": 8000}'

# Post-Flight Forensics + SHA-256 Tamper Verification
python3 cli.py forensics audit.jsonl
```

`cli.py init` creates a new state file and refuses to replace any existing path. Choose a new path rather than initializing over existing risk state. Initialization and sidecar startup contend for the same state lock. Initialization requires a filesystem that supports same-directory hard links. A persistence error reported after publication can leave the new state file present; inspect it before retrying.

`cli.py eval` is a one-shot state transition: it writes the updated state JSON atomically but does not create an `audit.jsonl`. Approved entry reservations remain in the state file across invocations and reduce later capacity, but this CLI provides no fill or cancellation command to settle them. Treat this command as a diagnostic, not a complete execution integration; use a fresh disposable state for experiments and the audited sidecar for an actual order lifecycle. Do not delete or reset a reservation if a corresponding order might still execute. The `forensics` command analyzes a log produced by the sidecar or another writer that follows the same hash-chain format.

**Verified in code:** For a deployable X-Ray report, the exploratory bridge sets `vol_floor = max(report.std_ret, 0.03)`, `min_s_price = max(6.0, ruin_dd / (report.safe_left_f * vol_floor))`, and `initial_floor_ratio = 1 - ruin_dd`, retaining the computed floating-point values. Other caps and Canary can reduce sizing.

**Modeling assumption:** This illustrative calibration treats the standard deviation of supplied per-trade returns as a daily asset-volatility proxy and maps `safe_left_f` to a neutral-stress, one-day, single-position starting notional fraction. That dimensional equivalence is not established by the data.

**Out of scope / not guaranteed:** `safe_left_f` is not enforced as an independent position cap. Different horizons, hedge credit, equity, prices, fees, and rounding can change actual sizing; historical bootstrap outcomes do not establish future risk, executable liquidity, or profitability.

---

## 6. Live Public-Data Paper Runner (`hyperliquid_paper.py`)

```bash
python3 hyperliquid_paper.py --coin BTC --duration 900 --poll-sec 2 --out-dir artifacts/paper_001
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

The CLI parses `--seed-days` and `--max-retries` as integers and numeric durations, rates, equity and horizon as floats. Coin and strategy ID must be nonblank; seed days must be at least 30; retries must be nonnegative; fee must be finite and nonnegative. All remaining numeric values must be positive and finite. `--duration` starts after initialization; blocking calls, closing attempts, and report generation can extend wall-clock runtime. The hold limit schedules an exit rather than guaranteeing its execution by that time. `--timeout-sec` is not a total retry deadline. `--clean` is an explicit flag, not a resume operation. The paper broker holds at most one position; no global runtime-duration, output-size or memory bound is enforced.

Programmatic `PaperSession` requires a dedicated, fresh-looking core: it rejects an integrity halt, fault, reconciliation mismatch, position, reservation, prior cashflow or close stream, a pending configuration update, a confirmed equity different from starting equity, or sleeve/equity state unequal to a newly registered matching sleeve. It rejects an existing ticks path before registering its close producer; `run()` exclusively creates the ticks file, so a race-created file or second run fails without truncation. A race after construction can nevertheless leave the registered producer behind. Concurrent constructors are serialized; unrelated concurrent mutations of the shared engine are unsupported. These checks neither prove complete history nor recover the paper broker.

### Session model

| Stage | Behavior |
| :--- | :--- |
| Volatility seed | Requests 130 days by default, requires at least 30 consecutive closed UTC daily candles through the most recently completed day, and validates coin, interval, timestamps, and positive finite closes. The current day is excluded. Close-to-close returns go through the audited `/seed_returns` route without renewing the Dead-Man's Lease. These checks assume the venue's timestamp convention and cannot establish price truth. |
| Feed structure | JSON objects with duplicate keys are rejected. Each book side must be strictly ordered by price, with positive finite prices, sizes, and representable positive level notionals; booleans are not accepted as prices or sizes. The selected context must have a unique instrument name and non-boolean market values. Rejected books cannot create fills or refresh the lease. |
| Live snapshot | On an accepted book, a `Position` is built from the independent paper broker and marked at mid. The local receive time renews the core lease; confirmed equity is `broker_cash + unrealized`. After an executed fill the runner refreshes the snapshot before recording the tick. `asset_daily_returns` is sent only when a *new* observation exists: a UTC-day rollover return, or an hourly-rate-limited symmetric peak-or-trough intraday shock that must exceed the un-stressed daily volatility. |
| Funding | At a UTC-hour crossing determined by local book-receipt time, open exposure triggers `FUNDING_SETTLEMENT_UNRESOLVED`: the session faults without booking funding or advancing its cursor. If flat, the cursor advances. The runner does not fetch historical funding rates or settlement oracle prices; this is a runner limitation, not a claim that venue data are unavailable. The CLI cannot enable estimates. Programmatic callers may explicitly set `PaperConfig.allow_estimated_funding=True` for the non-strict model: for one crossed hour only, `-signed_notional * funding_hourly` uses book mid and a polled rate, which can predate the boundary. Missing, stale, invalid or future context, multi-hour exposure gaps, and unexpected duplicate cashflows halt without booking. An ambiguous estimated-funding response or broker update attempts a sticky `PAPER_FUNDING_FILL_AMBIGUOUS` fault; the fault write can itself fail. |
| Stress multiplier | `compute_crypto_stress_mult` with `oi_to_spot_ratio = openInterest * markPx / dayNtlVlm`, `abs_funding_annual = abs(funding_hourly * 24 * 365)`, and `liq_wall_dist_pct = 0.15`. For `spread_vs_normal`, use `max(1e-9, latest / median)` over up to 60 session-accepted spreads when the median is positive, otherwise `1.0`. Context is fetched before the current book, so it uses prior accepted spreads. |
| Decision | The default 5-minute momentum probe schedules an entry when the absolute move is at least round-trip friction (`2 * fee_bps + spread_bps`); an opposite-sign momentum move can schedule an exit without meeting that threshold. On a later accepted book, the runner evaluates the decision and attempts a fill subject to the modeled depth and size precision. Stale or stopped entries can be discarded; exits can remain partial. The probe is a plumbing exercise, not a strategy claim. `--horizon-days` defaults to `1.0` as a modeling choice, not an enforced minimum; it is passed explicitly to the core and telemetry. |
| Paper fill | Walk displayed L2 levels for a VWAP; entries are sized by approved notional, exits by target quantity. The walk uses decimal arithmetic on string representations of the parsed floats and preserves its decimal quantity through lot flooring; it does not recover precision lost when parsing. Any positive unfilled remainder is partial. Round the simulated quantity down using polled `szDecimals`, then re-walk depth for that quantity; metadata must specify an integer from 0 to 8. A lot-aligned quantity that cannot round-trip through a finite float is rejected. If a partial exit's exact remaining position cannot round-trip through float, the runner faults `PAPER_EXIT_REMAINDER_UNREPRESENTABLE` before close accounting. A sub-lot entry is unfilled and its reservation is cancelled. Partial exits keep a pending exit active and retry on subsequent ticks; a precision change while exposed marks a fault and stops. Long entry and short exit pay asks, short entry and long exit receive bids. Each simulated fill fee is `fill_notional * fee_bps / 10_000` (default 5 bps per side). Before an eligible execution attempt, `execution.jsonl` records the decision, target, precision, relevant displayed price/quantity levels, and book timing; the file and directory are synced before filling. More than 100 relevant levels or an evidence write failure fails closed; an entry cancellation is attempted. Actual filled quantity and levels consumed are recorded on tick actions. Failure before evidence recording can leave no evidence record. |
| Clock handling | Local receive time comes from `LocalMonotonicClock` (wall anchor + `time.monotonic`). The runner rejects a backward timestamp, a timestamp that remains frozen longer than `--book-freshness-sec`, an exchange timestamp more than `--book-freshness-sec` behind receive time, or any exchange timestamp in the future. An age equal to the configured threshold is accepted. Rejected books cannot renew the lease or execute a simulated fill. Immediately before booking a fill, the runner rechecks book age and funding-hour crossing; normal fills also recheck the accepted-feed gap, and entries recheck context and signal age. A failure cancels an entry reservation and faults the session; shutdown closes may retry with a fresh book. Cancellation or fault persistence can itself fail. A stale exit decision retains its original decision-mid reference. |
| Feed health | Failed book fetches and rejected books degrade the session until a valid book arrives. A context fetch failure after an earlier success instead retains the previous context and is recorded separately; stale context blocks entries, while exits can continue. Normal rejection ticks retain concurrent context errors and available request latencies; these contribute to summary statistics. Forensics `stale_rejects` counts expired-lease evaluations, not rejected books. At `--max-feed-gap-sec` without an accepted book, the session attempts to persist `PAPER_FEED_GAP_EXCEEDED` and fails, even when flat. A session degraded at its deadline attempts to persist `PAPER_FEED_DEGRADED_AT_SHUTDOWN`, tries a fresh-book reduce-only close if exposed, and fails even if that close succeeds. The check runs between and after blocking requests; it is not an independent watchdog or hard real-time deadline. An earlier runtime failure can leave an open paper position. |
| HTTP | `http.client` reuses TLS connections and the runner closes its client on success or failure. HTTP 429 and 5xx responses use exponential backoff and honor a numeric or HTTP-date `Retry-After` across subsequent polls. A requested delay longer than `--backoff-max-sec` does not block the call: requests fail locally until the deadline. Invalid `Retry-After` blocks this client instance until restart. Malformed JSON and transient transport failures retry up to `--max-retries`. The counter `requests` records attempts, `successful_responses` records valid JSON HTTP 200 responses, and `retries` counts retries scheduled within a call. Cooldowns are in memory and do not coordinate separate processes. |
| Exit | Momentum flip, `--max-hold-sec` maximum hold, or end of run; exits are `reduce_only`. The end-of-run close retries eligible pre-fill failures across three attempts, checks funding before a closing snapshot, and preserves the original exit decision reference across partial fills. Ambiguous state-changing failures are not retried. Remaining exposure after three partial attempts marks `PAPER_SHUTDOWN_OPEN_EXPOSURE`; an exhausted close error with exposure marks `PAPER_SHUTDOWN_CLOSE_FAILED` unless already halted. Both cause the session to fail. Fault persistence itself may fail. |

Artifacts written to `--out-dir`: `state.json`, `audit.jsonl`, `ticks.jsonl`, `execution.jsonl` when execution evidence is successfully recorded, a console log only if redirected by the caller, and `live_run_summary.json`. The summary includes entry and exit `S_price` statistics (reduce-only exits report `Infinity` and are filtered from the finite stats), `S_struct`, `sigma_eff`, spread and latency distributions, context age and errors, the independent broker ledger and its gap to the core sleeve, HTTP request/retry/reconnect counts, trades with levels consumed, drawdown, the forensics report, and a tamper-copy check. HTTP `failure_counts` classify status, invalid JSON, transport, and oversized-response failures; `last_failure` records the request type, attempt, attempt-start clock, status, and exception type without response bodies or exception text. Ticks record these fields when the failure count changes. Successful request latency includes prior failed attempts and retry backoff; the socket timeout is not a total request deadline. Only the latest failure between ticks is retained, and a crash or initialization failure can prevent a summary; this is not a complete network event history. `exit_slippage_bps` is quantity-weighted across exit fills, and each completed trade keeps per-fill `decision_mid`, `fill_price`, `filled_qty`, and `levels_consumed` records. `exit_fill_count` counts all exit fills; `partial_exit_fill_count` counts the nonfinal fills. Historical summaries instead used the misleading key `partial_exit_fills` for the total count and have not been rewritten. The default `--out-dir` is `artifacts/live_latest` (git-ignored). Artifacts are retained, not automatically purged or copied into `reports/`. The runner's reserved artifact names must not already exist unless `--clean` is used; `--clean` deletes the runner's existing raw artifacts in that directory before starting and does not resume them.

For each fill, slippage in basis points is `10_000 * (fill_price / decision_mid - 1)` for a buy and its negation for a sell; positive values are adverse. Completed-trade exit slippage is quantity-weighted, with denominator `max(total_exit_qty, 1e-12)`. A stale exit's `outage_gap_bps = 10_000 * (current_mid / original_decision_mid - 1)` is a signed price change, not side-adjusted slippage. For each exit, gross PnL is `qty * (exit_price - entry_price)` for a long and its negation for a short; net trade PnL subtracts all entry/exit fees and adds funding cashflows. Completed-trade return divides that net by the positive initial notional; price, notional and PnL fields retain their computed float values. A nonzero cash change that leaves either broker or sleeve cash unchanged, or an underflowed fee, exit PnL or estimated funding amount, faults before booking as `PAPER_CASHFLOW_UNREPRESENTABLE`. This check does not eliminate ordinary floating-point rounding or prove venue accounting.

Shutdown close and error ticks omit normal-book latency, skew, spread and context fields; related summary distributions exclude them. Funding at shutdown may lack enough tick data for independent reconstruction.

Limitations of this runner: strict mode cannot settle funding and stops at an exposed hour boundary; estimated programmatic funding is not verified finalized settlement. The funding cursor is not durable across paper-runner restart. The timestamp checks require a correctly synchronized local wall-clock anchor and honest venue timestamps; they cannot detect stale prices attached to a new timestamp, and a fast venue clock can reject otherwise usable books. A decision is generated on an earlier tick, but risk approval and simulated execution use the same later book, with no additional post-approval latency; minimum order and price constraints are not enforced, and polled size metadata may change between refreshes. Momentum history retains its active time window and latest preceding observation, while the tamper check streams a temporary copy of the audit file. Tick, trade, equity and audit retention remains unbounded, and the tamper copy consumes additional disk. It does not simulate queue position, hidden liquidity, maker rebates, exchange cross-margin, liquidation, or real order management. Displayed depth is not guaranteed executable depth. A short session cannot validate an edge. After completed accounting transitions and at shutdown, the runner checks broker cash against core sleeve equity; after snapshots it also checks unrealized and marked equity. Each finite pair must differ by at most `max(1e-8, 16 * ulp(max(1, abs(broker), abs(core))))`; a larger gap fails the session and attempts a sticky fault. Agreement does not prove exchange truth or crash-safe recovery.

### Operator stop

**Verified in code:** The CLI records the first SIGINT or SIGTERM received before the session ends, stops between ticks, discards an unsubmitted pending entry, and attempts the normal fresh-book closing procedure for exposure. If a stop is noticed after entry approval but before its simulated fill, the runner cancels the reservation; a failed cancellation fails the session. The current tick or an already-started fill may finish before the stop is observed. A completed summary records the signal number in `run.stop_signal` (or `null`). A signal during the initial status or candle request aborts startup after the request returns and does not produce a session summary. Programmatic callers receive this behavior only if they pass and trigger a `StopRequest`.

To start a background session and retain its process ID in the same shell:

```bash
mkdir -p artifacts
run_dir=$(mktemp -d artifacts/paper_XXXXXXXX)
python3 hyperliquid_paper.py --coin BTC --duration 1800 --poll-sec 2 --out-dir "$run_dir" > "$run_dir/console.log" 2>&1 &
pid=$!
```

After it has initialized, request stop and wait for its actual exit status; inspect the resulting artifacts without using `--clean`:

```bash
kill -TERM "$pid"
wait "$pid"
python3 forensics.py "$run_dir/audit.jsonl"
```

**Modeling assumption:** The closing action is still a simulated displayed-book fill, not an exchange order.

**Out of scope / not guaranteed:** The handler cannot interrupt a blocked request, cannot protect against SIGKILL, crashes, storage failure or power loss, and does not guarantee a close or a summary. An earlier error can leave exposure open; a fault write can fail. The paper broker cannot be resumed after a crash. Preserve state, ticks, audit, console, and any summary for independent inspection.

---

## 7. Operational Runbook & Known Boundaries

- **Crash Recovery:** On restart, `SidecarEngine` loads `state.json` with `last_snapshot_ts = None`. New entries and closing fill accounting require a fresh `/snapshot`; validated `reduce_only` intents bypass ordinary core risk gates. A persisted ordinary fault requires an audited acknowledgement; unresolved insolvency, unverified legacy equity and unconfirmed legacy close history cannot be acknowledged away. Startup and runtime integrity halts block all mutations. The paper runner has no durable broker resume.
- **Reconciliation Halt Recovery:** If `/health` reports `recon_mismatch: true`, preserve state and logs and independently inspect the source account for missed fills, funding, and capital movements. Record `/capital_flow` only for a genuine external deposit or withdrawal; do not invent a cashflow to force the ledgers to match. There is no automatic exchange-history reconciliation.
- **Audit Integrity:** `SidecarEngine` verifies the existing `audit.jsonl` chain and, for nonempty logs, binds its last event to the checkpoint before appending. An invalid chain fails startup; a missing or mismatched state digest creates a non-acknowledgeable integrity halt. `forensics.py` requires `hash` and `prev_hash` on every non-empty record and reports missing hashes or malformed JSON as tampering; an empty chain verifies vacuously and is not evidence of recorded events.
- **Invalid Inputs:** After authentication and scope checks, invalid snapshot or fill content, framing, or oversized bodies attempt a sticky accounting fault and rejection audit; audit or checkpoint failure can instead return `500`. Invalid framing returns `400` and oversized bodies `413` when the rejection succeeds. Authentication and oversized-header rejection occur before accounting. Duplicate or already-settled opening order IDs are rejected; reconcile ambiguous outcomes independently.
- **State Loading:** `RiskCore.load_state` validates the JSON shape before restoring anything and raises `ValueError` on a non-object root, missing or non-dict `cfg`/`sleeves`/`vols`, non-dict entries, or a `pending_cfg` without a finite activation time.
- **Sleeve Registration:** `register_sleeve` rejects an existing strategy ID. It never resets an existing floor, Canary state, or vault high-water mark.
- **Clock Discipline:** New risk is rejected if the evaluation clock is earlier than the core's monotonic high-water mark. The sidecar reads its `LocalMonotonicClock` inside the engine lock, so concurrent HTTP requests are timestamped in lock order; in-process adapters should pass monotonic local receive time and record exchange timestamps separately. Canary elapsed time and pending-config activation advance only with confirmed snapshots.
- **CLI Audit Boundary:** `cli.py eval` is intentionally non-audited. It is useful for deterministic checks and state transitions, but it is not a substitute for the sidecar's append-only audit trail.
- **Verification Scope:** `test_invariants.py` fails the run if any required path is never exercised, including price-cap and structural-cap binding, Canary probation, reconciliation halts, lease rejects, partial exits, and every config field in both directions. `test_fault_injection.py` drives the sidecar and paper broker through failures a calm live session rarely hits. These are deterministic drills, not Monte Carlo proof of tail behavior.
- **Known Boundaries:**
  - `RiskCore` natively models linear (`Delta-1`) exposures (spot, linear perps, futures, equities, FX). For non-linear options or concentrated LP positions, pass worst-case stress notional from an external adapter.
  - Under `Cross-Margin` accounts hosting multiple virtual sleeves, monitor exchange-level liquidation distance in addition to per-sleeve `S_price`.
  - `adapter_example.py` is an illustrative normalized interface, not a drop-in CCXT integration. Every position needs a finite numeric `unrealized_pnl`. A complete response needs matching `asset` and `side`, `status="filled"`, `filled_qty` equal to the submitted quantity, and finite numeric `fill_price`, `realized_pnl`, and `raw_return`; the integrator must include fees in realized PnL. Missing or inconsistent snapshot data halts the core; ambiguous, partial, or invalid order responses retain the reservation and halt for reconciliation. Integrations may raise `ExchangeOrderRejectedError` only when the order is definitively known not to have executed. Before dispatching a reduce-only order, the adapter requires a registered close producer and a venue-execution-ID-to-sequence callback; its demo mapping is in-memory only. Production adapters must persist and reconcile that mapping and implement venue-specific order status and cancellation.
  - `hyperliquid_paper.py` is a read-only paper adapter. It models displayed-book VWAP, partial fills, taker fees, and next-tick execution; strict mode halts on an exposed funding boundary. It omits queue position, hidden liquidity, cross-margin, and liquidation. Its momentum probe is not a profitability claim.
  - In `sidecar.py`, bind strictly to `127.0.0.1` (localhost) unless placed behind authenticated TLS/mTLS.
