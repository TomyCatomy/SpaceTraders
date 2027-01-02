"""Selling the chosen shuttles: a trade pool lets one go once its task is done, then the free ship is scrapped (the
scrap sells its hold first)."""
from scripts.common.actions import Action, wait
from scripts.common.api import RemoveMembers, ScrapShip
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import ENDED, Look
from scripts.expand.progress import ExpandProgress


async def sell(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    selling = progress.growth.selling
    if not selling:
        return []
    pools = {m.ship: op.id for op in await hq.operations_of("trade") if op.status not in ENDED for m in op.ships}
    actions = []
    for ship in selling:
        key = f"sell:{ship}"
        since = progress.since(key, look.now)
        if ship in look.held:
            actions.append(wait(key, f"{ship} is held by hand: not sold"))
        elif since is not None and since < cfg.retry_seconds:
            continue
        elif ship in pools:
            out = RemoveMembers(operation_id=pools[ship], ships=[ship], release=True, finish_task=True)
            actions.append(Action(key, f"{ship} leaves its trade pool once its trade is done, to be sold", out))
        elif ship not in look.leased:
            actions.append(Action(key, f"scrap {ship}", ScrapShip(ship=ship)))
    return actions
