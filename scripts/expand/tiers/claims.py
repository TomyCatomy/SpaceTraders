"""Whether to claim new systems (pure): only while the good systems with no ship do not cover the idle shuttles, and
there is time left to earn from them."""
from dataclasses import dataclass

from scripts.common.api import ShipInfo
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress
from scripts.expand.tier_settings import TierSettings


@dataclass(frozen=True)
class Harvest:
    idle: int  # shuttles with no sale lately
    backlog: list[str]  # read systems with a good route and no ship, best first
    hours: float  # until the reset
    open: bool

    def candidates(self, cfg: TierSettings) -> set[str]:
        return set(self.backlog[:self.idle + cfg.idle_spare + cfg.candidates_extra])

    def why(self, cfg: TierSettings) -> str:
        return (f"{len(self.backlog)} good systems without a ship, {self.idle} idle shuttles "
                f"(+{cfg.idle_spare}), {self.hours:.1f} h to the reset")


def harvest(shuttles: list[ShipInfo], sellers: set[str], look: Look, progress: ExpandProgress, hours: float,
            cfg: TierSettings) -> Harvest:
    idle = sum(1 for s in shuttles if s.symbol not in sellers)
    taken = {s.system for s in shuttles} | {dest for dest, _ in progress.sent.values()}
    backlog = [name for name, found in progress.systems.items() if found.read and name not in taken
               and (m := progress.markets.get(name)) is not None and m.quote >= cfg.good_route]
    backlog.sort(key=lambda name: (-progress.markets[name].quote, name))
    wanted = len(backlog) < idle + cfg.idle_spare
    return Harvest(idle, backlog, hours, not cfg.claim_rule or (wanted and hours > cfg.claim_min_hours))
