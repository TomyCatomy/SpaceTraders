"""
What trading in a system might earn, from its market listings alone (pure): no ship needs to have been there.

A market's prices are only shown while one of our ships is there, but what it exports, imports and exchanges is
always listed. Each listed good gets the typical price of that good under that listing (the median of every price
we know, in any system; `typical_prices`), and `plan_trades` ranks the routes as it would with real quotes. So it is
a guess, good for ranking systems against each other (and against the home system priced the same way), not for
predicting a rate: real prices vary by market, supply and our own trading. Goods without a typical price are skipped
(`priced` counts the listings that had one).
"""
import statistics
from datetime import datetime

from pydantic import BaseModel

from actors.jump import JumpLink
from actors.trade import Quote, TradePlan, plan_trades
from runtime.cache import GoodPrice

Typical = dict[tuple[str, str], tuple[int, int, int]]  # (good, listing) -> (purchase, sell, trade volume)


class ShipSpec(BaseModel):
    """The ship the guess is for (default: a light shuttle)."""
    speed: int = 15
    cargo: int = 40
    fuel_capacity: int = 300


class SystemProspect(BaseModel):
    system: str
    gate: str | None = None
    gate_under_construction: bool | None = None
    markets: int  # markets with known listings
    listings: int  # goods listed in them
    priced: int  # listings that had a typical price
    best_profit_per_hour: float  # of the best guessed route (0: none)
    routes: list[TradePlan]  # the best guessed routes, best first


def typical_prices(prices: list[GoodPrice]) -> Typical:
    """The median purchase price, sell price and trade volume of each good under each listing."""
    groups: dict[tuple[str, str], list[GoodPrice]] = {}
    for p in prices:
        groups.setdefault((p.good, p.listing), []).append(p)
    return {key: (round(statistics.median(p.purchase_price for p in ps)),
                  round(statistics.median(p.sell_price for p in ps)),
                  round(statistics.median(p.trade_volume for p in ps))) for key, ps in groups.items()}


def plan_routes(quotes: list[Quote], coords: dict[str, tuple[int, int]], ship: ShipSpec,
                jumps: list[JumpLink] | None = None) -> list[TradePlan]:
    """`plan_trades` as a prospect sees routes: for a ship of `ship`'s spec starting at the buy market (the trip
    there is not counted), credits unlimited, BURN priced where it pays; with `jumps` also between systems."""
    return plan_trades(quotes, coords, "", free_cargo=ship.cargo, credits=None, speed=ship.speed,
                       fuel_capacity=ship.fuel_capacity, burn=True, jumps=jumps)


def prospect(system: str, listings: dict[str, list[tuple[str, str]]], coords: dict[str, tuple[int, int]],
             typical: Typical, now: datetime, ship: ShipSpec = ShipSpec(), top: int = 5) -> SystemProspect:
    """`listings`: market -> [(good, listing)] as the markets list them."""
    quotes = [Quote(market=m, good=good, listing=listing, purchase_price=typical[(good, listing)][0],
                    sell_price=typical[(good, listing)][1], trade_volume=typical[(good, listing)][2], at=now)
              for m, goods in listings.items() for good, listing in goods if (good, listing) in typical]
    plans = plan_routes(quotes, coords, ship)
    return SystemProspect(system=system, markets=len(listings), listings=sum(map(len, listings.values())),
                          priced=len(quotes), best_profit_per_hour=plans[0].profit_per_hour if plans else 0.0,
                          routes=plans[:top])
