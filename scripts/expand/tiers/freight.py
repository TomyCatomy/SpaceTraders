"""What the best freighter pair through each market is worth, from last known prices of any age (pure): a simplified
`scripts/common/haul/` deal (export or exchange -> import or exchange within `max_jumps`, a price step per
`tradeVolume`, up to six transactions a side, one hold shared by the pair's goods, less the jumps), ignoring cooldowns
and the way there."""
from collections import defaultdict

from scripts.common.haul.impact import Impact
from scripts.common.haul.model import BUYS_FROM, SELLS_TO, Quote, system_of
from scripts.common.haul.universe import Universe

TRANSACTIONS = 6  # tradeVolume transactions a side


def reach(universe: Universe, start: str, max_jumps: int) -> dict[str, int]:
    """System -> jumps from `start`, within `max_jumps` over built gates."""
    seen, frontier = {start: 0}, [start]
    for jumps in range(1, max_jumps + 1):
        found = [there for here in frontier for there in universe.links.get(here, ()) if there not in seen]
        frontier = list(dict.fromkeys(found))
        seen.update(dict.fromkeys(frontier, jumps))
    return seen


def lot(buy: Quote, sale: Quote, steps: tuple[float, float], hold: int, margin: float) -> tuple[int, float]:
    """(units, gain) of one good: transaction by transaction while the sale still pays `margin` above the purchase."""
    up, down = steps
    units, gain, limit = 0, 0.0, min(hold, TRANSACTIONS * min(buy.volume, sale.volume))
    while units < limit:
        bought, sold = units // buy.volume, units // sale.volume
        paid = buy.buy * (1 + up) ** bought
        got = sale.sell * (1 - down) ** sold
        if got < paid * (1 + margin):
            break
        more = min((bought + 1) * buy.volume, (sold + 1) * sale.volume, limit) - units  # until a price moves
        units, gain = units + more, gain + more * (got - paid)
    return units, gain


def _sides(universe: Universe) -> tuple[dict[str, list[Quote]], dict[str, list[Quote]]]:
    buys: dict[str, list[Quote]] = defaultdict(list)
    sales: dict[str, list[Quote]] = defaultdict(list)
    for goods in universe.quotes.values():
        for q in goods.values():
            if q.good != "FUEL" and q.volume > 0:
                if q.listing in BUYS_FROM:
                    buys[q.good].append(q)
                if q.listing in SELLS_TO:
                    sales[q.good].append(q)
    for quotes in sales.values():
        quotes.sort(key=lambda q: -q.sell)
    return buys, sales


def _lots(universe: Universe, impact: Impact, hold: int, margin: float, max_jumps: int,
          least: float) -> dict[tuple[str, str], list[tuple[float, float, int]]]:
    """(buy market, sale market) -> (gain per unit, gain, units) of each good that pays there. A lot too small to
    matter (a full hold of goods like it stays under `least`) is left out."""
    buys, sales = _sides(universe)
    near: dict[str, dict[str, int]] = {}
    found: dict[tuple[str, str], list] = defaultdict(list)
    for good, offers in buys.items():
        for b in offers:
            here = system_of(b.market)
            within = near[here] if here in near else near.setdefault(here, reach(universe, here, max_jumps))
            floor, up = b.buy * (1 + margin), impact.step("B", b.volume)
            for s in sales.get(good, ()):
                if s.sell < floor or (s.sell - b.buy) * hold < least:
                    break
                if s.market == b.market or system_of(s.market) not in within:
                    continue
                units, gain = lot(b, s, (up, impact.cfg.sell_step), hold, margin)
                if units:
                    found[b.market, s.market].append((gain / units, gain, units))
    return found


def pair_values(universe: Universe, impact: Impact, hold: int, least: float) -> dict[str, float]:
    """Market -> what the best pair it is a side of makes in one hold, net of jumps (absent: nothing above `least`/8
    a hold of one good)."""
    cfg = impact.cfg
    near: dict[str, dict[str, int]] = {}
    best: dict[str, float] = {}
    lots = _lots(universe, impact, hold, cfg.min_margin, cfg.max_jumps, least / 8)
    for (src, dst), goods in lots.items():
        room, total = hold, 0.0
        for per, _, units in sorted(goods, reverse=True):
            take = min(units, room)
            total, room = total + per * take, room - take
            if room <= 0:
                break
        here = system_of(src)
        within = near[here] if here in near else near.setdefault(here, reach(universe, here, cfg.max_jumps))
        total -= universe.jump_price.get(here, cfg.jump_price) * within[system_of(dst)]
        if total > best.get(src, 0.0):
            best[src] = total
        if total > best.get(dst, 0.0):
            best[dst] = total
    return best
