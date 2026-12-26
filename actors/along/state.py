"""RouteStop's state: one stop of a trip."""
from enum import StrEnum
from typing import Literal

from actors.routing import Hop
from actors.trade.impact import Flow
from actors.trade.quotes import Quote
from actors.travel.lots import Lot
from runtime.leases import ship_lease
from runtime.state import BaseState


class StopPhase(StrEnum):
    PLAN = "PLAN"  # from cached prices: anything to do here?
    DOCK = "DOCK"
    MARKET = "MARKET"
    SAW_MARKET = "SAW_MARKET"
    NEXT = "NEXT"  # sell what is due, else buy the next batch, else leave
    SELL = "SELL"
    CREDITS = "CREDITS"
    SAW_CREDITS = "SAW_CREDITS"
    BUY = "BUY"
    ORBIT = "ORBIT"


class Purchase(Lot):
    """The batch about to be bought, at `price` a unit (kept so a lost response can be told from the cargo)."""
    price: int


class RouteStopState(BaseState):
    kind: Literal["route_stop"] = "route_stop"
    phase: StopPhase = StopPhase.PLAN

    ship: str
    system: str
    here: str
    ahead: list[Hop] = []  # the hops after this stop
    markets: list[str] = []
    capacity: int
    others: int = 0  # units aboard that are neither ours nor FUEL
    fuel: int = 0  # FUEL units aboard
    foreign: list[str] = []  # goods not to trade: they were aboard before
    lots: list[Lot] = []
    nav_status: str | None = None
    leave_orbit: bool = False  # the trip ends here in orbit
    docked_here: bool = False  # we docked: go back to orbit at the end

    quotes: dict[str, Quote] = {}  # good -> the fresh price read here
    volumes: dict[str, int] = {}  # good -> units per transaction here
    bought: dict[str, int] = {}  # good -> units bought here
    unfunded: list[str] = []  # goods the budget refused
    buying: Purchase | None = None

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}

    def route_flows(self) -> list[Flow]:
        """What this stop's lots and pending purchase will still trade (actors/trade/impact.py)."""
        flows = [Flow(lot.sell_at, lot.good, -lot.units) for lot in self.lots]
        if (next_ := self.buying) is not None:
            flows += [Flow(next_.bought_at, next_.good, next_.units), Flow(next_.sell_at, next_.good, -next_.units)]
        return flows
