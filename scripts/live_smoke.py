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

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from smoke_support import Recorder, load_env, measure  # noqa: E402  (scripts/, the script's directory)

from actors.navigate import NavigateState  # noqa: E402  (also registers the NavigateTo actor)
from client.client import Client  # noqa: E402
from client.scheduler import ApiScheduler  # noqa: E402
from models.fleet.ship import Ship  # noqa: E402
from models.systems.waypoint import Waypoint  # noqa: E402
from runtime.actor import StepContext  # noqa: E402
from runtime.cache import SqlFetchCache  # noqa: E402
from runtime.clock import RealClock  # noqa: E402
from runtime.store import StateStore  # noqa: E402
from runtime.supervisor import Supervisor  # noqa: E402

DB_PATH = os.environ.get("LIVE_STATE_DB", "state.db")  # gitignored


async def no_register(*_args, **_kwargs):
    raise RuntimeError("agent token rejected; refusing to register a new agent")


class SmokeRun:
    """One run: the client with the recorder's hooks, and the times each phase ended."""

    def __init__(self, client: Client, scheduler: ApiScheduler, recorder: Recorder):
        self.client, self.scheduler, self.recorder = client, scheduler, recorder
        hooks = {"request": [recorder.on_request], "response": [recorder.on_response]}
        client._client._connection.client.event_hooks = hooks
        self.times = {"start": time.monotonic()}

    async def run(self) -> None:
        ship, waypoints = await self.validate_models()
        dest = nearest_market(ship, waypoints)
        await self.navigate(ship, dest)
        await self.probe_edge_cases(ship.symbol)
        self.report()

    async def validate_models(self) -> tuple[Ship, list[Waypoint]]:
        agent = await self.client.agent.get_my_agent()
        print(f"agent {agent.symbol} hq={agent.headquarters} credits={agent.credits} ships={agent.shipCount}")
        ships = await self.client.fleet.get_ships()
        for ship in ships:
            print(f"ship {ship.symbol} role={ship.registration.role} at {ship.nav.waypointSymbol} "
                  f"{ship.nav.status} fuel {ship.fuel.current}/{ship.fuel.capacity}")
        waypoints = await self.client.systems.list_waypoints(ships[0].nav.systemSymbol, limit=20)
        print(f"{len(waypoints)} waypoints in {ships[0].nav.systemSymbol} validated")
        self.times["models"] = time.monotonic()
        return next(s for s in ships if s.registration.role == "COMMAND"), waypoints

    async def navigate(self, ship: Ship, dest: Waypoint) -> None:
        """One NavigateTo (dock + refuel) through a Supervisor; fetch actors read and fill state.cache.db."""
        store = StateStore.sqlite(DB_PATH)
        cache = SqlFetchCache(store.engine)
        async with Supervisor(StepContext(self.client, RealClock(), cache=cache), store) as supervisor:
            state = NavigateState(ship=ship.symbol, dest=dest.symbol, dock=True, refuel=True)
            supervisor.add(state)
            final = await supervisor.wait(state.actor_id)
        self.times["navigate"] = time.monotonic()
        cached = cache.reader.ship(ship.symbol)
        print(f"cached ships: {len(cache.reader.ships())}, {ship.symbol} cached at {cached and cached.fetched_at}")
        print("final actor state:", json.dumps(final.model_dump(mode="json"), indent=1))

    async def probe_edge_cases(self, ship: str) -> None:
        """Refuel with a full tank (the ship is docked), then orbit twice to see orbit-when-in-orbit."""
        await measure("refuel (tank full)", self.client.fleet.refuel(ship))
        await measure("orbit (docked)", self.client.fleet.orbit(ship))
        await measure("orbit (already IN_ORBIT)", self.client.fleet.orbit(ship))

    def report(self) -> None:
        t = self.times
        print(f"timings: models {t['models'] - t['start']:.1f}s, navigate actor {t['navigate'] - t['models']:.1f}s, "
              f"total {time.monotonic() - t['start']:.1f}s")
        print("scheduler stats:", self.scheduler.stats())
        print(f"server clock offset (server - local): between {self.recorder.lo:+.3f}s and {self.recorder.hi:+.3f}s")
        print(f"requests seen by hooks: {self.recorder.count} (+1 token check before hooks were attached)")
        print("\n".join(self.recorder.log))


def nearest_market(ship: Ship, waypoints: list[Waypoint]) -> Waypoint:
    here = next(w for w in waypoints if w.symbol == ship.nav.waypointSymbol)
    markets = [w for w in waypoints if w.symbol != here.symbol
               and any(t.symbol == "MARKETPLACE" for t in w.traits or [])]
    dest = min(markets, key=lambda w: math.dist((w.x, w.y), (here.x, here.y)))
    print(f"navigating {ship.symbol} {here.symbol} -> {dest.symbol} "
          f"(distance {math.dist((dest.x, dest.y), (here.x, here.y)):.1f})")
    return dest


async def main():
    token = load_env()["SPACETRADERS_AGENT_TOKEN"]
    Client.initialize_agent = no_register  # guard: get_client registers when the token is invalid
    async with ApiScheduler() as scheduler:
        client = await Client.get_client(auth_token=token, scheduler=scheduler)
        await SmokeRun(client, scheduler, Recorder()).run()
    print("local now:", datetime.now(UTC).isoformat())


if __name__ == "__main__":
    asyncio.run(main())
