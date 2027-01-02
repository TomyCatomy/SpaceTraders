"""
After the gate, extraction is over (`scrap_extractors`): the home extraction is stopped and its transports are left
to trading (each first sells what it holds), and the mining and siphon drones and surveyor ships are scrapped.
Nothing is bought for extraction by this script.
"""
from scripts.common.actions import Action, wait
from scripts.common.api import ScrapShip, ShipInfo, StartActor, StopOperation
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq, Operation
from scripts.expand.look import ENDED, Look
from scripts.expand.progress import ExpandProgress

_TOOLS = ("MOUNT_MINING_LASER", "MOUNT_GAS_SIPHON", "MOUNT_SURVEYOR")
_FRAMES = ("FRAME_DRONE", "FRAME_MINER")


def extractor(ship: ShipInfo) -> bool:
    """A mining or siphon drone or a surveyor: never the command ship, a shuttle or a probe."""
    return ship.role != "COMMAND" and ship.frame in _FRAMES and any(m.startswith(_TOOLS) for m in ship.mounts)


async def scrap_extractors(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    """This tick's actions; the ships they take are marked leased in `look`, so trading leaves them alone."""
    if not cfg.scrap_extractors or not look.gate_complete:
        return []
    crew = {s.symbol for s in look.ships if extractor(s)}
    ops = [op for op in await hq.operations_of("extraction") if op.status not in ENDED]
    actions = [_stop(op, progress, crew) for op in ops]
    actions += _sell(look, progress)
    for ship in sorted(crew - look.leased):
        actions += _scrap(ship, look, progress, cfg)
    return actions


def _stop(op: Operation, progress: ExpandProgress, crew: set[str]) -> Action:
    freed = {m.ship for m in op.ships} - crew
    progress.freed = sorted(set(progress.freed) | freed)
    return Action(f"extraction:{op.id}", f"end the extraction {op.id}: {len(freed)} transports go trading",
                  StopOperation(operation_id=op.id, release=True))


def _sell(look: Look, progress: ExpandProgress) -> list[Action]:
    """One sale of the hold for each freed transport, once it is free (an empty one is done at once)."""
    ready = [s for s in progress.freed if s not in look.leased and s not in look.held]
    progress.freed = [s for s in progress.freed if s not in ready]
    ready = [s for s in ready if any(x.symbol == s for x in look.ships)]
    look.leased.update(ready)
    return [Action(f"sell:{s}", f"{s} sells what it holds",
                   StartActor(state={"kind": "sell_cargo", "ship": s, "route": True})) for s in ready]


def _scrap(ship: str, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    key = f"scrap:{ship}"
    if ship in look.held:
        return [wait(key, f"{ship} is held by hand: not scrapped")]
    since = progress.since(key, look.now)
    if since is not None and since < cfg.retry_seconds:
        return []
    look.leased.add(ship)
    return [Action(key, f"scrap {ship}: extraction is over", ScrapShip(ship=ship))]
