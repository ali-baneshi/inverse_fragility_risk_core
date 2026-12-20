"""Single-slot timing instrumentation for the prospective matched V2 protocol."""

import http.client
import time
from typing import Any

from research.boundaries import now_ms
from research.fetch_public_data import _Client
from research.observe import collect

STAGES = ("spot", "perp", "context", "funding")
REQUEST_ERRORS = (OSError, http.client.HTTPException, RuntimeError, ValueError)


class _TimedClient(_Client):
    def __init__(self) -> None:
        super().__init__(retries=0)
        self.trace: list[dict] = []

    def post(self, payload: dict) -> Any:
        stage = STAGES[len(self.trace)]
        entry = {"stage": stage}
        start = time.monotonic_ns()
        try:
            return super().post(payload)
        except REQUEST_ERRORS as error:
            entry["error"] = type(error).__name__
            raise
        finally:
            self.trace.append({**entry, "elapsed_ns": time.monotonic_ns() - start})


def validate_trace(record: dict) -> None:
    trace, elapsed = record["trace"], record["elapsed_ns"]
    if record.get("error") == "missed_slot":
        if trace != [] or elapsed is not None or "sample" in record:
            raise ValueError("invalid missed slot trace")
        return
    failed = "error" in record
    if (not isinstance(trace, list) or not 1 <= len(trace) <= len(STAGES)
            or type(elapsed) is not int or elapsed < 0 or failed == ("sample" in record)
            or not failed and len(trace) != len(STAGES)):
        raise ValueError("invalid capture trace")
    total = 0
    for index, entry in enumerate(trace):
        duration = entry["elapsed_ns"]
        if entry["stage"] != STAGES[index] or type(duration) is not int or duration < 0:
            raise ValueError("invalid request timing")
        if failed and index == len(trace) - 1:
            if not isinstance(entry.get("error"), str) or not entry["error"] or entry["error"] != record["error"]:
                raise ValueError("inconsistent request error")
        elif "error" in entry:
            raise ValueError("unexpected request error")
        total += duration
    if total > elapsed:
        raise ValueError("request times exceed capture duration")


def capture_slot(target: int, symbol: str) -> dict:
    """Record one already-due target. Scheduling and persistence belong to the runner."""
    started = now_ms()
    if started < target:
        raise ValueError("slot is not due")
    if started - target > 5000:
        return {"started": started, "error": "missed_slot", "trace": [], "elapsed_ns": None}
    client = _TimedClient()
    record: dict = {"started": started, "trace": client.trace}
    start = time.monotonic_ns()
    try:
        record["sample"] = collect(client, symbol)
    except REQUEST_ERRORS as error:
        record["error"] = type(error).__name__
    finally:
        record["elapsed_ns"] = time.monotonic_ns() - start
        client._close()
    validate_trace(record)
    return record
