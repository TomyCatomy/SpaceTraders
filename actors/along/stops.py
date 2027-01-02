"""Which stops are worth trading at: each must add at least the threshold."""
from actors.along.plan import Deal, plan_deals


def worthwhile(threshold: int, fixed: set[str] = frozenset(), **plan) -> list[Deal]:
    """`plan_deals(**plan)` without the stops that add less than `threshold` credits to it, worst first. `fixed` stops
    are traded at anyway (the ship is already there, or must sell there)."""
    closed: set[str] = set()
    while True:
        deals = plan_deals(closed=closed, **plan)
        total = sum(d.profit for d in deals)
        used = {plan["stops"][i] for d in deals for i in (d.start, d.end)} - fixed
        gains = {w: total - sum(d.profit for d in plan_deals(closed=closed | {w}, **plan)) for w in used}
        worst = min(sorted(gains), key=gains.get, default=None)
        if worst is None or gains[worst] >= threshold:
            return deals
        closed.add(worst)
