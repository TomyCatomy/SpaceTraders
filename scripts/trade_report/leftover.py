"""Goods hauls could not sell: the lots sold in the window, and those still aboard (no performance until sold)."""
from collections.abc import Callable

from scripts.common.haul import unsold


def leftover_part(data, m: Callable[[float], str], table: Callable[[str, list[list]], list[str]]) -> list[str]:
    sold = [h for h in data.hauls if h.leftover]
    carried = sorted(data.record.carried.items())
    lines = ["## Leftover cargo", "",
             f"{len(sold)} leftover lots sold in the window, net {m(sum(h.actual for h in sold))} (in the totals and "
             f"tables above, not in expected against actual). {len(carried)} lots still unsold at the copy, "
             f"{m(sum(-lot.actual for _, lot in carried))} of cost not yet recovered (in no net above).", ""]
    if not carried:
        return lines
    return lines + table("ship|good|units unsold|cost not recovered|since UTC", [
        [lot.ship, lot.goods[0], unsold(lot), m(-lot.actual), f"{lot.started_at:%m-%d %H:%M}"] for _, lot in carried])
