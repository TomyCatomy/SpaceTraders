"""Helpers of the startup kill-and-resume tests: run a controller until a condition, kill it, and look at the store."""
import asyncio

from runtime.store import StateStore


async def killed_when(condition, run_startup, run, hooks) -> None:
    """Run `run_startup(run, hooks)` until `condition()` holds, then kill the process (cancel everything mid-flight)."""
    task = asyncio.create_task(run_startup(run, hooks))
    while not task.done() and not condition():
        await asyncio.sleep(0.01)
    assert not task.done(), "the run ended before the kill"
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def fleet_types(server) -> dict[str, int]:
    out: dict[str, int] = {}
    for ship in server.ships.values():
        key = ship.frame if not ship.mounts else ship.mounts[0]
        out[key] = out.get(key, 0) + 1
    return out


def shuttles(server) -> int:
    return sum(1 for ship in server.ships.values() if ship.frame == "FRAME_SHUTTLE")


def trade_pools(store: StateStore) -> list:
    return [s for s in store.load() if s.kind == "multi_ship" and s.template.kind == "trade" and not s.finished]


def dispatcher_policy(store: StateStore) -> dict:
    return next(s for s in store.load() if s.kind == "dispatcher").policy.model_dump(mode="json")
