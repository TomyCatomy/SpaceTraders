"""The fuel budget: money no funding request can draw from (no routes), filled before the trading budget: an amount for
every ship the agent owns, by what it is (a probe, a freighter as hauling knows one, any other ship). A ship ordered
and not yet owned holds nothing. Refuels and FUEL bought into the hold never ask the budget, so they are what may spend
it. HQ keeps the budget; the startup run keeps it up to date, after the gate the expand run."""
from dataclasses import dataclass

from scripts.common.api import HqClient, ShipInfo
from scripts.common.haul import HaulConfig, haulable

NAME = "fuel"
FUNDING = 10  # filled before the trading budget (funding 3)
PROBE_FRAME = "FRAME_PROBE"


@dataclass(frozen=True)
class FuelSettings:
    """A base of each script's config, so `--config` sets them; all 0: no fuel budget."""
    fuel_per_ship: int = 1_000  # a shuttle, and any ship that is neither of the two below
    fuel_per_probe: int = 100
    fuel_per_freighter: int = 20_000


def fuel_target(cfg: FuelSettings, ships: list[ShipInfo], owned: int, haul: HaulConfig) -> int:
    """`ships`: the last scan; `owned`: the agent's ship count (one not scanned yet counts `fuel_per_ship`)."""
    probes = sum(s.frame == PROBE_FRAME for s in ships)
    freighters = sum(haulable(s.symbol, s.role, s.cargo_capacity, haul) for s in ships)
    others = max(0, owned - probes - freighters)
    return probes * cfg.fuel_per_probe + freighters * cfg.fuel_per_freighter + others * cfg.fuel_per_ship


async def keep_fuel_budget(hq: HqClient, target: int) -> None:
    """Define the fuel budget at `target` credits (`fuel_target`), or remove it (0)."""
    if target > 0:
        await hq.set_budget(NAME, {"target": target, "funding": FUNDING})
    else:
        await hq.remove_budget(NAME)
