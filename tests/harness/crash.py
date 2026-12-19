"""
Crash injection and the generic crash-replay check.

`Crash` derives from BaseException so the runner's step-error handling does not catch it: it behaves like the
process being killed. Two modes:
- "before": the request never reaches the server;
- "after": the server applies the request, but the response is lost (also what a network timeout looks like).
"""
from dataclasses import dataclass
from typing import Callable, Literal

import httpx

from client.agent import Agent
from client.client import Client
from client.contracts import Contracts
from client.fleet import Fleet
from client.httpx_wrapping.internal_client import InternalClient
from client.scheduler import ApiScheduler
from client.systems import Systems
from harness.fake_server import FakeServer
from harness.sampling import crash_points
from runtime.actor import StepContext
from runtime.budget import Budget
from runtime.fetch_cache import FetchCache
from runtime.state import BaseState, Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

Mode = Literal["before", "after"]


class Crash(BaseException):
    pass


class CrashingTransport(httpx.AsyncBaseTransport):
    def __init__(self, server: FakeServer, crash_at: int | None = None, mode: Mode = "before"):
        self.server = server
        self.crash_at = crash_at
        self.mode = mode
        self.count = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        index = self.count
        self.count += 1
        if index == self.crash_at and self.mode == "before":
            raise Crash(f"crash before request {index}")
        response = self.server.handle(request)
        if index == self.crash_at and self.mode == "after":
            raise Crash(f"crash after request {index}")
        return response


def make_api(transport: httpx.AsyncBaseTransport, scheduler: ApiScheduler | None = None) -> Client:
    internal = InternalClient(httpx.AsyncClient(base_url="https://fake.test/v2", transport=transport), scheduler)
    return Client(internal, Agent(internal), Contracts(internal), Fleet(internal), Systems(internal))


async def run_actor(server: FakeServer, store: StateStore, state: BaseState | None = None, actor_id: str | None = None,
                    crash_at: int | None = None, mode: Mode = "before",
                    cache: Callable[[StateStore], FetchCache] | None = None,
                    working_cash: int | None = None) -> tuple[BaseState, int]:
    """
    Run a new actor (`state`) or resume a stored one (`actor_id`, together with every other unfinished actor in the
    store, as a restarted process would) under a Supervisor until it finishes.
    Returns the final state and the number of requests made. `cache` builds the context's FetchCache from the store
    (e.g. `lambda store: SqlFetchCache(store.engine)`, so the cache survives the "restart" with the store).
    With `working_cash` a Budget on the store (so its claims survive the "restart" too) is wired into the context.
    """
    transport = CrashingTransport(server, crash_at, mode)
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


@dataclass
class ReplayReport:
    reference_calls: int
    scenarios: int

    @property
    def expected_scenarios(self) -> int:
        """How many scenarios the check runs for this many requests (all of them, or the sample)."""
        return sum(len(crash_points(self.reference_calls, mode)) for mode in ("before", "after"))


async def assert_crash_safe(make_world: Callable[[], FakeServer],
                            make_state: Callable[[], BaseState],
                            cache: Callable[[StateStore], FetchCache] | None = None,
                            working_cash: int | None = None,
                            compare: Callable[[dict], dict] | None = None,
                            extra_actors: int = 0) -> ReplayReport:
    """
    Run the actor once without crashes to get the reference outcome. Then, for every request index and both crash
    modes, crash there, resume from the store, and require the same outcome as the reference run: the same game
    state and the same number of stored actors (so a resumed parent never spawns duplicates). The stored leases
    must match the stored states right after the crash, and be gone at the end. With `cache`, every run uses a cache
    on its own store (passed to `run_actor`). With `working_cash` every run has a budget, and no claim may be left
    at the end. With `compare`, both game states are passed through it before they are compared (to leave out a part
    that legitimately depends on timing, such as what an extractor mined after the work was done), and
    `extra_actors` lets a resumed run store that many more actors than the reference (one more such cycle).
    """
    compare = compare or (lambda snapshot: snapshot)
    world = make_world()
    reference_store = StateStore.in_memory()
    final, reference_calls = await run_actor(world, reference_store, state=make_state(), cache=cache,
                                             working_cash=working_cash)
    assert final.status is Status.DONE, f"reference run did not finish: {final.last_error}"
    replay = _Replay(make_world, make_state, cache, compare(world.snapshot()), len(reference_store.load()),
                     working_cash, compare, extra_actors)
    scenarios = [(mode, crash_at) for mode in ("before", "after") for crash_at in crash_points(reference_calls, mode)]
    for mode, crash_at in scenarios:
        await replay.check(mode, crash_at)
    return ReplayReport(reference_calls, len(scenarios))


@dataclass
class _Replay:
    """One crash scenario at a time, against the uninterrupted run's outcome."""
    make_world: Callable[[], FakeServer]
    make_state: Callable[[], BaseState]
    cache: Callable[[StateStore], FetchCache] | None
    expected: dict  # the game state the uninterrupted run left
    expected_actors: int  # how many actors it stored
    working_cash: int | None = None  # a budget is wired in: it must hold no claim at the end
    compare: Callable[[dict], dict] = lambda snapshot: snapshot  # the part of the game state that must match
    extra_actors: int = 0  # how many more actors than the reference a resumed run may store

    async def check(self, mode: Mode, crash_at: int) -> None:
        world, store, state = self.make_world(), StateStore.in_memory(), self.make_state()
        try:
            await run_actor(world, store, state=state, crash_at=crash_at, mode=mode, cache=self.cache,
                            working_cash=self.working_cash)
        except Crash:
            pass
        else:
            raise AssertionError(f"expected a crash at request {crash_at} ({mode})")
        where = f"crash {mode} request {crash_at}"
        assert store.leases() == stored_claims(store), f"{where}: stored leases disagree with stored states"
        resumed, _ = await run_actor(world, store, actor_id=state.actor_id, cache=self.cache,
                                     working_cash=self.working_cash)
        self.check_outcome(where, world, store, resumed)

    def check_outcome(self, where: str, world: FakeServer, store: StateStore, resumed: BaseState) -> None:
        assert resumed.status is Status.DONE, f"{where}: resumed run ended {resumed.status}: {resumed.last_error}"
        assert self.compare(world.snapshot()) == self.expected, f"{where}: outcome differs from the uninterrupted run"
        assert 0 <= len(store.load()) - self.expected_actors <= self.extra_actors, \
            f"{where}: spawned a different number of actors"
        assert store.leases() == {}, f"{where}: leases left behind"
        if self.working_cash is not None:
            assert Budget(store.engine, world.clock).claims() == [], f"{where}: budget claims left behind"
