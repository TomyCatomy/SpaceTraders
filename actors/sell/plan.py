"""SellCargo's state, and the best known market for each good aboard."""
from enum import StrEnum
from typing import Literal

from actors.travel import TravelState
from runtime.actor import Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState


class SellPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    ARRIVED = "ARRIVED"
    MARKET = "MARKET"
    SAW_MARKET = "SAW_MARKET"
    SELL = "SELL"
    JETTISON = "JETTISON"


class SellCargoState(BaseState):
    kind: Literal["sell_cargo"] = "sell_cargo"
    phase: SellPhase = SellPhase.SHIP

    ship: str
    keep: list[str] = ["FUEL"]
    burn: bool = False  # its trips may fly BURN hops (TravelState.allow_burn)
    time_value: float | None = None  # its trips' value of time, credits/s (TravelState.time_value)
    route: bool = False  # plan a sale route (planning.py: price, distance, our impact) instead of each good's best
    jettison_unsold: bool = False  # jettison goods no known market buys (in `markets`), rather than keep them
    markets: list[str] = []  # sell only at these (not with `route`; empty: anywhere in the system)

    planned: bool = False
    plan: dict[str, str] = {}  # good -> market to sell it at
    order: list[str] = []  # with `route`: the markets in visiting order
    planned_value: int = 0  # with `route`: revenue less the route's time and fuel, as planned
    to_jettison: list[str] = []
    speed: int = 30
    # The ship, as last seen.
    system: str | None = None
    location: str | None = None
    nav_status: str | None = None
    cargo: dict[str, int] = {}
    # The market being sold to, as last read.
    trade_volume: dict[str, int] = {}  # good -> units per transaction
    market_read: str | None = None  # the market those volumes are from

    sold: dict[str, int] = {}
    earned: int = 0
    kept: dict[str, int] = {}  # good -> units left aboard (no known buyer, or the market did not trade it)
    jettisoned: dict[str, int] = {}

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}


def _plan(s: SellCargoState, ctx: StepContext) -> None:
    reader = getattr(ctx.cache, "reader", None)
    for good in sorted(g for g, units in s.cargo.items() if g not in s.keep and units > 0):
        market = None if reader is None else _buyer(reader, good, s.system, s.markets)
        if market is None and s.jettison_unsold and reader is not None:
            s.to_jettison.append(good)
        elif market is None:
            s.kept[good] = s.cargo[good]
        else:
            s.plan[good] = market
    s.planned = True


def _buyer(reader, good: str, system: str | None, markets: list[str]) -> str | None:
    """The market (of `markets`, if any) with the best known sell price, else one that imports the good, else any
    that trades it."""
    best = [p.market for p in reader.best_sale(good, system=system)]
    known = reader.markets_trading(good, system=system, listing="IMPORT") + reader.markets_trading(good, system=system)
    allowed = [m for m in best + known if not markets or m in markets]
    return allowed[0] if allowed else None


def _next(s: SellCargoState) -> Outcome:
    if any(s.cargo.get(g, 0) > 0 for g in s.to_jettison):
        return SellPhase.JETTISON
    left = [(market, good) for good, market in s.plan.items() if s.cargo.get(good, 0) > 0]
    if not left:
        return None
    here = [good for market, good in left if market == s.location]
    if not here or s.nav_status != "DOCKED":
        market = s.location if here else _next_market(s, left)
        return Call(TravelState(ship=s.ship, dest=market, dock=True, allow_burn=s.burn,
                                time_value=s.time_value), then=SellPhase.ARRIVED)
    if s.market_read != s.location:
        return SellPhase.MARKET
    return SellPhase.SELL


def _next_market(s: SellCargoState, left: list[tuple[str, str]]) -> str:
    """The route's next market with something left to sell there, else the first by name."""
    markets = {market for market, _ in left}
    return next((m for m in s.order if m in markets), min(left)[0])
