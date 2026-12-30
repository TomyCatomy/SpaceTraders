"""What was earned over a window, from completed trades and contracts (never the credits' change: goods bought and not
yet sold are no loss), less what fuel, jumps and ships cost in it."""
from datetime import datetime

from scripts.expand.hq import ExpandHq


async def surplus(hq: ExpandHq, since: datetime, now: datetime, extra_spent: int) -> int:
    """Completed trades and contracts, less fuel, jumps and ships (exploring's own probes and jumps are among them).
    `extra_spent`: what exploring spent of earlier top-ups, paid out of earlier windows' earnings, so not a cost of
    this one too."""
    trades = await hq.trade_net(since)
    contracts = sum(r.actual for r in await hq.contract_outcomes()
                    if r.status == "done" and r.actual is not None and r.finished_at and since < r.finished_at <= now)
    fuel, invested = await _costs(hq, since)
    return trades + contracts - fuel - invested + min(extra_spent, invested)


async def _costs(hq: ExpandHq, since: datetime) -> tuple[int, int]:
    """(fuel bought, ships and jumps)."""
    groups = await hq.ledger_groups("kind", "good", since=since)
    fuel = -sum(g.net for g in groups if g.keys["kind"] == "PURCHASE" and g.keys["good"] == "FUEL")
    invested = -sum(g.net for g in groups if g.keys["kind"] in ("SHIP_PURCHASE", "JUMP"))
    return fuel, invested
