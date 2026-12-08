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


class SellCargoState(BaseState):
    kind: Literal["sell_cargo"] = "sell_cargo"
    phase: SellPhase = SellPhase.SHIP

    ship: str
    keep: list[str] = ["FUEL"]
    burn: bool = False  # its trips may fly BURN hops (TravelState.allow_burn)
    time_value: float | None = None  # its trips' value of time, credits/s (TravelState.time_value)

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
    for good in sorted(g for g, units in s.cargo.items() if g not in s.keep and units > 0):
        market = None if reader is None else _buyer(reader, good, s.system)
        if market is None:
            s.kept[good] = s.cargo[good]
        else:
            s.plan[good] = market
    s.planned = True


def _buyer(reader, good: str, system: str | None) -> str | None:
    """The market with the best known sell price, else one that imports the good, else any that trades it."""
    best = reader.best_sale(good, system=system)
    if best:
        return best[0].market
    known = reader.markets_trading(good, system=system, listing="IMPORT") or reader.markets_trading(good, system=system)
    return known[0] if known else None


def _next(s: SellCargoState) -> Outcome:
    left = [(market, good) for good, market in s.plan.items() if s.cargo.get(good, 0) > 0]
    if not left:
        return None
    here = [good for market, good in left if market == s.location]
    if not here or s.nav_status != "DOCKED":
        market = min(left)[0] if not here else s.location
        return Call(TravelState(ship=s.ship, dest=market, dock=True, allow_burn=s.burn,
                                time_value=s.time_value), then=SellPhase.ARRIVED)
    if s.market_read != s.location:
        return SellPhase.MARKET
    return SellPhase.SELL
