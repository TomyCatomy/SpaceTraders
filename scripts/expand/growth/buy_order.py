"""What a freighter costs, whether it pays back, and the order that buys the picked ones."""
from scripts.common.actions import Action
from scripts.common.api import BuyShips
from scripts.common.earning.reset import hours_left
from scripts.expand.config import ExpandConfig
from scripts.expand.growth.rank import value_of
from scripts.expand.growth.spread import Yard
from scripts.expand.growth_record import Candidate
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress

KEY = "freighter"
ANY_JUMPS = 1_000  # the seller may be any number of jumps away


def at_yard(yard: Yard, found: list[Candidate], there: list[str]) -> Candidate | None:
    """A freighter that stays at its seller, as a pick: no way to go, and (hauling takes it anywhere) the best value
    any system offers one more ship. None: none earns."""
    best = max((value_of(c, there) for c in found), default=0.0)
    if best <= 0:
        return None
    values = [best] * (there.count(yard.system) + 1)
    return Candidate(system=yard.system, market=yard.waypoint, values=values, jumps=0, yard_jumps=0,
                     yard_price=yard.price)


def jumps_of(pick: Candidate) -> int:
    """The delivery's: from the seller, else (no way known from one) from home."""
    return pick.jumps if pick.yard_jumps is None else pick.yard_jumps


def cost_of(pick: Candidate, price: int, look: Look, cfg: ExpandConfig) -> int:
    return (pick.yard_price or price) + (look.jump_price or cfg.antimatter_estimate) * jumps_of(pick)


def repays(pick: Candidate, there: list[str], cost: int, look: Look, progress: ExpandProgress,
           cfg: ExpandConfig) -> bool:
    """At the measured rate; until there is one, at what its routes there are taken to make."""
    rate = progress.growth.rate
    rate = value_of(pick, there) if rate is None else rate
    hours = hours_left(progress.reset_at, look.now) - jumps_of(pick) * cfg.jump_hours
    return rate > 0 and cfg.payback_share * rate * max(0.0, hours) >= cost


def buy_action(progress: ExpandProgress, chosen: list[Candidate], spread: bool, total: int, have: int,
               cfg: ExpandConfig) -> Action:
    """`spread`: each is brought to its pick's market; else they stay at the seller, where hauling takes them."""
    progress.growth.planned = [c.system for c in chosen]
    where = {}
    if spread:
        where = {"deliver_to": chosen[0].market} if len(chosen) == 1 else {"then": [
            {"job": "station", "params": {"waypoint": c.market, "jump": True}} for c in chosen]}
    order = BuyShips(ship_type=cfg.freighter_type, count=len(chosen), delivery=True,
                     max_price=cfg.freighter_max_price, max_jumps=ANY_JUMPS, **where)
    planned = ", ".join(progress.growth.planned)
    said = (f"for {planned}, about {total:,} with the way there" if spread
            else f"to trade from the seller in {planned}, about {total:,}")
    return Action(KEY, f"buy {len(chosen)} freighter(s) beside {have} {said}", order)
