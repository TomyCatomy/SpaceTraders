"""A route's repeating cycle for the views: buy -> sell plus the return sell -> buy (planner untouched)."""
import math
from typing import Mapping

from pydantic import BaseModel

from actors.jump import JumpLink
from actors.trade import TradePlan
from actors.trade.legs import _leg_options

HOUR = 3600


class Cycle(BaseModel):
    """What one ship earns per round on a route it flies back and forth."""
    leg_seconds: int  # buy -> sell (cooldowns included) plus the plan's per-stop overhead
    return_seconds: int  # sell -> buy (the return jump's cooldown included)
    cycle_seconds: int
    return_cost: int  # fuel and ANTIMATTER of the return leg, credits
    return_mode: str
    credits_per_cycle: int  # the plan's profit less return_cost
    credits_per_hour: float  # credits_per_cycle over cycle_seconds


def route_cycle(plan: TradePlan, coords: Mapping[str, tuple[int, int]], speed: int, fuel_capacity: int,
                links: list[JumpLink] | None) -> Cycle | None:
    """`plan` flown on repeat: the return leg in the plan's mode where it fits the tank, else the fastest option.
    `plan.seconds` counts the buy -> sell flight and the overhead (a prospect's ship starts at the buy market).
    None where no link joins the two systems back."""
    options = _leg_options(coords, plan.sell_market, plan.buy_market, speed, fuel_capacity, True, links)
    if not options:
        return None
    mode, fuel, seconds, jump = next((o for o in options if o[0] == plan.modes[1]), min(options, key=lambda o: o[2]))
    cost = math.ceil(fuel * plan.fuel_price / 100) + jump
    total = plan.seconds + seconds
    profit = plan.profit - cost
    return Cycle(leg_seconds=plan.seconds, return_seconds=seconds, cycle_seconds=total, return_cost=cost,
                 return_mode=mode, credits_per_cycle=profit, credits_per_hour=round(profit * HOUR / total, 1))
