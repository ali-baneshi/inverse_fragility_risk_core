"""Independent Monte Carlo checks, conditional on the fitted return sample."""

import math
from dataclasses import asdict, dataclass
from typing import Sequence

from inverse_fragility.xray import XRayReport, _bootstrap_ruin_prob


@dataclass(frozen=True)
class Validation:
    exposure: float
    horizon: int
    threshold: float
    block: int
    seed: int
    simulations: int
    hits: int
    estimate: float
    standard_error: float
    lower_95: float
    upper_95: float
    status: str


def validate(returns: Sequence[float], report: XRayReport, *, seed: int,
             horizon: int = 252, threshold: float = 0.25, simulations: int = 2000,
             block: int | None = None, target: float = 0.05) -> Validation:
    """Wilson one-sided bounds for an independent batch, not distributional uncertainty."""
    length = report.bootstrap_block_length if block is None else block
    if (seed == 42 or len(returns) != report.n_trades or not 0 < threshold < 1
            or not 0 < target < 1 or not 1 <= length <= len(returns) or simulations < 1):
        raise ValueError("invalid validation parameters or calibration seed reused")
    fraction = report.safe_left_f
    estimate = _bootstrap_ruin_prob(returns, fraction, threshold, simulations, seed, length, horizon)
    critical = 1.6448536269514722
    variance = estimate * (1 - estimate) / simulations
    correction = critical ** 2 / simulations
    center = estimate + correction / 2
    width = critical * math.sqrt(variance + correction / (4 * simulations))
    low = max(0.0, (center - width) / (1 + correction))
    high = min(1.0, (center + width) / (1 + correction))
    status = ("NO_EXPOSURE" if fraction <= 0 else "QUALIFIED" if high <= target
              else "EXCEEDS_TARGET" if low > target else "INCONCLUSIVE")
    return Validation(fraction, horizon, threshold, length, seed, simulations,
                      round(estimate * simulations), estimate, math.sqrt(variance), low, high, status)


def sensitivity(returns: Sequence[float], report: XRayReport, seed: int) -> list[dict]:
    length = report.bootstrap_block_length
    return [asdict(validate(returns, report, seed=seed, block=block))
            for block in sorted({1, length, min(len(returns), 2 * length)})]
