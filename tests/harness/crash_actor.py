"""Running one actor against the fake server, until it finishes or crashes."""
from typing import Callable

import httpx

from client.agent import Agent
from client.client import Client
from client.contracts import Contracts
from client.fleet import Fleet
from client.httpx_wrapping.internal_client import InternalClient
from client.scheduler import ApiScheduler
from client.systems import Systems
from harness.fake_server import FakeServer
from harness.sampling import Mode
from harness.transport import CrashingTransport
from runtime.actor import StepContext
from runtime.budget import Budget
from runtime.fetch_cache import FetchCache
from runtime.state import BaseState, Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


def make_api(transport: httpx.AsyncBaseTransport, scheduler: ApiScheduler | None = None) -> Client:
    internal = InternalClient(httpx.AsyncClient(base_url="https://fake.test/v2", transport=transport), scheduler)
    return Client(internal, Agent(internal), Contracts(internal), Fleet(internal), Systems(internal))


async def run_actor(server: FakeServer, store: StateStore, state: BaseState | None = None, actor_id: str | None = None,
                    crash_at: int | None = None, mode: Mode = "before",
                    cache: Callable[[StateStore], FetchCache] | None = None,
                    working_cash: int | None = None,
                    transport: CrashingTransport | None = None) -> tuple[BaseState, int]:
    """
    Run a new actor (`state`) or resume a stored one (`actor_id`, together with every other unfinished actor in the
    store, as a restarted process would) under a Supervisor until it finishes.
    Returns the final state and the number of requests made. `cache` builds the context's FetchCache from the store
    (e.g. `lambda store: SqlFetchCache(store.engine)`, so the cache survives the "restart" with the store).
    With `working_cash` a Budget on the store (so its claims survive the "restart" too) is wired into the context.
    """
    transport = transport or CrashingTransport(server, crash_at, mode)
    budget = None if working_cash is None else Budget(store.engine, server.clock, working_cash=working_cash)
    ctx = StepContext(make_api(transport), server.clock, cache=None if cache is None else cache(store), budget=budget)
    async with Supervisor(ctx, store) as supervisor:
        if state is not None:
            supervisor.add(state)
            actor_id = state.actor_id
        else:
            supervisor.resume_all()
        final = await supervisor.wait(actor_id)
    return final, transport.count


def stored_claims(store: StateStore) -> dict[str, list[str]]:
    """The leases the stored unfinished actors imply, in the shape of `store.leases()`."""
    out: dict[str, list[str]] = {}
    for state in store.load(Status.RUNNING):
        for resource in state.tree_claims():
            out.setdefault(resource, []).append(state.actor_id)
    return {resource: sorted(holders) for resource, holders in sorted(out.items())}
