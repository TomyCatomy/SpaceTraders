"""Bulk freighters, bought at a steady pace while they are the investment, each delivered to the system that pays it
best by its routes there. Hauling (`../haul.py`) then trades it."""
from datetime import timedelta

from scripts.common.actions import Action, wait
from scripts.common.api import BuyShips, ShipInfo
from scripts.common.earning.reset import hours_left
from scripts.common.earning.ship_fund import saving_for
from scripts.common.haul import haulable
from scripts.expand.config import ExpandConfig
from scripts.expand.growth.orders import settle_orders
from scripts.expand.growth.pace import left, recent_systems
from scripts.expand.growth.rank import apart, candidates, value_of
from scripts.expand.growth.verdict import BUY
from scripts.expand.growth_record import Candidate, Order
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress

KEY = "freighter"
EMPTY = "freighter:empty"
ANY_JUMPS = 1_000  # the seller may be any number of jumps away


def owned(look: Look, cfg: ExpandConfig) -> list[ShipInfo]:
    haul = cfg.haul_settings()
    return [s for s in look.ships if haulable(s.symbol, s.role, s.cargo_capacity, haul)]


def note_order(progress: ExpandProgress, now, actor_id: str | None = None) -> None:
    """HQ took the order: it counts against the pace (until it ends without buying, `orders.py`)."""
    progress.growth.orders.append(Order(at=now, systems=progress.growth.planned, actor_id=actor_id))


async def buy_freighters(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    """Also sets what is saved (`progress.freighter_fund`): unchanged while an order is under way."""
    g = progress.growth
    running = "buy_ships" in look.running_kinds and cfg.freighter_type in await hq.ordered_types()
    unpaid, failed = await settle_orders(hq, look, g, cfg, running)
    said = [wait(EMPTY, f"a freighter order bought nothing: {'; '.join(failed)}")] if failed else []
    if g.mode != BUY:
        progress.freighter_fund = 0
        return said
    if failed:  # nothing is on order any more: save for one at most
        await _save_for_one(hq, progress, cfg)
    if running or _refused_lately(progress, look, cfg):
        return said
    return said + await _buy_due(hq, look, progress, cfg, unpaid)


async def _save_for_one(hq: ExpandHq, progress: ExpandProgress, cfg: ExpandConfig) -> None:
    prices = await hq.ship_type_prices(cfg.freighter_type)
    progress.freighter_fund = min(progress.freighter_fund, saving_for(prices[0].purchase_price) if prices else 0)


async def _buy_due(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig, unpaid: int) -> list[Action]:
    g = progress.growth
    progress.freighter_fund = 0
    prices = await hq.ship_type_prices(cfg.freighter_type)
    price = prices[0].purchase_price if prices else None
    if price is None or price > cfg.freighter_max_price:
        return [wait(KEY, "no shipyard known to sell a freighter at an acceptable price yet")]
    ships = owned(look, cfg)
    room_left = left(g.orders, len(ships), look.now, cfg)
    if room_left <= 0:
        progress.freighter_fund = saving_for(price) * max(1, unpaid)
        return [wait(KEY, "this hour's freighters are ordered")]
    return await _order(hq, look, progress, cfg, price, [s.system for s in ships], room_left, unpaid)


def _refused_lately(progress: ExpandProgress, look: Look, cfg: ExpandConfig) -> bool:
    """The last order was not taken: not at once again."""
    since = progress.since(KEY, look.now)
    last = progress.growth.orders[-1].at if progress.growth.orders else None
    if since is None or since >= cfg.retry_seconds:
        return False
    return last is None or last < look.now - timedelta(seconds=since)


async def _order(hq, look, progress, cfg, price, there, room_left, unpaid) -> list[Action]:
    found = await candidates(hq, look, progress, cfg)
    if not found:
        return [wait(KEY, "no system known where a freighter would earn anything")]
    g = progress.growth
    there = there + [s for o in g.orders[len(g.orders) - unpaid:] for s in o.systems] if unpaid else there
    recent = recent_systems(g.orders, len(owned(look, cfg)), look.now, cfg)
    room = await hq.budget_room(f"ship:{cfg.freighter_type}:expand", "SHIP") or 0
    chosen, total, why = [], 0, "the next freighter is not due yet"
    while len(chosen) < room_left:
        pick = await _pick(hq, look, progress, cfg, found, there, recent + [c.system for c in chosen])
        if pick is None:
            break
        cost = (pick.yard_price or price) + (look.jump_price or cfg.antimatter_estimate) * _jumps(pick)
        if not _repays(pick, there, cost, look, progress, cfg):
            why = f"a freighter at about {cost:,} would not pay back before the reset"
            break
        progress.freighter_fund = progress.freighter_fund or saving_for(cost) * (1 + unpaid)
        if room < total + cost:
            why = f"saving for a freighter at about {cost:,}"
            break
        chosen.append(pick)
        total, there = total + cost, there + [pick.system]
    if not chosen:
        return [wait(KEY, why)]
    return [_buy(progress, chosen, total, len(owned(look, cfg)), cfg)]


async def _pick(hq, look, progress, cfg, found, there, waiting_for) -> Candidate | None:
    """The best system; one ordered for too recently means only systems far from all such may go now."""
    for candidate in sorted(found, key=lambda c: -value_of(c, there)):
        if value_of(candidate, there) <= 0:
            return None
        if not waiting_for or await apart(hq, look, progress, candidate.system, waiting_for, cfg.far_jumps):
            return candidate
    return None


def _jumps(pick: Candidate) -> int:
    """The delivery's: from the seller, else (no way known from one) from home."""
    return pick.jumps if pick.yard_jumps is None else pick.yard_jumps


def _repays(pick: Candidate, there: list[str], cost: int, look: Look, progress: ExpandProgress,
            cfg: ExpandConfig) -> bool:
    """At the measured rate; until there is one, at what its routes there are taken to make."""
    rate = progress.growth.rate
    rate = value_of(pick, there) if rate is None else rate
    hours = hours_left(progress.reset_at, look.now) - _jumps(pick) * cfg.jump_hours
    return rate > 0 and cfg.payback_share * rate * max(0.0, hours) >= cost


def _buy(progress: ExpandProgress, chosen: list[Candidate], total: int, have: int, cfg: ExpandConfig) -> Action:
    progress.growth.planned = [c.system for c in chosen]
    where = {"deliver_to": chosen[0].market} if len(chosen) == 1 else {"then": [
        {"job": "station", "params": {"waypoint": c.market, "jump": True}} for c in chosen]}
    order = BuyShips(ship_type=cfg.freighter_type, count=len(chosen), delivery=True,
                     max_price=cfg.freighter_max_price, max_jumps=ANY_JUMPS, **where)
    return Action(KEY, f"buy {len(chosen)} freighter(s) beside {have} for {', '.join(progress.growth.planned)}, "
                       f"about {total:,} with the way there", order)
