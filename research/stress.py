"""Exploratory one-step gap shocks, not a venue liquidation simulator."""

import argparse
from dataclasses import asdict, dataclass
from pathlib import Path

from research.archive import experiment, write


@dataclass(frozen=True)
class Shock:
    btc: float = 0
    eth: float = 0
    basis: float = 0
    funding: float = 0
    slippage: float = 0
    collateral_loss: float = 0
    venue_loss: float = 0


SCENARIOS = {
    "flat": Shock(),
    "joint_crash": Shock(-0.35, -0.50),
    "divergence": Shock(0.35, -0.35),
    "short_squeeze": Shock(0.35, 0.35),
    "basis": Shock(basis=0.15),
    "funding": Shock(funding=-0.02),
    "liquidity": Shock(slippage=0.08),
    "collateral": Shock(collateral_loss=0.25),
    "venue": Shock(venue_loss=1),
    "combined": Shock(0.25, -0.40, 0.10, -0.02, 0.08, 0.25, 0.5),
}


def settle(shock: Shock, scale: float) -> dict:
    if not 0 <= scale <= 1:
        raise ValueError("invalid portfolio scale")
    trend = 4000 * scale
    spot = 4000 * scale
    margin = 2000 * scale
    reserve = 10000 * (1 - scale)
    trend_mark = trend * (1 + shock.eth)
    spot_mark = spot * (1 + shock.btc)
    perp_mark = spot_mark * (1 + shock.basis)
    funding = perp_mark * shock.funding
    account = margin * (1 - shock.collateral_loss) + spot - perp_mark + funding
    forced = account <= 0.05 * perp_mark and spot > 0
    account -= perp_mark * (shock.slippage + (0.02 if forced else 0))
    venue_loss = max(account, 0) * shock.venue_loss
    wealth = reserve + (trend_mark + spot_mark) * (1 - shock.slippage) + account - venue_loss
    return {"scale": scale, "forced_exit": forced, "funding": funding,
            "margin_after_close": account, "venue_loss": venue_loss,
            "final_equity": wealth, "loss_fraction": 1 - wealth / 10000}


def run(directory: Path) -> None:
    spec = {"study": "joint_gap_v1", "scenarios": {name: asdict(shock) for name, shock in SCENARIOS.items()},
            "scales": [0, 0.25, 0.5, 1]}
    with experiment(directory, spec):
        write(directory / "outcomes.json", {
            name: [settle(shock, scale) for scale in spec["scales"]]
            for name, shock in SCENARIOS.items()
        })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path)
    run(parser.parse_args().out_dir)
