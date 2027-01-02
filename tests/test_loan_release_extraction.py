"""An extraction releases a transport it borrowed (paused or running); `transports_wanted` falls, no replacement."""
from typing import Literal

from support.allocation import quiet, start_pool
from support.dispatcher import policy, wait_for
from support.extraction import A1, AST, seeded_cache, world
from support.multi_ship import Hold, HoldState

from actors.dispatcher import Dispatcher
from harness.crash import make_api
from runtime.actor import StepContext
from runtime.control import RemoveMembers, StartOperation
from runtime.store import StateStore
from runtime.supervisor import Supervisor


class ExtractionLendableState(HoldState):
    kind: Literal["test_extraction_lendable"] = "test_extraction_lendable"

    def lendable(self) -> bool:
        return True


class ExtractionLendable(Hold):
    State = ExtractionLendableState


async def lent_extraction(supervisor, server, *, pause: bool = True):
    """A dispatcher, a pool of P1..P3, and an extraction (two transports wanted) paused once it holds both."""
    dispatcher = Dispatcher(supervisor, policy())
    await dispatcher.start()
    await quiet(supervisor, dispatcher)
    pool = await start_pool(dispatcher, ["P1", "P2", "P3"],
                            template=ExtractionLendableState().model_dump(mode="json"))
    await quiet(supervisor, dispatcher)
    started = await dispatcher.execute(StartOperation(
        kind="extraction", ships={"extractor": [{"ship": "M1", "site": AST}]}, params={"transports_wanted": 2}))
    assert started.ok, started.error
    op = started.actor_id
    await wait_for(lambda: len(supervisor.get(op).borrowed) == 2, limit=200_000)
    if pause:
        await supervisor.pause(op)
    return dispatcher, pool, op


async def run_with(test) -> None:
    server = world()
    for ship in ("P1", "P2", "P3"):
        server.add_ship(ship, A1, cargo_capacity=16, speed=10, role="HAULER", frame="FRAME_LIGHT_FREIGHTER")
    store = StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=seeded_cache(store))
    async with Supervisor(ctx, store) as supervisor:
        await test(supervisor, server)


async def test_a_borrowed_transport_is_released_from_a_paused_extraction_and_is_not_borrowed_again():
    async def body(supervisor, server):
        dispatcher, pool, op = await lent_extraction(supervisor, server)
        transport, other = supervisor.get(op).transports
        result = await dispatcher.execute(RemoveMembers(operation_id=op, ships=[transport]))
        assert result.ok, result.error
        assert supervisor.get(op).transports_wanted == 1
        notes = [h["note"] for h in dispatcher.operation(op)["history"] if h["event"] == "released"]
        assert len(notes) == 1 and "transports_wanted 2 -> 1" in notes[0]
        await supervisor.resume(op)
        await wait_for(lambda: transport not in dispatcher._dispatcher_state().loans, limit=300_000)
        await wait_for(lambda: transport in supervisor.get(pool).ships, limit=100_000)
        state = supervisor.get(op)
        assert transport in supervisor.get(pool).ships and transport not in state.borrowed
        assert state.transports == [other] and state.borrowed == [other] and state.offered == []
    await run_with(body)


async def test_a_transport_on_a_leg_finishes_it_before_going_back_to_its_pool():
    async def body(supervisor, server):
        dispatcher, pool, op = await lent_extraction(supervisor, server, pause=False)
        await wait_for(lambda: any(t in supervisor.get(op).legs for t in supervisor.get(op).transports), limit=200_000)
        transport = next(t for t in supervisor.get(op).transports if t in supervisor.get(op).legs)
        result = await dispatcher.execute(RemoveMembers(operation_id=op, ships=[transport]))
        assert result.ok, result.error
        assert result.finishing == [transport] and supervisor.get(op).transports_wanted == 1
        await wait_for(lambda: transport not in dispatcher._dispatcher_state().loans, limit=300_000)
        assert transport in supervisor.get(pool).ships and supervisor.get(op).offered == []
        assert len(supervisor.get(op).borrowed) == 1  # the other one: no replacement
    await run_with(body)
