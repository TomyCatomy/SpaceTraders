"""Where a bought ship is first needed (`Target`) and what each candidate shipyard costs (`YardCost`, `Leg`)."""
from datetime import datetime

from pydantic import BaseModel

# Credits per second of a ship's time on the way, for `delivery` (the presence ship's trip to the yard and the bought
# ship's trip on to where it is needed): the contract planner's CONTRACT_TIME_VALUE, the same order of magnitude as
# what one of our trade or mining ships earns per second (docs/live-runs/).
DELIVERY_TIME_VALUE = 20.0

MAX_SOURCE_JUMPS = 3  # yards farther than this many jumps (from the presence ship, or on to the target) are not used


class Target(BaseModel):
    """Where a bought ship goes first: a waypoint, or only a system (a pool's), whose gate it then reaches."""
    system: str
    waypoint: str | None = None


class Leg(BaseModel):
    """A trip estimated from the cache: CRUISE fuel at the cached FUEL price, ANTIMATTER per jump, and the ship's time
    (flight plus jump cooldowns) at the order's `time_value`."""
    jumps: int = 0
    via: list[str] = []  # the gates jumped to, in turn
    antimatter: int = 0
    fuel: int = 0  # credits
    seconds: int = 0
    time_credits: int = 0

    @property
    def cost(self) -> int:
        return self.antimatter + self.fuel + self.time_credits


class YardCost(BaseModel):
    """One shipyard selling the type, as ranked: its known price, the presence ship that would go there (None: one
    of ours is docked there) with its trip, and the bought ship's trip to the target. `total` is what the ranking
    compares: the price, plus both trips with `delivery`."""
    shipyard: str
    system: str
    price: int
    prices_at: datetime
    presence: str | None = None
    presence_trip: Leg | None = None
    delivery_trip: Leg | None = None  # None: no target, or none reachable from here
    total: int
