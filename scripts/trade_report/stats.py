"""Aggregates over deals: totals, per bucket, per group."""
from collections import defaultdict
from statistics import median

from scripts.trade_report.model import CLASSES, HAUL, Deal, Window


def total(deals: list[Deal], hours: float) -> dict:
    ships = len({d.ship for d in deals})
    losses = [d.net for d in deals if d.net < 0]
    net = sum(d.net for d in deals)
    return {"trades": len(deals), "net": net, "median": int(median([d.net for d in deals])) if deals else 0,
            "losers": len(losses), "lost": sum(losses), "ships": ships,
            "per_ship_hour": net / ships / hours if ships else 0, "fuel": sum(d.fuel for d in deals),
            "jumps": sum(d.jumps for d in deals)}


def per_bucket(deals: list[Deal], window: Window) -> list[dict]:
    """Per bucket and class: net, trades, ships that completed something in it, net per such ship-hour."""
    held: dict[tuple[int, str], list[Deal]] = defaultdict(list)
    for deal in deals:
        held[window.index(deal.at), deal.cls].append(deal)
    return [{"start": start, "hours": hours,
             "classes": {cls: total(held[index, cls], hours) for cls in CLASSES}}
            for index, (start, hours) in enumerate(window.buckets())]


def grouped(deals: list[Deal], key) -> list[tuple[str, int, int, int]]:
    """(name, net, trades, losers), highest net first."""
    found: dict[str, list[int]] = defaultdict(list)
    for deal in deals:
        found[key(deal)].append(deal.net)
    rows = [(name, sum(v), len(v), sum(x < 0 for x in v)) for name, v in found.items()]
    return sorted(rows, key=lambda r: (-r[1], r[0]))


def by_good(deals: list[Deal], hauls: list) -> list[tuple[str, int, int, int]]:
    """Pool trades by their good; hauls split per good from their orders (sales less purchases, jumps left out)."""
    parts = [(d.good, d.net) for d in deals if d.cls != HAUL]
    for haul in hauls:
        if haul.traded is None:
            parts.append(("+".join(haul.goods), haul.actual))
            continue
        for good in {*haul.traded.bought, *haul.traded.sold}:
            bought, sold = haul.traded.bought.get(good), haul.traded.sold.get(good)
            parts.append((good, (sold.money if sold else 0) - (bought.money if bought else 0)))
    found: dict[str, list[int]] = defaultdict(list)
    for good, net in parts:
        found[good].append(net)
    rows = [(good, sum(v), len(v), sum(x < 0 for x in v)) for good, v in found.items()]
    return sorted(rows, key=lambda r: (-r[1], r[0]))
