"""Shared helpers of the dispatcher tests."""
import asyncio
from typing import Any

import httpx

from actors.automation import Rule
from actors.dispatcher import Dispatcher, DispatcherPolicy
from harness.crash import make_api
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.state import BaseState
from runtime.store import StateStore
from runtime.supervisor import Supervisor

A, B, C, FAR = "X1-TEST-A1", "X1-TEST-B2", "X1-TEST-C3", "X1-TEST-FAR"


STATION_B = {"job": "station", "params": {"waypoint": B}}  # for `policy(...)`
STATION_B_RULE = {"do": {"start": {"kind": "station", "params": {"waypoint": B}}}}  # a rule as `AddRule` takes it


def world(ships: int = 3) -> FakeServer:
    server = FakeServer()
    for symbol, x, y in [(A, 0, 0), (B, 30, 40), (C, 60, 80), (FAR, 3000, 4000)]:
        server.add_waypoint(symbol, x, y, sells_fuel=symbol != FAR)
    for n in range(1, ships + 1):
        server.add_ship(f"SHIP-{n}", A)
    return server


def _rule(spec: dict[str, Any]) -> Rule:
    """A rule from `{job, params, roles / frames / ships}`: start `job` on the ships that match."""
    match = {k: v for k, v in spec.items() if k not in ("job", "params")}
    return Rule.starting(spec["job"], params=spec.get("params"), **match)


def policy(*rules: dict[str, Any], **kwargs: Any) -> DispatcherPolicy:
    return DispatcherPolicy(rules=[_rule(r) for r in rules], rescan_seconds=None, **kwargs)


def supervisor_for(server: FakeServer, store: StateStore,
                   transport: httpx.AsyncBaseTransport | None = None) -> Supervisor:
    return Supervisor(StepContext(make_api(transport or server.transport()), server.clock), store)


async def settle(supervisor: Supervisor, dispatcher: Dispatcher, limit: int = 5000) -> None:
    """Run until the dispatcher is parked and no other actor runs. Raises what kills an actor (e.g. Crash)."""
    async def poll() -> None:
        for _ in range(limit):
            if supervisor.is_parked(dispatcher.actor_id) and len(supervisor.snapshot()) == 1:
                return
            await asyncio.sleep(0)
        raise AssertionError(f"not settled: {[(a['kind'], a['phase']) for a in supervisor.snapshot()]}")

    poller = asyncio.ensure_future(poll())
    watcher = asyncio.ensure_future(supervisor.wait(dispatcher.actor_id))  # raises if any actor dies of a Crash
    done, _ = await asyncio.wait({poller, watcher}, return_when=asyncio.FIRST_COMPLETED)
    for task in (poller, watcher):
        task.cancel()
    await asyncio.gather(poller, watcher, return_exceptions=True)
    (watcher if watcher in done else poller).result()


async def wait_for(condition, limit: int = 5000) -> None:
    for _ in range(limit):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


def jobs_in(store: StateStore, kind: str = "travel") -> list[BaseState]:
    return [s for s in store.load() if s.kind == kind]


def where(server: FakeServer) -> dict[str, tuple]:
    return {ship: info[:2] for ship, info in server.snapshot()["ships"].items()}
