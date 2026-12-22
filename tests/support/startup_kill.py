"""Helpers of the startup kill-and-resume tests: run a controller until a condition, kill it, and look at the store."""
import asyncio

from runtime.store import StateStore


async def killed_when(condition, run_startup, run, hooks, server) -> None:
    """Run `run_startup(run, hooks)` and kill the process (cancel everything mid-flight) at the first request that
    finds `condition()` true. Looking at each request, never after a real delay, makes the kill the same point of the
    run on any machine, and no passing state is missed."""
    task = asyncio.create_task(run_startup(run, hooks))
    broken: list[Exception] = []  # raised into a request it would only be retried, forever

    def look(_call: str) -> None:
        if task.cancelling():
            return
        try:
            met = condition()
        except Exception as error:  # noqa: BLE001 - raised to the test below
            broken.append(error)
            met = True
        if met:
            task.cancel()

    server.on_request = look
    try:
        await asyncio.wait({task})
    finally:
        server.on_request = None
    if broken:
        raise broken[0]
    assert task.cancelled(), f"the run ended before the kill: {task.exception() or task.result()}"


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
