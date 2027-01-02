"""SellCargo's state, and the best known market for each good aboard."""
from enum import StrEnum
from typing import Literal

from actors.holdroom import excess_units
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
    # good -> the least a unit may fetch: the market is read before each of its transactions, under this it is kept
    min_price: dict[str, int] = {}
    only: list[str] | None = None  # sell only these goods (and the `hold` goods' excess); None: all but `keep`
    hold: list[str] = []  # goods kept aboard up to the capacity less `reserve` (priority order); sold: the excess
    reserve: int = 0  # with `hold`: the room one more extraction needs
    capacity: int = 0  # the hold's size, as last read

    fresh_ship: bool = False  # the next ship read asks the server (a step failed, or the cache left a doubt)
    fresh_market: bool = False  # a step failed, so a sale may have gone unseen: every market read asks the server
    planned: bool = False
    plan: dict[str, str] = {}  # good -> market to sell it at
    order: list[str] = []  # with `route`: the markets in visiting order
    planned_value: int = 0  # with `route`: revenue less the route's time and fuel, as planned
    to_jettison: list[str] = []
    limit: dict[str, int] = {}  # good -> units to sell, fixed at the plan (a `hold` good: its excess only)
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


def sellable(s: SellCargoState) -> dict[str, int]:
    """good -> units this sale may sell: everything aboard but `keep`, within `only`; of a `hold` good its excess."""
    beyond = excess_units(s.cargo, s.hold, s.capacity, s.reserve)
    out = {g: beyond.get(g, 0) if g in s.hold else n for g, n in s.cargo.items()
           if n > 0 and g not in s.keep and (s.only is None or g in s.only)}
    return {g: n for g, n in out.items() if n > 0}


def left(s: SellCargoState, good: str, done: dict[str, int] | None = None) -> int:
    """Units of `good` still to sell (or, with `done` = `jettisoned`, to jettison): the plan's limit less `done`."""
    done = s.sold if done is None else done
    units = min(s.cargo.get(good, 0), s.limit.get(good, s.cargo.get(good, 0)) - done.get(good, 0))
    if good in s.hold:  # from the hold as it is now: a sale applied unseen must not eat into what is kept
        units = min(units, excess_units(s.cargo, s.hold, s.capacity, s.reserve).get(good, 0))
    return units


def _plan(s: SellCargoState, ctx: StepContext) -> None:
    reader = getattr(ctx.cache, "reader", None)
    s.limit = sellable(s)
    for good in sorted(s.limit):
        market = None if reader is None else _buyer(reader, good, s.system, s.markets)
        if market is None and s.jettison_unsold and reader is not None:
            s.to_jettison.append(good)
        elif market is None:
            s.kept[good] = s.limit[good]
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
    if any(left(s, g, s.jettisoned) > 0 for g in s.to_jettison):
        return SellPhase.JETTISON
    todo = [(market, good) for good, market in s.plan.items() if left(s, good) > 0]
    if not todo:
        return None
    here = [good for market, good in todo if market == s.location]
    if not here or s.nav_status != "DOCKED":
        market = s.location if here else _next_market(s, todo)
        return Call(TravelState(ship=s.ship, dest=market, dock=True, allow_burn=s.burn,
                                time_value=s.time_value), then=SellPhase.ARRIVED)
    if s.market_read != s.location:
        return SellPhase.MARKET
    return SellPhase.SELL


def _next_market(s: SellCargoState, todo: list[tuple[str, str]]) -> str:
    """The route's next market with something left to sell there, else the first by name."""
    markets = {market for market, _ in todo}
    return next((m for m in s.order if m in markets), min(todo)[0])
