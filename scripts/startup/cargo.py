"""Which cargo ship type to buy for trading: credits per hour per credit of price, from the prices, specs and trade
rates HQ knows."""
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from scripts.startup.api import HqClient
from scripts.startup.config import SHUTTLE, StartupConfig

PRICE_AGE = timedelta(hours=1)  # the route prices a quote rests on must be this fresh
EXTRACTOR_MOUNTS = ("MOUNT_MINING_LASER", "MOUNT_GAS_SIPHON", "MOUNT_SURVEYOR")


@dataclass(frozen=True)
class CargoOption:
    """A ship type sold somewhere that could trade: its cheapest known price, hold, speed, tank, and the best
    cached route's credits per hour for a ship like it (0: no route pays now)."""
    ship_type: str
    price: int
    cargo: int
    speed: int
    fuel: int
    per_hour: float

    @property
    def score(self) -> float:
        """Credits per hour per credit spent: what ranks the types."""
        return self.per_hour / max(1, self.price)

    @property
    def credits_per_cargo(self) -> float:
        return self.price / max(1, self.cargo)


def hold_of(spec: Any, ship_type: str, cfg: StartupConfig) -> int | None:
    """The cargo capacity a shipyard read shows (the cargo modules' capacities), else the configured estimate."""
    shown = sum(m.capacity or 0 for m in spec.modules if "CARGO" in m.symbol)
    return shown or cfg.cargo_estimates.get(ship_type)


async def read_options(hq: HqClient, system: str, cfg: StartupConfig) -> dict[str, CargoOption]:
    """Every ship type of the cached shipyard reads that has a hold and a tank, no extractor mounts and a known
    price, with the best route per hour a ship of its spec would have in `system`."""
    options = {}
    for ship_type, spec in (await hq.ship_specs()).items():
        cargo, tank, speed = hold_of(spec, ship_type, cfg), spec.frame.fuelCapacity, spec.engine.speed
        if not cargo or tank <= 0 or any(m.symbol.startswith(EXTRACTOR_MOUNTS) for m in spec.mounts):
            continue
        if prices := await hq.ship_type_prices(ship_type):
            rate = await hq.trade_rate(system, speed, cargo, tank, PRICE_AGE.total_seconds())
            options[ship_type] = CargoOption(ship_type, prices[0].purchase_price, cargo, speed, tank, rate)
    return options


def choose(options: dict[str, CargoOption], cfg: StartupConfig) -> str:
    """
    The type to buy: `cargo_type` when configured, else the best `score` (credits per hour per credit of price); with
    no route paying for any type (all scores 0) the cheapest per unit of hold, and with nothing known the light
    shuttle (live: 40 hold at about 109k, the best cargo per credit). Ties: the cheaper price, then the name.
    """
    if cfg.cargo_type:
        return cfg.cargo_type
    if not options:
        return SHUTTLE
    ranked = sorted(options.values(), key=lambda o: (-o.score, o.credits_per_cargo, o.price, o.ship_type))
    return ranked[0].ship_type
