"""
Live smoke test against the real SpaceTraders API. Run from the repo root: `python scripts/live_smoke.py`.

Reads SPACETRADERS_AGENT_TOKEN from .env, validates the agent, ships and HQ-system waypoints through the pydantic
models, then moves the command ship one hop to the nearest other marketplace with NavigateTo (dock + refuel) and
measures orbit-when-in-orbit and refuel-when-full. Never registers an agent and never prints the token.
"""
import asyncio
import json
import math
import os
import sys
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from actors.navigate import NavigateState  # noqa: E402  (also registers the NavigateTo actor)
from client.client import Client  # noqa: E402
from client.scheduler import ApiScheduler  # noqa: E402
from runtime.actor import StepContext  # noqa: E402
from runtime.cache import SqlFetchCache  # noqa: E402
from runtime.clock import RealClock  # noqa: E402
from runtime.store import StateStore  # noqa: E402
from runtime.supervisor import Supervisor  # noqa: E402

DB_PATH = os.environ.get("LIVE_STATE_DB", "state.db")  # gitignored


def load_env(path: str = ".env") -> dict[str, str]:
    env = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                env[key.strip()] = value.strip()
    return env


class Recorder:
    """httpx event hooks: counts requests and bounds the server clock offset from `Date` headers."""

    def __init__(self):
        self.count = 0
        self.log: list[str] = []
        self._sent: dict[int, float] = {}
        self.lo = -math.inf  # server - local, lower bound (seconds)
        self.hi = math.inf

    async def on_request(self, request: httpx.Request):
        self._sent[id(request)] = time.time()

    async def on_response(self, response: httpx.Response):
        received = time.time()
        sent = self._sent.pop(id(response.request), received)
        self.count += 1
        self.log.append(f"{response.status_code} {response.request.method} {response.request.url.path}")
        date = response.headers.get("date")
        if date:
            server = parsedate_to_datetime(date).timestamp()  # truncated to the second: true time in [d, d+1)
            self.lo = max(self.lo, server - received)
            self.hi = min(self.hi, server + 1 - sent)


async def measure(label: str, coro):
    try:
        result = await coro
        print(f"{label}: 2xx -> {result.model_dump(mode='json')}")
    except httpx.HTTPStatusError as error:
        print(f"{label}: {error.response.status_code} -> {error.response.text}")


async def main():
    token = load_env()["SPACETRADERS_AGENT_TOKEN"]
    recorder = Recorder()

    async def no_register(*_args, **_kwargs):
        raise RuntimeError("agent token rejected; refusing to register a new agent")

    Client.initialize_agent = no_register  # guard: get_client registers when the token is invalid

    t0 = time.monotonic()
    async with ApiScheduler() as scheduler:
        client = await Client.get_client(auth_token=token, scheduler=scheduler)
        client._client._client.event_hooks = {"request": [recorder.on_request], "response": [recorder.on_response]}

        agent = await client.agent.get_my_agent()
        print(f"agent {agent.symbol} hq={agent.headquarters} credits={agent.credits} ships={agent.shipCount}")
        ships = await client.fleet.get_ships()
        for ship in ships:
            print(f"ship {ship.symbol} role={ship.registration.role} at {ship.nav.waypointSymbol} "
                  f"{ship.nav.status} fuel {ship.fuel.current}/{ship.fuel.capacity}")
        system = ships[0].nav.systemSymbol
        waypoints = await client.systems.list_waypoints(system, limit=20)
        print(f"{len(waypoints)} waypoints in {system} validated")
        t_models = time.monotonic()

        ship = next(s for s in ships if s.registration.role == "COMMAND")
        here = next(w for w in waypoints if w.symbol == ship.nav.waypointSymbol)
        markets = [w for w in waypoints if w.symbol != here.symbol
                   and any(t.symbol == "MARKETPLACE" for t in w.traits or [])]
        dest = min(markets, key=lambda w: math.dist((w.x, w.y), (here.x, here.y)))
        print(f"navigating {ship.symbol} {here.symbol} -> {dest.symbol} "
              f"(distance {math.dist((dest.x, dest.y), (here.x, here.y)):.1f})")

        store = StateStore.sqlite(DB_PATH)
        clock = RealClock()
        cache = SqlFetchCache(store.engine)  # fetch actors read and fill state.cache.db
        async with Supervisor(StepContext(client, clock, cache=cache), store) as supervisor:
            state = NavigateState(ship=ship.symbol, dest=dest.symbol, dock=True, refuel=True)
            supervisor.add(state)
            final = await supervisor.wait(state.actor_id)
        t_nav = time.monotonic()
        cached = cache.reader.ship(ship.symbol)
        print(f"cached ships: {len(cache.reader.ships())}, {ship.symbol} cached at {cached and cached.fetched_at}")
        print("final actor state:", json.dumps(final.model_dump(mode="json"), indent=1))

        # Refuel with a full tank (ship is docked), then orbit twice to see orbit-when-in-orbit.
        await measure("refuel (tank full)", client.fleet.refuel(ship.symbol))
        await measure("orbit (docked)", client.fleet.orbit(ship.symbol))
        await measure("orbit (already IN_ORBIT)", client.fleet.orbit(ship.symbol))

        print(f"timings: models {t_models - t0:.1f}s, navigate actor {t_nav - t_models:.1f}s, "
              f"total {time.monotonic() - t0:.1f}s")
        print("scheduler stats:", scheduler.stats())
        print(f"server clock offset (server - local): between {recorder.lo:+.3f}s and {recorder.hi:+.3f}s")
        print(f"requests seen by hooks: {recorder.count} (+1 token check before hooks were attached)")
        print("\n".join(recorder.log))
    print("local now:", datetime.now(UTC).isoformat())


if __name__ == "__main__":
    asyncio.run(main())
