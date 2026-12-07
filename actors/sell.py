"""
SellCargo: sell what a ship carries, each good where it is known to pay best, inside the ship's system.

`SellCargoState` (kind `sell_cargo`): `ship`, `keep` (goods never sold; FUEL by default, it feeds trips).
1. Read the ship (fresh). At the first read, plan from the cache (`CacheReader.best_sale`, any age, else a market
   known to trade the good: imports first): one market per good aboard. A good with no known buyer stays aboard
   (`kept`). Without a cache nothing is known, and everything stays aboard.
2. Market by market (in the plan's order): travel there and dock (`TravelTo`), read the ship again (the trip may burn
   FUEL from the hold), read the market fresh (prices and `tradeVolume` need a ship there), then sell each of its goods
   in transactions of at most `tradeVolume`. A good the market turns out not to trade stays aboard (`kept`).
DONE when every planned good is sold or kept. Reports `sold` (good -> units) and `earned`.

Used as a CyclicalActor's `terminate` part by the suppliers (actors/contract_plan.py): a ship that gets no more work
from a supplier sells what is left aboard.

Crash safety: decisions come from the cargo as last read and the plan fixed at the first read; after a failed or lost
sale reconcile reads the ship again, so a sale applied unseen shows as cargo and is not repeated.
"""
from enum import StrEnum
from typing import Literal

from actors.fetch import FetchMarketState, FetchShipState
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, finished_sub
from runtime.writeback import note_response


class SellPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    ARRIVED = "ARRIVED"
    MARKET = "MARKET"
    SAW_MARKET = "SAW_MARKET"
    SELL = "SELL"


class SellCargoState(BaseState):
    kind: Literal["sell_cargo"] = "sell_cargo"
    phase: SellPhase = SellPhase.SHIP

    ship: str
    keep: list[str] = ["FUEL"]

    planned: bool = False
    plan: dict[str, str] = {}  # good -> market to sell it at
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

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}


def _plan(s: SellCargoState, ctx: StepContext) -> None:
    reader = getattr(ctx.cache, "reader", None)
    for good in sorted(s.cargo):
        if good in s.keep or s.cargo[good] <= 0:
            continue
        market = None
        if reader is not None:
            best = reader.best_sale(good, system=s.system)
            if best:
                market = best[0].market
            else:
                known = reader.markets_trading(good, system=s.system, listing="IMPORT") or \
                    reader.markets_trading(good, system=s.system)
                market = known[0] if known else None
        if market is None:
            s.kept[good] = s.cargo[good]
        else:
            s.plan[good] = market
    s.planned = True


def _next(s: SellCargoState) -> Outcome:
    left = [(market, good) for good, market in s.plan.items() if s.cargo.get(good, 0) > 0]
    if not left:
        return None
    here = [good for market, good in left if market == s.location]
    if not here or s.nav_status != "DOCKED":
        market = min(left)[0] if not here else s.location
        return Call(TravelState(ship=s.ship, dest=market, dock=True), then=SellPhase.ARRIVED)
    if s.market_read != s.location:
        return SellPhase.MARKET
    return SellPhase.SELL


async def fetch_ship(s: SellCargoState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=SellPhase.SAW_SHIP)


async def saw_ship(s: SellCargoState, ctx: StepContext) -> Outcome:
    ship = finished_sub(s, FetchShipState).result
    nav = ship.nav
    s.system, s.location, s.nav_status = nav.systemSymbol, nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    s.cargo = {item.symbol: item.units for item in ship.cargo.inventory}
    if not s.planned:
        _plan(s, ctx)
    return _next(s)


async def arrived(s: SellCargoState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    s.market_read = None
    return SellPhase.SHIP  # where it is and what the trip left in the hold, from a fresh read


async def fetch_market(s: SellCargoState, ctx: StepContext) -> Outcome:
    return Call(FetchMarketState(system=s.system, waypoint=s.location), then=SellPhase.SAW_MARKET)


async def saw_market(s: SellCargoState, ctx: StepContext) -> Outcome:
    market = finished_sub(s, FetchMarketState).result
    volumes = {g.symbol: g.tradeVolume for g in market.tradeGoods or []}
    s.trade_volume = {}
    for good, at in list(s.plan.items()):
        if at != s.location:
            continue
        if good in volumes:
            s.trade_volume[good] = volumes[good]
        else:  # not traded here after all: keep it
            s.kept[good] = s.kept.get(good, 0) + s.cargo.get(good, 0)
            del s.plan[good]
    s.market_read = s.location
    return _next(s)


async def sell(s: SellCargoState, ctx: StepContext) -> Outcome:
    good = min(g for g, at in s.plan.items() if at == s.location and s.cargo.get(g, 0) > 0)
    units = min(s.cargo[good], s.trade_volume[good])
    result = await ctx.api.fleet.sell(s.ship, good, units)
    note_response(ctx, s.ship, result)
    s.cargo = {item.symbol: item.units for item in result.cargo.inventory}
    s.sold[good] = s.sold.get(good, 0) + result.transaction.units
    s.earned += result.transaction.totalPrice
    return _next(s)


class SellCargo(Actor[SellCargoState]):
    State = SellCargoState
    steps = {
        SellPhase.SHIP: fetch_ship,
        SellPhase.SAW_SHIP: saw_ship,
        SellPhase.ARRIVED: arrived,
        SellPhase.MARKET: fetch_market,
        SellPhase.SAW_MARKET: saw_market,
        SellPhase.SELL: sell,
    }
    priority = Priority.INCOME

    @staticmethod
    async def reconcile(s: SellCargoState, ctx: StepContext) -> None:
        """A sale may have been applied unseen: read the ship again (and the market, for its volumes)."""
        if s.sub is None and s.phase is SellPhase.SELL:
            s.phase, s.market_read = SellPhase.SHIP, None

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)
