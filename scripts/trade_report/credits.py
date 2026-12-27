"""The ledger split into what changed the agent's credits, without counting anything twice."""
from collections import defaultdict
from datetime import timedelta

from scripts.trade_report.model import parse_time

CATEGORIES = ("trade pools", "haul orders", "contracts", "jumps", "fuel", "ship purchases", "scrap", "other")
TRADE_SOURCES = ("trade", "route_stop")
TRADE_KINDS = ("multi_ship", "trade")


def haul_spans(record) -> dict[str, list[tuple]]:
    """ship -> the times its hauls ran (finished, open and running), with the hauler's own margins."""
    spans: dict[str, list[tuple]] = defaultdict(list)
    if record is None:
        return spans
    before, after = timedelta(seconds=5), timedelta(seconds=30)
    for haul in record.hauls:
        spans[haul.ship].append((haul.started_at - before, haul.finished_at + after))
    carried = [(lot.ship, lot) for lot in record.carried.values()]
    for running in (*record.open.items(), *record.legs.items(), *carried):
        spans[running[0]].append((parse_time(str(running[1].started_at)) - before, None))
    return spans


def category(row: dict, spans: dict) -> str:
    kind, actor = row["kind"], row["actor_kind"]
    if kind == "JUMP":
        return "jumps"
    if kind == "SHIP_PURCHASE":
        return "ship purchases"
    if kind == "SCRAP" or actor == "scrap_ship":
        return "scrap"
    if kind == "CONTRACT" or actor == "contract_plan":
        return "contracts"
    if kind == "PURCHASE" and row["good"] == "FUEL" and row["source"] not in TRADE_SOURCES:
        return "fuel"
    if any(start <= row["at"] and (end is None or row["at"] <= end) for start, end in spans.get(row["ship"], ())):
        return "haul orders"
    return "trade pools" if actor in TRADE_KINDS else "other"


def split(rows: list[dict], record) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    """(category -> credits, what `other` holds per actor kind, jump spend per actor kind)."""
    spans = haul_spans(record)
    found, other, jumps = dict.fromkeys(CATEGORIES, 0), defaultdict(int), defaultdict(int)
    for row in rows:
        name = category(row, spans)
        found[name] += row["amount"]
        if name == "other":
            other[f"{row['actor_kind']} {row['kind']}"] += row["amount"]
        if name == "jumps":
            jumps[str(row["actor_kind"])] += row["amount"]
    return found, dict(other), dict(jumps)
