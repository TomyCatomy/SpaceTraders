"""The four opportunity views over one cache, with the assumptions they share (what HQ's /prospects routes call)."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from actors.extraction import Hauler
from actors.jump import JumpLink, jump_cooldown
from actors.prospect.opportunities.drones import measured_credits, measured_rates
from actors.prospect.opportunities.extraction import extraction_prospects
from actors.prospect.opportunities.fleet import fleet_spec
from actors.prospect.opportunities.models import (
    Assumptions,
    ExtractionList,
    ProspectList,
    ShipList,
    TradeList,
)
from actors.prospect.opportunities.ranked import ranked
from actors.prospect.opportunities.ships import OUTLIER_FACTOR, ship_prospects
from actors.prospect.opportunities.trade import DEFAULT_MAX_JUMPS, trade_links, trade_prospects
from actors.prospect.score import ShipSpec
from actors.trade import TradeState

NOTES = [
    "trade: a round from the buy market to the sell market (the trip to the buy market is not counted), the ship's "
    "hold filled within 3 trade-volume transactions per side, each moving the price 5% against us; quotes moved by "
    "our own trades since they were read and by our running trade actors' plans; BURN where it pays",
    "inter: a jump's ANTIMATTER at the origin gate's cached price (else 5,000) and its cooldown counted as time; "
    "paths through a middle system are priced as their jumps summed (the trade job itself jumps once)",
    "extraction: one drone's kept units per hour (measured by our running extraction at the site, else our drone's "
    "mounts and cooldown, else 4 units per 70 s) x the value per unit: hauled = the best market's price less a "
    "transport's round trip (2 credits/s plus fuel, shared over its hold), here = the spot markets' price; goods "
    "worth under 35% of the site's best are jettisoned; trade volume and our price impact on the spot are not modelled",
    "ships: last known price per yard; an outlier is over 3x (or under 1/3 of) the type's median",
]


@dataclass
class Prospecting:
    """`ship`: the trade ship (None: our fleet's most common trader, else ShipSpec's defaults); `actors`: the
    running actors' states as dicts (the trade plans' and extractions' parts are used)."""
    reader: Any
    now: datetime
    ship: ShipSpec | None = None
    max_age: timedelta | None = None
    cooldown: int | None = None
    max_jumps: int = DEFAULT_MAX_JUMPS
    actors: list[dict[str, Any]] = field(default_factory=list)
    ship_from: str | None = None  # the cached ship `ship` was taken from, if any

    def __post_init__(self) -> None:
        if self.ship is None:
            self.ship, self.ship_from = fleet_spec(self.reader)

    def assumptions(self) -> Assumptions:
        cooldown = self.cooldown if self.cooldown is not None else jump_cooldown(self.reader)
        return Assumptions(ship=self.ship, ship_from=self.ship_from, jump_cooldown=cooldown,
                           max_jumps=self.max_jumps, notes=NOTES,
                           max_age_seconds=None if self.max_age is None else self.max_age.total_seconds())

    def links(self) -> list[JumpLink]:
        return trade_links(self.reader, self.cooldown, self.max_jumps)

    def trade(self, system: str | None = None, kind: str | None = None, limit: int = 50, ship: str | None = None,
              rank: str = "cycle") -> TradeList:
        running = [a for a in self.actors if a.get("kind") == "trade"]
        routes = trade_prospects(self.reader, self.now, self.ship, system, self.max_age, kind, self.links(),
                                 _trade_states(running), ship, rank)
        return TradeList(assumptions=self.assumptions(), routes=routes[:limit])

    def extraction(self, system: str | None = None, mode: str | None = None, limit: int = 50) -> ExtractionList:
        running = [a for a in self.actors if a.get("kind") == "extraction"]
        sites = extraction_prospects(self.reader, self.now, Hauler(self.ship.speed, self.ship.cargo), system, mode,
                                     measured_rates(running), self.max_age,
                                     measured_credits(running, self.reader, self.now))
        return ExtractionList(assumptions=self.assumptions(), sites=sites[:limit])

    def ships(self, system: str | None = None, ship_type: str | None = None,
              factor: float = OUTLIER_FACTOR) -> ShipList:
        return ShipList(outlier_factor=factor,
                        ship_types=ship_prospects(self.reader, self.now, system, ship_type, self.max_age, factor))

    def all(self, system: str | None = None, kind: str | None = None, limit: int = 20,
            factor: float = OUTLIER_FACTOR, ship: str | None = None, rank: str = "cycle") -> ProspectList:
        trade = self.trade(system, limit=10_000, ship=ship, rank=rank).routes if kind in (None, "trade") else []
        sites = self.extraction(system, limit=10_000).sites if kind in (None, "extraction") else []
        ships = self.ships(system, factor=factor).ship_types if kind in (None, "ships") else []
        return ProspectList(assumptions=self.assumptions(),
                            opportunities=ranked(trade, sites, ships, self.now, factor, limit, rank))


def _trade_states(actors: list[dict[str, Any]]) -> list[TradeState]:
    return [TradeState.model_validate(a) for a in actors]
