"""What a haul's legs assumed (from the planner's `Leg`) and what the ledger says happened; recording only."""
from collections.abc import Iterable

from pydantic import BaseModel

from scripts.common.api import LedgerEntry
from scripts.common.haul.model import Leg, Quote
from scripts.common.haul.universe import Universe


class GoodPlan(BaseModel):
    """A unit price is as planned (age and our own price moves in); `*_read` is the quote as last read, `*_age` its
    age in seconds when the leg was chosen. The buy side is absent for goods already aboard."""
    units: int
    buy: float | None = None
    buy_read: int | None = None
    buy_age: int | None = None
    sell: float
    sell_read: int | None = None
    sell_age: int | None = None
    market: str | None = None  # where it is bought
    arrive_age: int | None = None  # the buy price's age on arrival


class LegPlan(BaseModel):
    goods: dict[str, GoodPlan]
    jumps: int
    jump_cost: int
    fuel_cost: int = 0  # the planner does not model fuel
    seconds: int
    discounted: int | None = None  # of a purchase: its expected profit less the discount for old buy prices


class Deal(BaseModel):
    units: int = 0
    money: int = 0  # paid for a purchase, earned for a sale


class Actual(BaseModel):
    bought: dict[str, Deal] = {}
    sold: dict[str, Deal] = {}
    jumps: int = 0
    jump_spend: int = 0
    fuel_spend: int = 0

    def add(self, rows: Iterable[LedgerEntry]) -> None:
        """The ledger rows of one order. FUEL bought (into the tank or the hold) is fuel spend."""
        for e in rows:
            if e.kind == "JUMP":
                self.jumps, self.jump_spend = self.jumps + 1, self.jump_spend - e.amount
            elif e.kind == "PURCHASE" and e.good == "FUEL":
                self.fuel_spend -= e.amount
            elif e.kind in ("PURCHASE", "SELL") and e.good:
                side, sign = (self.bought, -1) if e.kind == "PURCHASE" else (self.sold, 1)
                deal = side.setdefault(e.good, Deal())
                deal.units, deal.money = deal.units + e.units, deal.money + sign * e.amount


def planned(leg: Leg, universe: Universe, now: float) -> LegPlan:
    """What `leg` assumes, chosen at `now`."""
    markets = {(f.side, f.good): f.market for f in leg.flows}

    def read(side: str, good: str) -> Quote | None:
        return universe.quotes.get(markets.get((side, good)), {}).get(good)

    goods, arrive = {}, {f.good: f.at for f in leg.flows if f.side == "B"}
    for lot in leg.lots:
        bought, sold = read("B", lot.good), read("S", lot.good)
        units = max(1, lot.units)
        goods[lot.good] = GoodPlan(
            units=lot.units, sell=round(lot.revenue / units, 2),
            sell_read=sold and sold.sell, sell_age=None if sold is None else round(now - sold.at),
            buy=None if bought is None else round(lot.cost / units, 2),
            buy_read=bought and bought.buy, buy_age=None if bought is None else round(now - bought.at),
            market=bought and bought.market,
            arrive_age=None if bought is None else round(arrive[lot.good] - bought.at))
    fare = sum(lot.revenue - lot.cost for lot in leg.lots) - leg.profit
    return LegPlan(goods=goods, jumps=len(leg.via_buy) + len(leg.via_sell), jump_cost=fare, seconds=round(leg.seconds),
                   discounted=leg.value if leg.buy else None)
