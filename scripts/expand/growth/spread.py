"""Whether a new freighter is taken away from its seller: only where more than `spread_count` freighters are already
within `spread_jumps` jumps (over built gates) of the yard it is bought at. Else it trades from that yard."""
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from scripts.common.api import ShipInfo
from scripts.common.haul import load_record
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.markets.paths import gate_path, system_of
from scripts.expand.progress import ExpandProgress


@dataclass(frozen=True)
class Yard:
    waypoint: str
    price: int

    @property
    def system(self) -> str:
        return system_of(self.waypoint)


def buying_yard(prices: list, look: Look, cfg: ExpandConfig) -> Yard | None:
    """Where HQ buys with nothing to deliver to: the cheapest seller, one with a ship of ours docked first (None: no
    seller has a known acceptable price)."""
    docked = {s.waypoint for s in look.ships if s.nav_status == "DOCKED"}
    sellers = [p for p in prices if p.shipyard and p.purchase_price <= cfg.freighter_max_price]
    best = min(sellers, key=lambda p: (p.purchase_price, p.shipyard not in docked, p.shipyard), default=None)
    return None if best is None else Yard(best.shipyard, best.purchase_price)


async def headings(hq: ExpandHq, look: Look, ships: list[ShipInfo], haul: Path | None) -> list[str]:
    """The system each freighter is in, or is on its way to (a delivery trip's end, a haul leg's market)."""
    view = await hq.observation()
    going = {a.ship: system_of(a.dest) for a in view.actors if a.kind == "station" and a.ship and a.dest}
    legs = {} if haul is None else load_record(haul, look.now).legs
    for ship, leg in legs.items():
        going.setdefault(ship, system_of((leg.buy if leg.side == "buy" else None) or leg.sell))
    return [going.get(s.symbol, s.system) for s in ships]


async def spreads(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig, yard: Yard | None,
                  freighters: list[str]) -> bool:
    """Whether the next one is delivered elsewhere; `freighters`: where each one is or will be. An unknown yard: yes."""
    if yard is None:
        return True
    known, read, near = {look.system, yard.system, *progress.systems}, {}, 0
    for system, count in Counter(freighters).items():
        path = await gate_path(hq, yard.system, system, known, read)
        if path is not None and len(path) <= cfg.spread_jumps:
            near += count
    return near > cfg.spread_count
