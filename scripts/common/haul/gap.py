"""Where the finished hauls fell short of (or beat) their plan: actual less expected, split by cause."""
from scripts.common.haul.record import Haul
from scripts.common.haul.trip import Deal

CAUSES = ("buy price", "sell price", "units", "jumps", "fuel", "unplanned goods")


def gaps(haul: Haul) -> dict[str, float]:
    """cause -> credits gained (+) or lost (-) against the plan made when the haul was bought. Needs `plan` and
    `traded`. "units": units bought and sold other than planned, at the planned prices."""
    plan, got = haul.plan, haul.traded
    found = dict.fromkeys(CAUSES, 0.0)
    found["jumps"] = plan.jump_cost - got.jump_spend
    found["fuel"] = plan.fuel_cost - got.fuel_spend
    for good in {*plan.goods, *got.bought, *got.sold}:
        bought, sold = got.bought.get(good, Deal()), got.sold.get(good, Deal())
        if (p := plan.goods.get(good)) is None or p.buy is None:
            found["unplanned goods"] += sold.money - bought.money
            continue
        found["buy price"] += bought.units * p.buy - bought.money
        found["sell price"] += sold.money - sold.units * p.sell
        found["units"] += (sold.units - p.units) * p.sell - (bought.units - p.units) * p.buy
    return found


def comparable(hauls: list[Haul]) -> list[Haul]:
    """Those recorded with both a plan and actuals."""
    return [h for h in hauls if h.plan is not None and h.traded is not None]


def gap_report(hauls: list[Haul], each: bool = False) -> str:
    done = comparable(hauls)
    expected, actual = sum(h.expected for h in done), sum(h.actual for h in done)
    lines = [f"{len(done)} hauls with a plan ({len(hauls) - len(done)} without, left out)",
             f"expected {expected:,}  actual {actual:,}  gap {actual - expected:+,}"]
    split = [gaps(h) for h in done]
    lines += [f"  {cause:<16}{round(sum(g[cause] for g in split)):>+14,}" for cause in CAUSES]
    seconds = sum(h.plan.seconds for h in done)
    spent = sum((h.finished_at - h.started_at).total_seconds() for h in done)
    lines.append(f"time: planned {seconds:,} s, taken {spent:,.0f} s")
    if each:
        for haul, found in zip(done, split):
            parts = ", ".join(f"{cause} {round(v):+,}" for cause, v in found.items() if round(v))
            lines.append(f"{haul.finished_at:%m-%d %H:%M} {haul.ship} {haul.buy} -> {haul.sell}: "
                         f"{haul.actual:,} of {haul.expected:,} ({parts})")
    return "\n".join(lines)
