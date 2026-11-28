"""Strict JSON helpers shared by the CLI, sidecar, and paper runner."""

from __future__ import annotations

import math
from typing import Any


def json_safe(value: Any) -> Any:
    """Replace non-finite floats with explicit strings for strict JSON output."""
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return value
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    return value


def reject_nonfinite_constant(value: str) -> Any:
    """``json.loads`` hook: RFC 8259 has no NaN/Infinity literals."""
    raise ValueError(f"non-finite JSON constant is not allowed: {value}")
