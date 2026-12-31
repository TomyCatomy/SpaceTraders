"""Bulk freighters, bought at a steady pace while they are the investment. Where enough are near the seller already
(`spread.py`), each is delivered to the system that pays it best by its routes there. Hauling (`../haul.py`) then
trades it."""
from datetime import timedelta
from pathlib import Path

from scripts.common.actions import Action, wait
from scripts.common.api import ShipInfo
from scripts.common.earning.ship_fund import saving_for
from scripts.common.haul import haulable
from scripts.expand.config import ExpandConfig
from scripts.expand.growth.buy_order import KEY, at_yard, buy_action, cost_of, repays
from scripts.expand.growth.orders import settle_orders
from scripts.expand.growth.pace import left, recent_systems
from scripts.expand.growth.rank import apart, candidates, value_of
from scripts.expand.growth.spread import buying_yard, headings, spreads
from scripts.expand.growth.verdict import BUY
from scripts.expand.growth_record import Candidate, Order
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress

EMPTY = "freighter:empty"


def owned(look: Look, cfg: ExpandConfig) -> list[ShipInfo]:
    haul = cfg.haul_settings()
    return [s for s in look.ships if haulable(s.symbol, s.role, s.cargo_capacity, haul)]


def note_order(progress: ExpandProgress, now, actor_id: str | None = None) -> None:
    """HQ took the order: it counts against the pace (until it ends without buying, `orders.py`)."""
    progress.growth.orders.append(Order(at=now, systems=progress.growth.planned, actor_id=actor_id))


async def buy_freighters(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig,
                         haul: Path | None = None) -> list[Action]:
    """Also sets what is saved (`progress.freighter_fund`): unchanged while an order is under way. `haul`: the
    hauling record, which says where the freighters are heading."""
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
    return said + await _buy_due(hq, look, progress, cfg, unpaid, haul)


async def _save_for_one(hq: ExpandHq, progress: ExpandProgress, cfg: ExpandConfig) -> None:
    prices = await hq.ship_type_prices(cfg.freighter_type)
    progress.freighter_fund = min(progress.freighter_fund, saving_for(prices[0].purchase_price) if prices else 0)


async def _buy_due(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig, unpaid: int,
                   haul: Path | None) -> list[Action]:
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
    yard = buying_yard(prices, look, cfg)
    heading = await headings(hq, look, ships, haul)
    return await _order(hq, look, progress, cfg, price, yard, [s.system for s in ships], heading, room_left, unpaid)


def _refused_lately(progress: ExpandProgress, look: Look, cfg: ExpandConfig) -> bool:
    """The last order was not taken: not at once again."""
    since = progress.since(KEY, look.now)
    last = progress.growth.orders[-1].at if progress.growth.orders else None
    if since is None or since >= cfg.retry_seconds:
        return False
    return last is None or last < look.now - timedelta(seconds=since)


async def _order(hq, look, progress, cfg, price, yard, there, heading, room_left, unpaid) -> list[Action]:
    """One order is of one kind (delivered, or left at the seller): a ship of the other kind waits for the next."""
    found = await candidates(hq, look, progress, cfg)
    if not found:
        return [wait(KEY, "no system known where a freighter would earn anything")]
    g = progress.growth
    waiting = [s for o in g.orders[len(g.orders) - unpaid:] for s in o.systems] if unpaid else []
    there, heading = there + waiting, heading + waiting
    recent = recent_systems(g.orders, len(owned(look, cfg)), look.now, cfg)
    room = await hq.budget_room(f"ship:{cfg.freighter_type}:expand", "SHIP") or 0
    chosen, total, spread, why = [], 0, None, "the next freighter is not due yet"
    while len(chosen) < room_left:
        away = await spreads(hq, look, progress, cfg, yard, heading)
        if spread is not None and away != spread:
            break
        waiting_for = recent + [c.system for c in chosen]
        pick = await _pick(hq, look, progress, cfg, found if away else [at_yard(yard, found, there)], there,
                           waiting_for)
        if pick is None:
            break
        cost = cost_of(pick, price, look, cfg)
        if not repays(pick, there, cost, look, progress, cfg):
            why = f"a freighter at about {cost:,} would not pay back before the reset"
            break
        progress.freighter_fund = progress.freighter_fund or saving_for(cost) * (1 + unpaid)
        if room < total + cost:
            why = f"saving for a freighter at about {cost:,}"
            break
        chosen.append(pick)
        total, spread = total + cost, away
        there, heading = there + [pick.system], heading + [pick.system]
    if not chosen:
        return [wait(KEY, why)]
    return [buy_action(progress, chosen, spread, total, len(owned(look, cfg)), cfg)]


async def _pick(hq, look, progress, cfg, found, there, waiting_for) -> Candidate | None:
    """The best system; one ordered for too recently means only systems far from all such may go now."""
    for candidate in sorted((c for c in found if c is not None), key=lambda c: -value_of(c, there)):
        if value_of(candidate, there) <= 0:
            return None
        if not waiting_for or await apart(hq, look, progress, candidate.system, waiting_for, cfg.far_jumps):
            return candidate
    return None
