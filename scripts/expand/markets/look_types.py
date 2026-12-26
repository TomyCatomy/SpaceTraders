"""The types of one tick's view of trading (`look.py` fills them)."""
from dataclasses import dataclass, field

from scripts.common.earning import Sizing
from scripts.expand.hq import Operation
from scripts.expand.look import Look


@dataclass
class SystemTrade:
    system: str
    quote: float = 0.0  # credits/h of the best route for one trader, from cached prices
    pool: Operation | None = None
    spare: list[str] = field(default_factory=list)  # haulers here that no actor holds
    sizing: Sizing | None = None
    values: tuple[float, ...] = ()  # credits/h each ship would add, from current prices (depth.py)
    ratio: float | None = None  # what the pool's recent rounds made of what was planned
    coming: int = 0  # ships on their way here
    dry: bool = False  # an idle ship left lately: no ship in its place (stale.py)
    released: bool = False  # ... this tick: the pool has its change
    command: str | None = None  # its place in a pool is its own choice (command.py): not one of the sized ships

    @property
    def members(self) -> list[str]:
        return [] if self.pool is None else [m.ship for m in self.pool.ships if m.ship != self.command]


@dataclass
class Markets:
    look: Look
    systems: dict[str, SystemTrade]
    busy: str | None = None  # a ship is already on its way: get no other meanwhile
