"""Helpers of the startup kill-and-resume tests: run a controller until a condition, kill it, and look at the store."""
import asyncio
import sqlite3

import actors.contract.state as contract_state
import actors.trade.state as trade_state
from harness.transport import Crash
from runtime.store import StateStore


async def killed_when(condition, run_startup, run, hooks, server) -> None:
    """Run `run_startup(run, hooks)` and kill the process (cancel everything mid-flight) at the first request that
    finds `condition()` true. Looking at each request, never after a real delay, makes the kill the same point of the
    run on any machine, and no passing state is missed."""
    task = asyncio.create_task(run_startup(run, hooks))
    broken: list[Exception] = []  # raised into a request it would only be retried, forever
    process = _Process(server, hooks.store)

    def look(call: str) -> None:
        if process.dead:
            raise Crash(call)
        try:
            met = condition()
        except Exception as error:  # noqa: BLE001 - raised to the test below
            broken.append(error)
            met = True
        if met:
            process.die()
            task.cancel()

    server.on_request = look
    try:
        await asyncio.wait({task})
    finally:
        server.on_request = None
        process.bury()
    if broken:
        raise broken[0]
    assert task.cancelled(), f"the run ended before the kill: {task.exception() or task.result()}"


class _Process:
    """What of the run outlives its kill. Cancelling the script does not stop the HQ it started at once: that runs on
    while its server shuts down, which takes real time. A killed process does nothing more, so from `die` on no request
    reaches the game (`Crash`, in `look`) and no time passes, and `bury` puts the database back to how `die` found it
    and forgets what was remembered in memory. Else what a resume finds depends on how fast the machine is."""

    def __init__(self, server, store: StateStore):
        self.server, self.store, self.dead = server, store, False
        self._database = sqlite3.connect(":memory:")

    def die(self) -> None:
        self.dead = True
        self.server.clock.sleep = _never_wakes
        self._copy(to_snapshot=True)

    def bury(self) -> None:
        vars(self.server.clock).pop("sleep", None)
        if self.dead:
            self._copy(to_snapshot=False)
            trade_state._IDLE.clear()
            contract_state._INFEASIBLE.clear()
        self._database.close()

    def _copy(self, to_snapshot: bool) -> None:
        connection = self.store.engine.raw_connection()
        try:
            live = connection.driver_connection
            source, target = (live, self._database) if to_snapshot else (self._database, live)
            source.backup(target)
        finally:
            connection.close()


async def _never_wakes(_seconds: float) -> None:
    await asyncio.get_running_loop().create_future()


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
