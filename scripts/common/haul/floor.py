"""The least a unit of each good aboard may be sold for, and which markets a sale may head for.

The cap: no unit goes under `1 - max_loss` of what it cost, whatever was given up or failed before (goods of unknown
cost have no cap). Above the cap, a sale is checked before every transaction: it also moves on for a clearly better
market (`sale_alt_share` of what the best other one nets, jumps, ship time and requests off), and it sells below cost
only where no other market nets more. Neither asks more than the best price known elsewhere. After `sale_tries`
markets given up only the cap is left. The market the goods were bought at is judged like any other."""
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.model import Leg, Ship
from scripts.common.haul.plan import Planner
from scripts.common.haul.record import Haul


def final(haul: Haul | None, cfg: HaulConfig) -> bool:
    """Whether the haul's goods are chased no further: any price within the cap takes them."""
    return haul is not None and haul.tries >= cfg.sale_tries


def least(cfg: HaulConfig, haul: Haul | None, goods) -> dict[str, float]:
    """good -> the cap: the least a unit of it may ever fetch. A good of unknown cost has none."""
    paid = {} if haul is None else haul.paid
    return {good: (1 - cfg.max_loss) * paid[good] for good in goods if good in paid}


def floors(planner: Planner, ship: Ship, cargo: dict[str, int], haul: Haul) -> dict[str, float]:
    """good -> the least a unit may fetch at `ship.waypoint` now."""
    cap = least(planner.cfg, haul, cargo)
    if final(haul, planner.cfg):
        return {good: cap.get(good, 0.0) for good in cargo}
    return {good: max(cap.get(good, 0.0), _better(planner, ship, good, units, haul, cap))
            for good, units in cargo.items()}


def _better(planner: Planner, ship: Ship, good: str, units: int, haul: Haul, cap: dict[str, float]) -> float:
    """What the other markets ask of a price here."""
    markets = {q.market for q in planner.dearest(good, ship.waypoint)} - {ship.waypoint, *haul.refused}
    others = [leg for market in sorted(markets) if (leg := planner.sale(ship, market, {good: units}, cap))]
    net = max((leg.score / leg.lots[0].units for leg in others), default=0.0)
    gross = max((leg.lots[0].revenue / leg.lots[0].units for leg in others), default=0.0)
    return min(gross, max(planner.cfg.sale_alt_share * net, min(net, haul.paid.get(good, 0))))


def candidates(legs: list[Leg], haul: Haul | None, cfg: HaulConfig) -> list[Leg]:
    """The sale legs (`Planner.sales_of`, best first: money recovered less distance and requests, within the cap) the
    goods of `haul` may take. The planned market is given up only for one recovering nearly as much (time saved alone
    does not justify it); on the last try the score alone decides."""
    if haul is None or final(haul, cfg):
        return legs
    planned = next((leg for leg in legs if leg.sell == (haul.planned or haul.sell)), None)
    if planned is None:
        return legs
    return [leg for leg in legs if leg.profit >= cfg.planned_share * planned.profit]
