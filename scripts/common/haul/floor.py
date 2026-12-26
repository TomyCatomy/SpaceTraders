"""The least a unit of each good aboard may be sold for here, and which markets a sale may head for.

A haul's sale is checked before every transaction: below the floor the ship stops selling and takes the rest to another
market. The floor is the larger of `sale_keep` of what was paid and `sale_alt_share` of what the best other market nets
(jumps, the ship's time and requests taken off), but never above the best price known elsewhere: a price nobody else
is known to beat is taken. After `sale_tries` markets given up there is no floor, so a ship is never stuck."""
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.model import Leg, Ship
from scripts.common.haul.plan import Planner
from scripts.common.haul.record import Haul


def final(haul: Haul | None, cfg: HaulConfig) -> bool:
    """Whether the haul's goods go now, whatever they fetch."""
    return haul is not None and haul.tries >= cfg.sale_tries


def floors(planner: Planner, ship: Ship, cargo: dict[str, int], haul: Haul) -> dict[str, float]:
    """good -> the least a unit may fetch at `ship.waypoint` now."""
    if final(haul, planner.cfg):
        return dict.fromkeys(cargo, 0.0)
    return {good: _floor(planner, ship, good, units, haul) for good, units in cargo.items()}


def _floor(planner: Planner, ship: Ship, good: str, units: int, haul: Haul) -> float:
    cfg = planner.cfg
    markets = {q.market for q in planner.dearest(good, ship.waypoint)} - {ship.waypoint, *haul.refused}
    others = _sales(planner, ship, good, units, markets - {haul.buy, *haul.also})
    if not others and haul.buy in markets:  # where it was bought is the only other way out
        others = _sales(planner, ship, good, units, {haul.buy})
    net = max((leg.score / units for leg in others), default=0.0)
    gross = max((leg.lots[0].revenue / units for leg in others), default=0.0)
    return min(max(cfg.sale_keep * haul.paid.get(good, 0), cfg.sale_alt_share * net), gross)


def _sales(planner: Planner, ship: Ship, good: str, units: int, markets: set[str]) -> list[Leg]:
    return [leg for market in sorted(markets) if (leg := planner.sale(ship, market, {good: units}))]


def candidates(legs: list[Leg], haul: Haul | None, cfg: HaulConfig) -> list[Leg]:
    """The sale legs (`Planner.sales_of`, best first) the goods of `haul` may take, best first.

    Never back to the market they were bought at while another takes them. Markets paying under `sale_keep` of the cost
    are passed over while others pay it, and the planned market is given up only for one paying nearly as much (time
    saved alone does not justify it). On the last try: whatever pays most."""
    if haul is None:
        return legs
    away = [leg for leg in legs if leg.sell not in (haul.buy, *haul.also)] or legs
    if final(haul, cfg):
        return sorted(away, key=lambda leg: -leg.profit)
    paying = [leg for leg in away if any(
        lot.revenue >= cfg.sale_keep * haul.paid.get(lot.good, 0) * lot.units for lot in leg.lots)] or away
    planned = next((leg for leg in paying if leg.sell == (haul.planned or haul.sell)), None)
    if planned is None:
        return paying
    return [leg for leg in paying if leg.profit >= cfg.planned_share * planned.profit]
