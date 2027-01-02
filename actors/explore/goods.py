"""How much tradeable goods a system has within two jumps (pure): what unclaimed systems are claimed by."""
from collections import defaultdict
from collections.abc import Iterable
from statistics import median

from actors.scout.worth import FUEL_GOODS

JUMP_DISCOUNT = 0.6  # what an other side is worth per jump away
REACH = 2  # jumps looked at for the other side of a good

#: (market, system, good, listing, purchase price, sell price, trade volume); prices None until read by a ship
Row = tuple[str, str, str, str, int | None, int | None, int | None]


def good_values(rows: Iterable[Row]) -> dict[str, float]:
    """Good -> its typical spread (median importer's sell price less median exporter's purchase price) times the
    smaller median trade volume; only goods priced on both sides that pay."""
    sides: dict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)
    for _, _, good, listing, buy, sell, volume in rows:
        price = {"EXPORT": buy, "IMPORT": sell}.get(listing)
        if price is not None and volume is not None and good not in FUEL_GOODS:
            sides[good, listing].append((price, volume))
    found = {}
    for good in {good for good, _ in sides}:
        out, into = sides.get((good, "EXPORT")), sides.get((good, "IMPORT"))
        if not out or not into:
            continue
        spread = median(p for p, _ in into) - median(p for p, _ in out)
        if spread > 0:
            found[good] = spread * min(median(v for _, v in out), median(v for _, v in into))
    return found


def listings(rows: Iterable[Row]) -> tuple[dict[str, dict[str, int]], dict[str, dict[str, int]]]:
    """(exports, imports): system -> good -> how many of its markets list it so."""
    exports: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    imports: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for _, system, good, listing, *_ in rows:
        if listing in ("EXPORT", "IMPORT"):
            (exports if listing == "EXPORT" else imports)[system][good] += 1
    return exports, imports


def ring(links: dict[str, set[str]], system: str, jumps: int = REACH) -> dict[str, int]:
    """Every system within `jumps` of `system` (itself included) -> the jumps to it."""
    found, level = {system: 0}, [system]
    for depth in range(1, jumps + 1):
        level = [o for here in level for o in links.get(here, ()) if o not in found]
        for other in level:
            found[other] = depth
    return found


def reach(system: str, near: dict[str, int], values: dict[str, float], exports: dict, imports: dict) -> float:
    """What the system's exports are worth sold to importers `near`, and its imports bought from exporters there."""
    total = 0.0
    for own, other in ((exports, imports), (imports, exports)):
        for good, count in own.get(system, {}).items():
            weights = [JUMP_DISCOUNT ** jumps for o, jumps in near.items() if good in other.get(o, ())]
            total += values.get(good, 0) * count * max(weights, default=0)
    return total
