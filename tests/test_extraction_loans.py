"""An extraction site borrowing its store and transport from a pool through the Dispatcher's lending."""
from typing import Literal

from support.allocation import quiet, start_pool
from support.dispatcher import policy, wait_for
from support.extraction import A1, AST, seeded_cache, world
from support.multi_ship import Hold, HoldState

from actors.dispatcher import Dispatcher
from harness.crash import make_api
from runtime.actor import StepContext
from runtime.control import StartOperation
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


class SpareHoldState(HoldState):
    """A pool copy that may be lent at any time."""
    kind: Literal["test_spare_hold"] = "test_spare_hold"

    def lendable(self) -> bool:
        return True


class SpareHold(Hold):
    State = SpareHoldState


async def test_the_site_borrows_a_store_and_a_transport_and_gives_them_back():
    server = world()
    for ship in ("P1", "P2", "P3"):
        server.add_ship(ship, A1, cargo_capacity=16, speed=10, role="HAULER", frame="FRAME_LIGHT_FREIGHTER")
    store = StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=seeded_cache(store))
    async with Supervisor(ctx, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await quiet(supervisor, dispatcher)
        pool = await start_pool(dispatcher, ["P1", "P2", "P3"], template=SpareHoldState().model_dump(mode="json"))
        await quiet(supervisor, dispatcher)
        params = {"transports_wanted": 1, "max_trips": 1}
        result = await dispatcher.execute(StartOperation(
            kind="extraction", ships={"extractor": [{"ship": "M1", "site": AST}]}, params=params))
        assert result.ok, result.error
        await wait_for(lambda: (s := supervisor.get(result.actor_id)) is None or s.finished, limit=200_000)
        await quiet(supervisor, dispatcher)
        [final] = [s for s in store.load() if s.actor_id == result.actor_id]
        assert final.status is Status.DONE, final.last_error
        assert len(final.borrowed) == 2 and final.trip_count == 1  # the pool keeps one running copy
        assert final.sites[0].store in final.borrowed and len(final.transports) == 1
        assert dispatcher._dispatcher_state().loans == {}
        assert sorted(supervisor.get(pool).ships) == ["P1", "P2", "P3"]  # back in the pool
