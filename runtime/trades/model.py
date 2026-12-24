"""A trade as the log shows it, and the sums over completed ones."""
from datetime import datetime

from pydantic import BaseModel

PLANNED, BUYING, CARRYING, SELLING, COMPLETED, ABANDONED = (
    "planned", "buying", "carrying", "selling", "completed", "abandoned")
STAGES = (PLANNED, BUYING, CARRYING, SELLING, COMPLETED, ABANDONED)


def system_of(waypoint: str) -> str:
    return waypoint.rsplit("-", 1)[0]


class Trade(BaseModel):
    ship: str
    operation_id: str | None = None
    operation_kind: str | None = None
    good: str
    stage: str = CARRYING
    units: int  # bought (planned: to buy)
    units_sold: int = 0
    buy_waypoint: str
    sell_waypoint: str | None = None  # the last sale's; before one, the plan's when a running actor tells it
    buy_cost: int = 0
    sale_revenue: int = 0
    net: int | None = None  # revenue - cost, once completed or abandoned
    fuel_cost: int = 0  # refuels while it was open (shared with the ship's other open trades); not in `net`
    jump_cost: int = 0  # ANTIMATTER likewise
    opened_at: datetime | None = None  # first purchase (planned: None)
    bought_at: datetime | None = None  # last purchase
    first_sold_at: datetime | None = None
    closed_at: datetime | None = None  # completed or abandoned: the last movement

    @property
    def open_units(self) -> int:
        return self.units - self.units_sold


class TradeTotals(BaseModel):
    """Completed trades only."""
    trades: int = 0
    units: int = 0
    buy_cost: int = 0
    sale_revenue: int = 0
    net: int = 0
    fuel_cost: int = 0
    jump_cost: int = 0
    net_after_travel: int = 0  # net - fuel_cost - jump_cost
    winners: int = 0
    losers: int = 0
