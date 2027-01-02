"""An outage of the way to the server never fails an actor, however long it lasts."""
import httpx
from support.explore import H, world

from actors.fetch import FetchAgentState
from harness.crash import make_api
from runtime.actor import StepContext
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


async def test_a_long_outage_is_waited_out():
    server = world({H: []})
    calls = []

    def flaky(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) <= 30:  # far more than `max_failures`
            raise httpx.PoolTimeout("no connection", request=request)
        if len(calls) <= 33:
            return httpx.Response(503, json={})
        return server.handle(request)

    ctx = StepContext(make_api(httpx.MockTransport(flaky)), server.clock)
    async with Supervisor(ctx, StateStore.in_memory()) as supervisor:
        state = FetchAgentState()
        supervisor.add(state)
        final = await supervisor.wait(state.actor_id)

    assert final.status is Status.DONE, final.last_error
    assert len(calls) == 34 and final.outages == 0
