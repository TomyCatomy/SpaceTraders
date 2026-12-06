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
from runtime.actor import ActorRunner, StepContext
from runtime.state import BaseState, Status
from runtime.store import StateStore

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
                    crash_at: int | None = None, mode: Mode = "before") -> tuple[BaseState, int]:
    """
    Run a new actor (`state`) or resume a stored one (`actor_id`) until it finishes.
    Returns the final state and the number of requests made.
    """
    transport = CrashingTransport(server, crash_at, mode)
    ctx = StepContext(make_api(transport), server.clock)
    if state is not None:
        store.save(state)  # as Supervisor.add does
        runner = ActorRunner(state, ctx, store, resumed=False)
    else:
        runner = ActorRunner(store.get(actor_id), ctx, store, resumed=True)
    return await runner.run(), transport.count


@dataclass
class ReplayReport:
    reference_calls: int
    scenarios: int


async def assert_crash_safe(make_world: Callable[[], FakeServer],
                            make_state: Callable[[], BaseState]) -> ReplayReport:
    """
    Run the actor once without crashes to get the reference outcome. Then, for every request index and both crash
    modes, crash there, resume from the store, and require the same outcome as the reference run.
    """
    world = make_world()
    final, reference_calls = await run_actor(world, StateStore.in_memory(), state=make_state())
    assert final.status is Status.DONE, f"reference run did not finish: {final.last_error}"
    expected = world.snapshot()

    scenarios = 0
    for mode in ("before", "after"):
        for crash_at in range(reference_calls):
            world, store, state = make_world(), StateStore.in_memory(), make_state()
            try:
                await run_actor(world, store, state=state, crash_at=crash_at, mode=mode)
            except Crash:
                pass
            else:
                raise AssertionError(f"expected a crash at request {crash_at} ({mode})")
            resumed, _ = await run_actor(world, store, actor_id=state.actor_id)
            where = f"crash {mode} request {crash_at}"
            assert resumed.status is Status.DONE, f"{where}: resumed run ended {resumed.status}: {resumed.last_error}"
            assert world.snapshot() == expected, f"{where}: outcome differs from the uninterrupted run"
            scenarios += 1
    return ReplayReport(reference_calls, scenarios)
